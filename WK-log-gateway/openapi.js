function buildOpenApiSpec(serverUrl) {
  return {
    openapi: "3.0.3",
    info: {
      title: "AI Workers Log & Health Gateway",
      version: "1.0.0",
      description: [
        "Gateway kiểm tra **trạng thái sống (`/health`)**, danh sách **PM2 workers (`/workers`)** và stream **logs realtime qua WebSocket (`/ws/logs`)** cho Frontend.",
        "",
        "### WebSocket Realtime Logs Endpoint",
        "- **URL:** `ws://<host>:8999/ws/logs?app=all&history=50&stream=all`",
        "- **Query params:**",
        "  - `app`: `all` hoặc tên worker (`wk-payannote`, `wk-speechbrain`, `wk-stt`, `wk-llm`, `wk-tran-embedding`, có thể ghép bằng dấu phẩy `wk-llm,wk-stt`).",
        "  - `stream`: `all` | `out` | `err`",
        "  - `history`: số dòng log gần nhất gửi ngay khi vừa kết nối (`0` - `500`, mặc định `50`).",
        "  - `token`: `<API_KEY>` (nếu `API_KEY` được bật trong `.env`).",
        "- **Đổi filter động (client gửi lên):** `{\"action\": \"subscribe\", \"app\": \"wk-llm,wk-stt\", \"stream\": \"all\"}`",
        "- **Message nhận về:** `{\"event\": \"connected\" | \"log\" | \"subscribed\", \"data\": {...}}`"
      ].join("\n")
    },
    servers: serverUrl ? [{ url: serverUrl }] : [{ url: "/" }],
    tags: [
      { name: "Health", description: "Kiểm tra gateway và toàn bộ AI worker còn sống hay không" },
      { name: "Workers", description: "Thông tin tiến trình PM2 (CPU, RAM, uptime, restarts)" }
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
          description: "Dùng cho WebSocket hoặc REST query từ trình duyệt"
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
      }
    }
  };
}

function renderSwaggerHtml(serverUrl) {
  const specJson = JSON.stringify(buildOpenApiSpec(serverUrl));
  return `<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AI Workers Gateway — Swagger Docs</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css" />
  <style>
    body { margin: 0; background: #fafafa; }
  </style>
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script>
    window.onload = function () {
      SwaggerUIBundle({
        spec: ${specJson},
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
