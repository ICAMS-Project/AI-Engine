const fs = require("fs");
const path = require("path");
const http = require("http");
const { URL } = require("url");
const { WebSocketServer } = require("ws");
const { buildOpenApiSpec, renderSwaggerHtml } = require("./openapi");

const PLAYGROUND_HTML = fs.readFileSync(
  path.join(__dirname, "playground.html"),
  "utf8"
);

// ---------------------------------------------------------------------------
// Load .env (lightweight, no external dependency required)
// ---------------------------------------------------------------------------
function loadEnvFile(envPath) {
  if (!fs.existsSync(envPath)) return;
  const content = fs.readFileSync(envPath, "utf8");
  for (const rawLine of content.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const eqIdx = line.indexOf("=");
    if (eqIdx === -1) continue;
    const key = line.slice(0, eqIdx).trim();
    let val = line.slice(eqIdx + 1).trim();
    if (
      (val.startsWith('"') && val.endsWith('"')) ||
      (val.startsWith("'") && val.endsWith("'"))
    ) {
      val = val.slice(1, -1);
    }
    if (!(key in process.env)) {
      process.env[key] = val;
    }
  }
}

loadEnvFile(path.join(__dirname, ".env"));

const HOST = process.env.HOST || "0.0.0.0";
const PORT = Number(process.env.PORT || 8999);
const CORS_ORIGIN = process.env.CORS_ORIGIN || "*";
const API_KEY = (process.env.API_KEY || "").trim();
const BUFFER_SIZE = Math.max(50, Number(process.env.BUFFER_SIZE || 500));
const SELF_APP_NAME = process.env.name || "wk-log-gateway";
const START_TIME = Date.now();

// Load PM2 matching the system daemon version across any OS / Node manager
function loadPm2() {
  let npmGlobalPm2 = null;
  try {
    const { execSync } = require("child_process");
    const globalRoot = execSync("npm root -g", {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"]
    }).trim();
    if (globalRoot) {
      npmGlobalPm2 = path.join(globalRoot, "pm2");
    }
  } catch (_) {}

  const candidates = [
    process.env.PM2_MODULE_PATH,
    npmGlobalPm2,
    "/opt/homebrew/lib/node_modules/pm2",
    "/usr/local/lib/node_modules/pm2",
    "/usr/lib/node_modules/pm2",
    "pm2"
  ].filter(Boolean);

  for (const candidate of candidates) {
    try {
      return require(candidate);
    } catch (_) {
      // try next candidate
    }
  }
  throw new Error(
    "Cannot load pm2 module. Set PM2_MODULE_PATH in .env or install pm2."
  );
}

const pm2 = loadPm2();

// Known AI workers & their local HTTP health check endpoints
const WORKER_HTTP_PROBES = {
  "wk-payannote": "http://127.0.0.1:8008/health",
  "wk-speechbrain": "http://127.0.0.1:7894/openapi.json",
  "wk-stt": "http://127.0.0.1:8088/",
  "wk-llm": "http://127.0.0.1:8888/",
  "wk-tran-embedding": "http://127.0.0.1:7895/health"
};

// ---------------------------------------------------------------------------
// State: ring buffer + active SSE / WS subscribers
// ---------------------------------------------------------------------------
let pm2Connected = false;
let busConnected = false;
let nextEventId = 1;
const logBuffer = [];
const sseClients = new Set(); // { res, apps: Set|null, stream: "all"|"out"|"err", includeSelf: boolean }
const wsClients = new Set(); // { ws, apps: Set|null, stream: "all"|"out"|"err", includeSelf: boolean }

function parseAppFilter(appParam) {
  if (!appParam || appParam === "all" || appParam === "*") {
    return { apps: null, includeSelf: false };
  }
  const list = appParam
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  if (list.length === 0 || list.includes("all") || list.includes("*")) {
    return { apps: null, includeSelf: false };
  }
  const set = new Set(list);
  return { apps: set, includeSelf: set.has(SELF_APP_NAME) };
}

function parseStreamFilter(streamParam) {
  if (streamParam === "out" || streamParam === "err") return streamParam;
  return "all";
}

