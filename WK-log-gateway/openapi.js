function buildOpenApiSpec(serverUrl) {
  return {
    openapi: "3.0.3",
    info: {
      title: "AI Workers Log & Health Gateway",
      version: "1.0.0",
      description: [
        "Gateway lấy **trạng thái sống (`/health`)** và **logs realtime của toàn bộ PM2 AI Workers** cho Frontend.",
        "",
        "### Trang test trực tiếp SSE / WebSocket Realtime",
        "- Mở **[Realtime Logs Playground](/ui)** để xem logs chạy realtime, lọc theo worker và test cả **SSE** lẫn **WebSocket** (Swagger UI chỉ test trực tiếp được HTTP REST).",
        "",
        "### WebSocket Endpoint (không nằm trong OpenAPI REST)",
        "- **URL:** `ws://<host>:8999/ws/logs?app=all&history=50&stream=all`",
        "- **Gửi message đổi filter động:** `{\"action\": \"subscribe\", \"app\": \"wk-llm,wk-stt\", \"stream\": \"all\"}`",
        "- **Message nhận về:** `{\"event\": \"connected\" | \"log\" | \"subscribed\", \"data\": {...}}`"
      ].join("\n")
    },
    servers: serverUrl ? [{ url: serverUrl }] : [{ url: "/" }],
    tags: [
      { name: "Health", description: "Kiểm tra gateway và toàn bộ AI worker còn sống hay không" },
      { name: "Workers", description: "Thông tin tiến trình PM2 (CPU, RAM, uptime, restarts)" },
      { name: "Logs", description: "Lấy lịch sử log và stream realtime logs qua SSE" }
    ],
    components: {
      securitySchemes: {
        ApiKeyHeader: {
          type: "apiKey",
          in: "header",
          name: "x-api-key",
          description: "Dùng khi API_KEY được bật trong .env"
        },
        BearerAuth: {
          type: "http",
          scheme: "bearer",
          description: "Authorization: Bearer <API_KEY>"
        },
        TokenQuery: {
          type: "apiKey",
          in: "query",
          name: "token",
          description: "Dùng cho EventSource (SSE) hoặc WebSocket từ trình duyệt"
        }
      },
      schemas: {
        WorkerInfo: {
          type: "object",
          properties: {
            id: { type: "integer", nullable: true, example: 3 },
            name: { type: "string", example: "wk-llm" },
            status: { type: "string", example: "online", enum: ["online", "stopped", "errored", "missing", "unknown"] },
            pid: { type: "integer", nullable: true, example: 97227 },
            restarts: { type: "integer", example: 1 },
            uptime_ms: { type: "integer", example: 2153209 },
            cpu: { type: "number", example: 0 },
            memory_mb: { type: "number", example: 14.5 }
          }
        },
        WorkerHealth: {
          allOf: [
            { $ref: "#/components/schemas/WorkerInfo" },
            {
              type: "object",
              properties: {
                alive: { type: "boolean", example: true },
                http_alive: { type: "boolean", example: true },
                http_status: { type: "integer", nullable: true, example: 200 },
                latency_ms: { type: "integer", example: 113 },
                http_error: { type: "string", nullable: true }
              }
            }
          ]
        },
        HealthResponse: {
          type: "object",
          properties: {
            status: { type: "string", enum: ["ok", "degraded", "error"], example: "ok" },
            alive: { type: "boolean", example: true },
            gateway: {
              type: "object",
              properties: {
                name: { type: "string", example: "wk-log-gateway" },
                uptime_ms: { type: "integer", example: 25633 },
                pm2_connected: { type: "boolean", example: true },
                bus_connected: { type: "boolean", example: true },
                sse_clients: { type: "integer", example: 1 },
                ws_clients: { type: "integer", example: 0 }
              }
            },
            summary: {
              type: "object",
              properties: {
                total_workers: { type: "integer", example: 5 },
                alive_workers: { type: "integer", example: 5 },
                down_workers: { type: "integer", example: 0 }
              }
            },
            workers: {
              type: "array",
              items: { $ref: "#/components/schemas/WorkerHealth" }
            },
            checked_at: { type: "string", format: "date-time" }
          }
        },
        LogEntry: {
          type: "object",
          properties: {
            id: { type: "integer", example: 42 },
            app: { type: "string", example: "wk-llm" },
            pm_id: { type: "integer", example: 3 },
            stream: { type: "string", enum: ["out", "err"], example: "out" },
            message: { type: "string", example: "[*] [RabbitMQ LLM] SẴN SÀNG!" },
            ts: { type: "integer", example: 1795791344306 }
          }
        }
      }
    },
    paths: {
      "/health": {
        get: {
          tags: ["Health"],
          summary: "Kiểm tra sức khỏe Gateway & toàn bộ AI Workers",
          description: "Trả về trạng thái gateway, kết nối PM2, và kiểm tra từng worker (PM2 status + ping HTTP từng port). Endpoint này luôn mở không yêu cầu API key.",
          parameters: [
            {
              name: "probe",
              in: "query",
              required: false,
              schema: { type: "boolean", default: true },
              description: "Đặt `false` để chỉ check PM2 (bỏ qua HTTP ping từng worker cho phản hồi nhanh <5ms)."
            },
            {
              name: "strict",
              in: "query",
              required: false,
              schema: { type: "boolean", default: false },
              description: "Đặt `true` để trả HTTP 503 nếu có bất kỳ worker nào bị chết."
            }
          ],
          responses: {
            "200": {
              description: "Gateway sống (xem `status: ok | degraded` và mảng `workers`)",
              content: {
                "application/json": {
                  schema: { $ref: "#/components/schemas/HealthResponse" }
                }
              }
            },
            "503": {
              description: "Degraded (khi `strict=true`) hoặc lỗi kết nối PM2"
            }
          }
        }
      },
      "/workers": {
        get: {
          tags: ["Workers"],
          summary: "Danh sách tất cả PM2 workers & metrics",
          security: [{ ApiKeyHeader: [] }, { BearerAuth: [] }, { TokenQuery: [] }, {}],
          parameters: [
            {
              name: "includeSelf",
              in: "query",
              required: false,
              schema: { type: "boolean", default: false },
              description: "Có bao gồm chính `wk-log-gateway` trong danh sách hay không."
            }
          ],
          responses: {
            "200": {
              description: "Danh sách worker",
              content: {
                "application/json": {
                  schema: {
                    type: "object",
                    properties: {
                      count: { type: "integer", example: 5 },
                      workers: {
                        type: "array",
                        items: { $ref: "#/components/schemas/WorkerInfo" }
                      },
                      ts: { type: "integer" }
                    }
                  }
                }
              }
            },
            "401": { description: "Unauthorized (khi API_KEY được bật)" }
          }
        }
      },
      "/logs/history": {
        get: {
          tags: ["Logs"],
          summary: "Lấy N dòng log gần nhất từ file log PM2",
          security: [{ ApiKeyHeader: [] }, { BearerAuth: [] }, { TokenQuery: [] }, {}],
          parameters: [
            {
              name: "app",
              in: "query",
              required: false,
              schema: { type: "string", default: "all" },
              description: "Tên worker (`all`, `wk-llm`, hoặc nhiều worker cách nhau bằng dấu phẩy `wk-stt,wk-llm`)."
            },
            {
              name: "lines",
              in: "query",
              required: false,
              schema: { type: "integer", default: 100, minimum: 1, maximum: 2000 },
              description: "Số dòng cuối lấy cho mỗi stream (`out`/`err`) của mỗi worker."
            },
            {
              name: "stream",
              in: "query",
              required: false,
              schema: { type: "string", enum: ["all", "out", "err"], default: "all" },
              description: "Lọc theo stdout (`out`), stderr (`err`) hoặc cả hai (`all`)."
            }
          ],
          responses: {
            "200": {
              description: "Danh sách dòng log gần nhất",
              content: {
                "application/json": {
                  schema: {
                    type: "object",
                    properties: {
                      app: { type: "string", example: "all" },
                      stream: { type: "string", example: "all" },
                      count: { type: "integer" },
                      logs: {
                        type: "array",
                        items: { $ref: "#/components/schemas/LogEntry" }
                      },
                      recent_realtime_count: { type: "integer" }
                    }
                  }
                }
              }
            },
            "401": { description: "Unauthorized" }
          }
        }
      },
      "/logs/stream": {
        get: {
          tags: ["Logs"],
          summary: "Stream logs realtime qua SSE (Server-Sent Events)",
          description: "Kết nối bằng `new EventSource('/logs/stream?app=all&history=50')`. Mỗi dòng log gửi về dưới dạng event `log` có JSON theo schema `LogEntry`. Dùng trang [/ui](/ui) để xem trực tiếp.",
          security: [{ ApiKeyHeader: [] }, { BearerAuth: [] }, { TokenQuery: [] }, {}],
          parameters: [
            {
              name: "app",
              in: "query",
              required: false,
              schema: { type: "string", default: "all" },
              description: "`all` hoặc danh sách worker cách nhau bằng dấu phẩy (vd `wk-payannote,wk-llm`)."
            },
            {
              name: "stream",
              in: "query",
              required: false,
              schema: { type: "string", enum: ["all", "out", "err"], default: "all" }
            },
            {
              name: "history",
              in: "query",
              required: false,
              schema: { type: "integer", default: 50, minimum: 0, maximum: 500 },
              description: "Số dòng log gần nhất gửi ngay khi vừa kết nối."
            }
          ],
          responses: {
            "200": {
              description: "Text Event Stream (`text/event-stream`)",
              content: {
                "text/event-stream": {
                  schema: { type: "string" },
                  example: 'event: log\ndata: {"id":1,"app":"wk-llm","pm_id":3,"stream":"out","message":"[*] SẴN SÀNG!","ts":1795791344306}\n\n'
                }
              }
            },
            "401": { description: "Unauthorized" }
          }
        }
      }
    }
  };
}

function renderSwaggerHtml() {
  return `<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AI Workers Gateway — Swagger Docs</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css" />
  <style>
    body { margin: 0; background: #fafafa; }
    .top-banner {
      background: #111827; color: #f9fafb; padding: 10px 20px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      font-size: 14px;
    }
    .top-banner a {
      color: #38bdf8; text-decoration: none; font-weight: 600;
      padding: 6px 12px; border: 1px solid #38bdf8; border-radius: 6px;
    }
    .top-banner a:hover { background: rgba(56, 189, 248, 0.15); }
  </style>
</head>
<body>
  <div class="top-banner">
    <div><strong>AI Workers Log &amp; Health Gateway</strong> — OpenAPI / Swagger Docs</div>
    <div>
      <a href="/ui">Mở Realtime Logs Playground (/ui) →</a>
    </div>
  </div>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script>
    window.onload = function () {
      SwaggerUIBundle({
        url: "/openapi.json",
        dom_id: "#swagger-ui",
        deepLinking: true,
        persistAuthorization: true,
        docExpansion: "list"
      });
    };
  </script>
</body>
</html>`;
}

module.exports = { buildOpenApiSpec, renderSwaggerHtml };
