# WK-log-gateway

Service Node.js nhẹ dùng `pm2.launchBus()` để đẩy toàn bộ log realtime của các AI worker trên PM2 ra cho Frontend qua **WebSocket**, kèm API **Health Check** và **Swagger UI (`/docs`)**.

## Endpoints

| Method | Endpoint | Mô tả |
| :--- | :--- | :--- |
| `GET` | `/docs` | Giao diện **Swagger UI** để FE xem schema và test thử các API REST. |
| `GET` | `/health` | Kiểm tra gateway + trạng thái PM2 & HTTP alive của toàn bộ AI worker. Dùng `?probe=false` để bỏ qua HTTP ping, `?strict=true` để trả HTTP 503 khi có worker chết. |
| `GET` | `/workers` | Danh sách các worker trên PM2 kèm `status`, `pid`, `cpu`, `memory_mb`, `restarts`, `uptime_ms`. |
| `WS` | `/ws/logs?app=all&history=50&stream=all` | Stream log realtime qua **WebSocket**. Hỗ trợ đổi bộ lọc động: `{"action":"subscribe","app":"wk-llm"}`. |

## Bảo mật (tùy chọn)
Đặt `API_KEY` trong `.env`. Khi bật, mọi endpoint (trừ `/health` và `/docs`) yêu cầu 1 trong 3 cách:
- Header: `x-api-key: <API_KEY>`
- Header: `Authorization: Bearer <API_KEY>`
- Query param (cho WebSocket trên trình duyệt): `?token=<API_KEY>`

## Ví dụ gọi từ Frontend

### 1. Check Health
```js
const res = await fetch("http://<IP_MAY_MAC>:8999/health");
const data = await res.json();
// data.status === "ok" | "degraded"
// data.workers -> trạng thái từng worker (alive, status, http_alive, cpu, memory_mb)
```

### 2. Stream Realtime Logs bằng WebSocket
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