function matchesClient(client, entry) {
  if (entry.app === SELF_APP_NAME && !client.includeSelf) return false;
  if (client.apps && !client.apps.has(entry.app)) return false;
  if (client.stream !== "all" && client.stream !== entry.stream) return false;
  return true;
}

function pushLogEvent(appName, pmId, stream, rawChunk, ts) {
  const text = typeof rawChunk === "string" ? rawChunk : String(rawChunk ?? "");
  // Split chunk into individual lines, trimming trailing empty line
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  if (lines.length > 1 && lines[lines.length - 1] === "") {
    lines.pop();
  }

  for (const line of lines) {
    // Handle carriage-return progress bars cleanly (keep last visible frame)
    const cleaned = line.includes("\r") ? line.split("\r").pop() : line;
    if (cleaned === "") continue;

    const entry = {
      id: nextEventId++,
      app: appName,
      pm_id: pmId,
      stream,
      message: cleaned,
      ts: ts || Date.now()
    };

    logBuffer.push(entry);
    if (logBuffer.length > BUFFER_SIZE) {
      logBuffer.shift();
    }

    const serialized = JSON.stringify(entry);

    // Broadcast to SSE subscribers
    for (const client of sseClients) {
      if (!matchesClient(client, entry)) continue;
      try {
        client.res.write(`id: ${entry.id}\nevent: log\ndata: ${serialized}\n\n`);
      } catch (_) {
        sseClients.delete(client);
      }
    }

    // Broadcast to WebSocket subscribers
    for (const client of wsClients) {
      if (client.ws.readyState !== 1) continue;
      if (!matchesClient(client, entry)) continue;
      try {
        client.ws.send(JSON.stringify({ event: "log", data: entry }));
      } catch (_) {
        wsClients.delete(client);
      }
    }
  }
}

// ---------------------------------------------------------------------------
// PM2 helpers
// ---------------------------------------------------------------------------
function pm2ListAsync() {
  return new Promise((resolve, reject) => {
    pm2.list((err, list) => {
      if (err) return reject(err);
      resolve(list || []);
    });
  });
}

function formatProcess(proc) {
  const env = proc.pm2_env || {};
  const monit = proc.monit || {};
  const uptimeMs =
    env.status === "online" && env.pm_uptime
      ? Math.max(0, Date.now() - env.pm_uptime)
      : 0;

  return {
    id: proc.pm_id,
    name: proc.name,
    status: env.status || "unknown",
    pid: proc.pid || null,
    restarts: env.restart_time || 0,
    uptime_ms: uptimeMs,
    cpu: typeof monit.cpu === "number" ? monit.cpu : 0,
    memory_mb:
      typeof monit.memory === "number"
        ? Number((monit.memory / (1024 * 1024)).toFixed(1))
        : 0
  };
}

