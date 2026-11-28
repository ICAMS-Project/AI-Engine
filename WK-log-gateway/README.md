# WK-log-gateway

Service Node.js nhẹ dùng `pm2.launchBus()` để đẩy toàn bộ log realtime của các AI worker trên PM2 ra cho Frontend (hỗ trợ cả **SSE** và **WebSocket**), kèm API **Health Check**.

## Endpoints

| Method | Endpoint | Mô tả |
| :--- | :--- | :--- |
| `GET` | `/docs` | Giao diện **Swagger UI** (OpenAPI 3.0) để FE xem schema và test thử các API REST. |
| `GET` | `/openapi.json` | File schema OpenAPI 3.0.3 chuẩn (có thể import thẳng vào Postman / OpenAPI Generator). |
| `GET` | `/ui` | Trang **Realtime Logs & Health Playground** để xem trạng thái 5 worker và test trực tiếp SSE / WebSocket. |
| `GET` | `/health` | Kiểm tra gateway + trạng thái PM2 & HTTP alive của toàn bộ AI worker. Dùng `?probe=false` để bỏ qua HTTP ping, `?strict=true` để trả HTTP 503 khi có worker chết. |
| `GET` | `/workers` | Danh sách các worker trên PM2 kèm `status`, `pid`, `cpu`, `memory_mb`, `restarts`, `uptime_ms`. |
| `GET` | `/logs/history?app=all&lines=100&stream=all` | Lấy N dòng log gần nhất từ file log PM2 (`app` có thể là `all`, `wk-llm`, hoặc `wk-stt,wk-llm`). |
| `GET` | `/logs/stream?app=all&history=50&stream=all` | Stream log realtime qua **SSE (`EventSource`)**. |
| `WS` | `/ws/logs?app=all&history=50&stream=all` | Stream log realtime qua **WebSocket**. Hỗ trợ đổi bộ lọc động: `{"action":"subscribe","app":"wk-llm"}`. |

## Bảo mật (tùy chọn)
Đặt `API_KEY` trong `.env`. Khi bật, mọi endpoint (trừ `/health`) yêu cầu 1 trong 3 cách:
- Header: `x-api-key: <API_KEY>`
- Header: `Authorization: Bearer <API_KEY>`
- Query param (cho SSE/WS trên trình duyệt): `?token=<API_KEY>`

## Ví dụ gọi từ Frontend

### 1. Check Health
```js
const res = await fetch("http://<IP_MAY_MAC>:8999/health");
const data = await res.json();
// data.status === "ok" | "degraded"
// data.workers -> trạng thái từng worker (alive, status, http_alive, cpu, memory_mb)
```

### 2. Stream Realtime Logs bằng SSE (`EventSource`)
```js
const es = new EventSource("http://<IP_MAY_MAC>:8999/logs/stream?app=all&history=50");
es.addEventListener("log", (e) => {
  const log = JSON.parse(e.data);
  console.log(`[${log.app}][${log.stream}] ${log.message}`);
});
```

### 3. Stream Realtime Logs bằng WebSocket
```js
const ws = new WebSocket("ws://<IP_MAY_MAC>:8999/ws/logs?app=all&history=50");
ws.onmessage = (e) => {
  const { event, data } = JSON.parse(e.data);
  if (event === "log") {
    console.log(`[${data.app}][${data.stream}] ${data.message}`);
  }
};
// Đổi worker đang xem mà không cần reconnect:
ws.send(JSON.stringify({ action: "subscribe", app: "wk-llm,wk-stt" }));
```