function readTailLines(filePath, maxLines, maxBytes = 256 * 1024) {
  if (!filePath || !fs.existsSync(filePath)) return [];
  try {
    const stat = fs.statSync(filePath);
    if (stat.size === 0) return [];
    const readSize = Math.min(stat.size, maxBytes);
    const start = stat.size - readSize;
    const fd = fs.openSync(filePath, "r");
    const buffer = Buffer.alloc(readSize);
    fs.readSync(fd, buffer, 0, readSize, start);
    fs.closeSync(fd);

    const content = buffer.toString("utf8");
    const lines = content.replace(/\r\n/g, "\n").split("\n");
    // Drop possibly truncated first line if we didn't start at byte 0
    if (start > 0 && lines.length > 1) lines.shift();
    if (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();

    return lines
      .slice(-maxLines)
      .map((l) => (l.includes("\r") ? l.split("\r").pop() : l))
      .filter((l) => l !== "");
  } catch (_) {
    return [];
  }
}

async function probeHttp(url, timeoutMs = 2000) {
  const started = Date.now();
  try {
    const resp = await fetch(url, {
      method: "GET",
      signal: AbortSignal.timeout(timeoutMs)
    });
    return {
      http_alive: resp.ok,
      http_status: resp.status,
      latency_ms: Date.now() - started
    };
  } catch (err) {
    return {
      http_alive: false,
      http_status: null,
      latency_ms: Date.now() - started,
      http_error: err.name === "TimeoutError" ? "timeout" : err.message
    };
  }
}

// ---------------------------------------------------------------------------
// HTTP Helpers & Auth
// ---------------------------------------------------------------------------
function setCorsHeaders(res) {
  res.setHeader("Access-Control-Allow-Origin", CORS_ORIGIN);
  res.setHeader("Access-Control-Allow-Methods", "GET, OPTIONS");
  res.setHeader(
    "Access-Control-Allow-Headers",
    "Content-Type, Authorization, X-API-Key"
  );
}

function sendJson(res, statusCode, payload) {
  setCorsHeaders(res);
  res.writeHead(statusCode, { "Content-Type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(payload));
}

function isAuthorized(req, parsedUrl) {
  if (!API_KEY) return true;
  const headerKey = req.headers["x-api-key"];
  const authHeader = req.headers["authorization"] || "";
  const bearerKey = authHeader.startsWith("Bearer ")
    ? authHeader.slice(7).trim()
    : "";
  const queryKey = parsedUrl.searchParams.get("token") || "";
  return headerKey === API_KEY || bearerKey === API_KEY || queryKey === API_KEY;
}

// ---------------------------------------------------------------------------
// HTTP Server
// ---------------------------------------------------------------------------
const server = http.createServer(async (req, res) => {
  setCorsHeaders(res);

  if (req.method === "OPTIONS") {
    res.writeHead(204);
    res.end();
    return;
  }

  const parsedUrl = new URL(req.url, `http://${req.headers.host || "localhost"}`);
  const pathname = parsedUrl.pathname;

  // 0. Swagger Docs, OpenAPI JSON, and Realtime UI Playground
  if (req.method === "GET" && pathname === "/openapi.json") {
    const proto = req.headers["x-forwarded-proto"] || "http";
    const origin = req.headers.host ? `${proto}://${req.headers.host}` : "";
    return sendJson(res, 200, buildOpenApiSpec(origin));
  }

  if (req.method === "GET" && (pathname === "/docs" || pathname === "/docs/")) {
    setCorsHeaders(res);
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    res.end(renderSwaggerHtml());
    return;
  }

  if (
    req.method === "GET" &&
    (pathname === "/ui" || pathname === "/ui/" || pathname === "/playground")
  ) {
    setCorsHeaders(res);
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    res.end(PLAYGROUND_HTML);
    return;
  }

  // 1. GET /health — Always accessible health check for gateway + all AI workers
  if (req.method === "GET" && (pathname === "/health" || pathname === "/")) {
    const shouldProbe = parsedUrl.searchParams.get("probe") !== "false";
    const strict = parsedUrl.searchParams.get("strict") === "true";

    try {
      const list = await pm2ListAsync();
      const byName = new Map(list.map((p) => [p.name, p]));

      const workerNames = Array.from(
        new Set([
          ...Object.keys(WORKER_HTTP_PROBES),
          ...list
            .map((p) => p.name)
            .filter((name) => name && name !== SELF_APP_NAME)
        ])
      );

      const workers = await Promise.all(
        workerNames.map(async (name) => {
          const proc = byName.get(name);
          const base = proc
            ? formatProcess(proc)
            : {
                id: null,
                name,
                status: "missing",
                pid: null,
                restarts: 0,
                uptime_ms: 0,
                cpu: 0,
                memory_mb: 0
              };

          const probeUrl = WORKER_HTTP_PROBES[name];
          if (shouldProbe && probeUrl) {
            const probe = await probeHttp(probeUrl);
            return {
              ...base,
              alive: base.status === "online" && probe.http_alive,
              ...probe
            };
          }
          return {
            ...base,
            alive: base.status === "online"
          };
        })
      );

      const aliveCount = workers.filter((w) => w.alive).length;
      const allHealthy =
        pm2Connected && workers.length > 0 && aliveCount === workers.length;
      const status = allHealthy ? "ok" : "degraded";

      const payload = {
        status,
        alive: true,
        gateway: {
          name: SELF_APP_NAME,
          uptime_ms: Date.now() - START_TIME,
          pm2_connected: pm2Connected,
          bus_connected: busConnected,
          sse_clients: sseClients.size,
          ws_clients: wsClients.size
        },
        summary: {
          total_workers: workers.length,
          alive_workers: aliveCount,
          down_workers: workers.length - aliveCount
        },
        workers,
        checked_at: new Date().toISOString()
      };

      const httpCode = strict && !allHealthy ? 503 : 200;
      return sendJson(res, httpCode, payload);
    } catch (err) {
      return sendJson(res, 503, {
        status: "error",
        alive: false,
        error: err.message,
        checked_at: new Date().toISOString()
      });
    }
  }

  // Auth check for protected endpoints
  if (!isAuthorized(req, parsedUrl)) {
    return sendJson(res, 401, {
      error: "Unauthorized. Provide x-api-key header, Bearer token, or ?token="
    });
  }

  // 2. GET /workers — List all PM2 processes
  if (req.method === "GET" && pathname === "/workers") {
    try {
      const list = await pm2ListAsync();
      const includeSelf = parsedUrl.searchParams.get("includeSelf") === "true";
      const workers = list
        .filter((p) => includeSelf || p.name !== SELF_APP_NAME)
        .map(formatProcess);

      return sendJson(res, 200, {
        count: workers.length,
        workers,
        ts: Date.now()
      });
    } catch (err) {
      return sendJson(res, 500, { error: err.message });
    }
  }

  // 3. GET /logs/history?app=all&lines=100&stream=all
  if (req.method === "GET" && pathname === "/logs/history") {
    const appParam = parsedUrl.searchParams.get("app") || "all";
    const streamFilter = parseStreamFilter(parsedUrl.searchParams.get("stream"));
    const lines = Math.min(
      2000,
      Math.max(1, Number(parsedUrl.searchParams.get("lines") || 100))
    );
    const { apps, includeSelf } = parseAppFilter(appParam);

    try {
      const list = await pm2ListAsync();
      const logs = [];

      for (const proc of list) {
        if (proc.name === SELF_APP_NAME && !includeSelf) continue;
        if (apps && !apps.has(proc.name)) continue;

        const env = proc.pm2_env || {};
        if (streamFilter === "all" || streamFilter === "out") {
          const outLines = readTailLines(env.pm_out_log_path, lines);
          for (const msg of outLines) {
            logs.push({
              app: proc.name,
              pm_id: proc.pm_id,
              stream: "out",
              message: msg
            });
          }
        }
        if (streamFilter === "all" || streamFilter === "err") {
          const errLines = readTailLines(env.pm_err_log_path, lines);
          for (const msg of errLines) {
            logs.push({
              app: proc.name,
              pm_id: proc.pm_id,
              stream: "err",
              message: msg
            });
          }
        }
      }

      return sendJson(res, 200, {
        app: appParam,
        stream: streamFilter,
        count: logs.length,
        logs,
        recent_realtime_count: logBuffer.length
      });
    } catch (err) {
      return sendJson(res, 500, { error: err.message });
    }
  }

  // 4. GET /logs/stream?app=all&stream=all&history=50 (SSE realtime)
  if (req.method === "GET" && pathname === "/logs/stream") {
    const appParam = parsedUrl.searchParams.get("app") || "all";
    const streamFilter = parseStreamFilter(parsedUrl.searchParams.get("stream"));
    const historyCount = Math.min(
      BUFFER_SIZE,
      Math.max(0, Number(parsedUrl.searchParams.get("history") ?? 50))
    );
    const { apps, includeSelf } = parseAppFilter(appParam);

    res.writeHead(200, {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no"
    });

    const client = { res, apps, stream: streamFilter, includeSelf };
    sseClients.add(client);

    res.write(
      `event: connected\ndata: ${JSON.stringify({
        app: appParam,
        stream: streamFilter,
        ts: Date.now()
      })}\n\n`
    );

    // Send recent buffered realtime logs first (or tail from files if buffer is empty)
    if (historyCount > 0) {
      const buffered = logBuffer.filter((e) => matchesClient(client, e));
      if (buffered.length > 0) {
        for (const entry of buffered.slice(-historyCount)) {
          res.write(
            `id: ${entry.id}\nevent: log\ndata: ${JSON.stringify(entry)}\n\n`
          );
        }
      } else {
        try {
          const list = await pm2ListAsync();
          const perApp = Math.max(5, Math.ceil(historyCount / Math.max(1, list.length)));
          for (const proc of list) {
            if (proc.name === SELF_APP_NAME && !includeSelf) continue;
            if (apps && !apps.has(proc.name)) continue;
            const env = proc.pm2_env || {};
            if (streamFilter === "all" || streamFilter === "out") {
              for (const msg of readTailLines(env.pm_out_log_path, perApp)) {
                res.write(
                  `event: log\ndata: ${JSON.stringify({
                    app: proc.name,
                    pm_id: proc.pm_id,
                    stream: "out",
                    message: msg,
                    history: true
                  })}\n\n`
                );
              }
            }
            if (streamFilter === "all" || streamFilter === "err") {
              for (const msg of readTailLines(env.pm_err_log_path, perApp)) {
                res.write(
                  `event: log\ndata: ${JSON.stringify({
                    app: proc.name,
                    pm_id: proc.pm_id,
                    stream: "err",
                    message: msg,
                    history: true
                  })}\n\n`
                );
              }
            }
          }
        } catch (_) {
          // ignore initial history read error
        }
      }
    }

    const heartbeat = setInterval(() => {
      try {
        res.write(`: ping ${Date.now()}\n\n`);
      } catch (_) {
        clearInterval(heartbeat);
        sseClients.delete(client);
      }
    }, 15000);

    req.on("close", () => {
      clearInterval(heartbeat);
      sseClients.delete(client);
    });
    return;
  }

  return sendJson(res, 404, {
    error: "Not Found",
    endpoints: [
      "GET /docs (Swagger UI)",
      "GET /openapi.json",
      "GET /ui (Realtime Logs & Health Playground)",
      "GET /health",
      "GET /workers",
      "GET /logs/history?app=all&lines=100",
      "GET /logs/stream?app=all&history=50 (SSE)",
      "WS  /ws/logs?app=all&history=50"
    ]
  });
});

// ---------------------------------------------------------------------------
// WebSocket Server: WS /ws/logs?app=all&stream=all&history=50
// ---------------------------------------------------------------------------
const wss = new WebSocketServer({ noServer: true });

server.on("upgrade", (req, socket, head) => {
  const parsedUrl = new URL(req.url, `http://${req.headers.host || "localhost"}`);
  if (parsedUrl.pathname !== "/ws/logs") {
    socket.write("HTTP/1.1 404 Not Found\r\n\r\n");
    socket.destroy();
    return;
  }
  if (!isAuthorized(req, parsedUrl)) {
    socket.write("HTTP/1.1 401 Unauthorized\r\n\r\n");
    socket.destroy();
    return;
  }
  wss.handleUpgrade(req, socket, head, (ws) => {
    wss.emit("connection", ws, req, parsedUrl);
  });
});

wss.on("connection", async (ws, _req, parsedUrl) => {
  const appParam = parsedUrl.searchParams.get("app") || "all";
  const streamFilter = parseStreamFilter(parsedUrl.searchParams.get("stream"));
  const historyCount = Math.min(
    BUFFER_SIZE,
    Math.max(0, Number(parsedUrl.searchParams.get("history") ?? 50))
  );
  const { apps, includeSelf } = parseAppFilter(appParam);

  const client = { ws, apps, stream: streamFilter, includeSelf, isAlive: true };
  wsClients.add(client);

  ws.send(
    JSON.stringify({
      event: "connected",
      data: { app: appParam, stream: streamFilter, ts: Date.now() }
    })
  );

  // Send recent logs
  if (historyCount > 0) {
    const buffered = logBuffer.filter((e) => matchesClient(client, e));
    for (const entry of buffered.slice(-historyCount)) {
      ws.send(JSON.stringify({ event: "log", data: entry }));
    }
  }

  ws.on("pong", () => {
    client.isAlive = true;
  });

  // Allow FE to dynamically update filter: { "action": "subscribe", "app": "wk-llm,wk-stt", "stream": "all" }
  ws.on("message", (raw) => {
    try {
      const msg = JSON.parse(raw.toString());
      if (msg.action === "subscribe") {
        const nextApp = Array.isArray(msg.apps)
          ? msg.apps.join(",")
          : msg.app || "all";
        const parsed = parseAppFilter(nextApp);
        client.apps = parsed.apps;
        client.includeSelf = parsed.includeSelf;
        if (msg.stream) client.stream = parseStreamFilter(msg.stream);
        ws.send(
          JSON.stringify({
            event: "subscribed",
            data: { app: nextApp, stream: client.stream }
          })
        );
      }
    } catch (_) {
      // ignore invalid JSON
    }
  });

  ws.on("close", () => {
    wsClients.delete(client);
  });
});

// Keepalive ping for WS clients
const wsKeepAlive = setInterval(() => {
  for (const client of wsClients) {
    if (!client.isAlive) {
      client.ws.terminate();
      wsClients.delete(client);
      continue;
    }
    client.isAlive = false;
    client.ws.ping();
  }
}, 25000);

// ---------------------------------------------------------------------------
// Connect to PM2 Daemon & Launch Log Bus
// ---------------------------------------------------------------------------
function startPm2Bus() {
  pm2.connect((err) => {
    if (err) {
      pm2Connected = false;
      console.error("[!] PM2 connect error:", err.message);
      setTimeout(startPm2Bus, 3000);
      return;
    }
    pm2Connected = true;
    console.log("[*] Connected to PM2 daemon.");

    pm2.launchBus((busErr, bus) => {
      if (busErr) {
        busConnected = false;
        console.error("[!] PM2 launchBus error:", busErr.message);
        return;
      }
      busConnected = true;
      console.log("[*] PM2 realtime log bus active.");

      bus.on("log:out", (packet) => {
        if (!packet || !packet.process) return;
        pushLogEvent(
          packet.process.name,
          packet.process.pm_id,
          "out",
          packet.data,
          packet.at
        );
      });

      bus.on("log:err", (packet) => {
        if (!packet || !packet.process) return;
        pushLogEvent(
          packet.process.name,
          packet.process.pm_id,
          "err",
          packet.data,
          packet.at
        );
      });
    });
  });
}

server.listen(PORT, HOST, () => {
  console.log("=======================================================");
  console.log(`[*] WK-log-gateway running at http://${HOST}:${PORT}`);
  console.log(`[*] Swagger:  GET http://${HOST}:${PORT}/docs`);
  console.log(`[*] UI Live:  GET http://${HOST}:${PORT}/ui`);
  console.log(`[*] Health:   GET http://${HOST}:${PORT}/health`);
  console.log(`[*] Workers:  GET http://${HOST}:${PORT}/workers`);
  console.log(`[*] History:  GET http://${HOST}:${PORT}/logs/history`);
  console.log(`[*] SSE:      GET http://${HOST}:${PORT}/logs/stream?app=all`);
  console.log(`[*] WS:       WS  ws://${HOST}:${PORT}/ws/logs?app=all`);
  console.log(`[*] Auth:     ${API_KEY ? "ENABLED (API_KEY set)" : "DISABLED (open)"}`);
  console.log("=======================================================");
  startPm2Bus();
});

function shutdown() {
  console.log("[*] Shutting down WK-log-gateway...");
  clearInterval(wsKeepAlive);
  for (const client of sseClients) {
    try {
      client.res.end();
    } catch (_) {}
  }
  sseClients.clear();
  for (const client of wsClients) {
    try {
      client.ws.close();
    } catch (_) {}
  }
  wsClients.clear();
  server.close(() => {
    try {
      pm2.disconnect();
    } catch (_) {}
    process.exit(0);
  });
}

process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
