<h1 align="center">iCAMS AI Workers</h1>

<h3 align="center">Distributed Audio &amp; Meeting Intelligence Pipeline</h3>

<p align="center">
Hệ thống microservice AI xử lý trọn gói âm thanh cuộc họp: tách câu theo giọng nói, định danh người phát biểu,<br>
phiên âm tiếng Việt, vector hóa ngữ nghĩa và tổng hợp biên bản họp có trích dẫn nguồn.<br>
Built on FastAPI &amp; RabbitMQ · CUDA / Apple Silicon MPS / CPU · Orchestrated with PM2
</p>

<p align="center">
<b>Health API:</b> <code>http://localhost:8999/health</code> · <b>Swagger UI:</b> <code>http://localhost:8999/docs</code> · <b>Realtime Logs WS:</b> <code>ws://localhost:8999/ws/logs</code>
</p>

---

## Why

Một file ghi âm cuộc họp dài hàng chục phút chứa nhiều người nói đan xen, tiếng ồn nền và các quyết định quan trọng nằm rải rác. Nếu dồn toàn bộ quy trình xử lý (VAD, nhận diện giọng nói, Whisper STT, vector embedding và LLM tóm tắt) vào chung một service nguyên khối, chỉ một tác vụ nặng cũng đủ làm nghẽn toàn bộ hệ thống và không thể mở rộng độc lập từng khâu.

**iCAMS AI Workers** tách mỗi bài toán AI thành một worker độc lập giao tiếp qua **RabbitMQ** (xử lý bất đồng bộ theo sự kiện) kết hợp **FastAPI** (gọi REST trực tiếp để kiểm thử). Mỗi worker chỉ giữ đúng một mô hình trong VRAM/RAM, xử lý tuần tự với `prefetch_count=1` và tự động duy trì heartbeat trong suốt thời gian suy luận.

## What it does

Từ một file video hoặc âm thanh cuộc họp thô trên S3 / RustFS, pipeline tự động trích xuất và trả về dữ liệu có cấu trúc cho Backend NestJS và Frontend: tách phân đoạn giọng nói, định danh người phát biểu, phiên âm tiếng Việt, sinh vector ngữ nghĩa 1024 chiều và tổng hợp biên bản cuộc họp v2 kèm **`transcript_ids` làm bằng chứng truy vết cho từng quyết định và đầu việc.**

**Cross-platform & Hardware-aware**: tự động ưu tiên GPU NVIDIA (`cuda`) trên Linux/Windows, Apple Silicon (`mps`) trên macOS và fallback về `cpu` khi không có GPU.

## How it works

```mermaid
flowchart LR
    subgraph Storage["Storage & Broker"]
        S3[("RustFS / S3")]
        RMQ[["RabbitMQ :5672"]]
    end

    subgraph Workers["AI Worker Node (PM2 Managed)"]
        W1["WK-payannote :8008\npyannote/segmentation-3.0"]
        W2["WK-speechBrain :7894\nECAPA-TDNN"]
        W3["WK-stt :8088\nOpenAI Whisper"]
        W4["WK-tran-embedding :7895\nBAAI/bge-m3"]
        W5["WK-llm :8888 (v2)\nOllama qwen2.5:3b"]
        GW["WK-log-gateway :8999\nPM2 Bus · WS · Health"]
    end

    BE["NestJS Backend"] <-->|Publish / Consume| RMQ
    RMQ <--> W1 & W2 & W3 & W4 & W5
    W1 & W2 & W3 <-->|Download / Upload Audio| S3
    GW -.->|Monitor & Tail Logs| W1 & W2 & W3 & W4 & W5
    FE["Frontend UI"] -->|GET /health · WS /ws/logs| GW
```

1. **Diarize & Slice** (`WK-payannote`). Nhận URL video/audio từ queue `diarization-audio`, chuẩn hóa về WAV 16kHz Mono, chạy `pyannote/segmentation-3.0` lọc các đoạn có tiếng nói (`>= MIN_SEGMENT_DURATION`), cắt từng segment đẩy lên RustFS bucket `meeting-diarize` và trả danh sách về `diarization-audio-result`.
2. **Enroll & Identify Speaker** (`WK-speechBrain`). Lắng nghe 2 queue: `embedding-audio` để trích xuất vector giọng mẫu 192 chiều khi đăng ký nhân sự, và `Identification` để so khớp Cosine Similarity từng đoạn thoại với `voiceProfiles`, trả tên người nói về `Identification-result`.
3. **Batch Transcribe** (`WK-stt`). Nhận mảng segments từ `stt-audio`, cache file audio gốc theo URL để tránh tải lặp, cắt từng đoạn theo `startTime`/`endTime`, phiên âm tiếng Việt bằng OpenAI Whisper (`large`) và trả text về `stt-audio-result`.
4. **Embed Transcripts** (`WK-tran-embedding`). Nhận danh sách câu thoại đã phiên âm từ `embedding-audio-tran`, chuẩn hóa văn bản, mã hóa batch bằng `BAAI/bge-m3` (1024 chiều, L2-normalized) phục vụ tìm kiếm ngữ nghĩa và trả về `embedding-audio-tran-result`.
5. **Summarize & Ground Decisions** (`WK-llm` v2). Nhận toàn bộ transcript cuộc họp (kèm UUID từng câu) từ `processing-transcription`, gọi Ollama (`qwen2.5:3b`) sinh biên bản chuẩn `snake_case` gồm `meeting_minutes`, `key_decisions` và `action_items` (mỗi mục đều gắn mảng `transcript_ids` dẫn chứng) rồi đẩy về `processing-transcription-result`.
6. **Observe & Stream Logs** (`WK-log-gateway`). Kết nối trực tiếp vào `pm2.launchBus()` để đẩy `stdout`/`stderr` realtime của cả 5 worker qua WebSocket (`/ws/logs`), đồng thời cung cấp `/health`, `/workers` và Swagger UI (`/docs`).

| Piece | Where | What it does |
|---|---|---|
| `WK-payannote` | `:8008` · `diarization-audio` | Tách phân đoạn giọng nói bằng `pyannote/segmentation-3.0`, cắt WAV 16kHz và upload lên RustFS / S3 |
| `WK-speechBrain` | `:7894` · `embedding-audio`, `Identification` | Trích xuất voice embedding (`spkrec-ecapa-voxceleb`) và định danh người nói theo Cosine Similarity |
| `WK-stt` | `:8088` · `stt-audio` | Phiên âm tiếng Việt bằng OpenAI Whisper hỗ trợ Batch Mode (kèm audio caching) và Single Segment Mode |
| `WK-tran-embedding` | `:7895` · `embedding-audio-tran` | Sinh vector ngữ nghĩa 1024 chiều cho từng câu transcript bằng `BAAI/bge-m3` (`sentence-transformers`) |
| `WK-llm` (v2) | `:8888` · `processing-transcription` | Tổng hợp biên bản họp (`meeting_minutes`, `key_decisions`, `action_items` kèm `transcript_ids`) qua Ollama |
| `WK-log-gateway` | `:8999` · `HTTP / WS` | Gateway Node.js cung cấp `/health`, `/workers`, stream log realtime (`WS /ws/logs`) và Swagger UI (`/docs`) |

Chi tiết schema payload và cấu hình riêng của từng service nằm trong [`WK-payannote/README.md`](WK-payannote/README.md), [`WK-speechBrain/README.md`](WK-speechBrain/README.md), [`WK-tran-embedding/README.md`](WK-tran-embedding/README.md), [`WK-llm/README.md`](WK-llm/README.md) và [`WK-log-gateway/README.md`](WK-log-gateway/README.md).

## Repository layout

```text
WK-payannote/       FastAPI + RabbitMQ worker tách phân đoạn âm thanh (PyAnnote + MinIO/RustFS)
WK-speechBrain/     FastAPI + RabbitMQ worker trích xuất voice profile & định danh người nói (ECAPA-TDNN)
WK-stt/             FastAPI + RabbitMQ worker phiên âm giọng nói sang văn bản (OpenAI Whisper)
WK-tran-embedding/  FastAPI + RabbitMQ worker vector hóa câu thoại (SentenceTransformers BAAI/bge-m3)
WK-llm/             FastAPI + RabbitMQ worker tổng hợp biên bản họp v2, quyết định & công việc (Ollama)
WK-log-gateway/     Node.js gateway stream PM2 logs realtime (WebSocket), health check (/health) & Swagger (/docs)
ecosystem.config.js Cấu hình PM2 tổng hợp tự động phân giải đường dẫn động (__dirname) trên mọi hệ điều hành
setup.sh            Script tự động khởi tạo .env, Python venv, pip packages và npm dependencies
start.sh            Script 1 lệnh: kiểm tra môi trường qua setup.sh và khởi chạy toàn bộ 6 app trên PM2
set-env.sh          Tiện ích cập nhật nhanh 1 biến môi trường trên toàn bộ WK-*/.env và tự restart PM2
```

## Run it locally

Yêu cầu hệ thống: **Python 3.10+**, **Node.js 18+**, **npm**, **ffmpeg** và **Ollama** (đã kéo model `qwen2.5:3b` cho `WK-llm`). Tương thích **Linux (Ubuntu/Debian)**, **macOS (Apple Silicon / Intel)** và **Windows (WSL2 / Git Bash)**.

```bash
# 1. Cài đặt môi trường (nếu máy mới) và khởi chạy toàn bộ 6 service trên PM2
./start.sh

# 2. Hoặc chỉ chạy bước cài đặt / ép cài lại toàn bộ thư viện khi requirements.txt thay đổi
./setup.sh --install

# 3. Kiểm tra nhanh trạng thái sống của toàn bộ worker sau khi khởi động
curl http://localhost:8999/health
```

Khi chạy `./start.sh` lần đầu trên một máy mới, script tự động kiểm tra `python3`, `node`, `npm`, `ffmpeg`, cài `pm2` global nếu thiếu, sao chép `.env.example` sang `.env` cho từng thư mục `WK-*`, khởi tạo `venv` riêng, cài đầy đủ dependencies và bật cả 6 tiến trình qua [`ecosystem.config.js`](ecosystem.config.js).

## Configure & monitor

### Đổi nhanh biến môi trường hàng loạt

```bash
# Cập nhật IP RabbitMQ hoặc HuggingFace Token cho tất cả WK-*/.env và tự động restart PM2
./set-env.sh --restart RABBITMQ_HOST 100.103.219.4
./set-env.sh --restart HF_TOKEN hf_your_token_here
```

### RabbitMQ Queues (`PORT 5672`)

| Worker | Input Queue (Consume) | Output Queue (Publish) | Payload chính |
|---|---|---|---|
| `wk-payannote` | `diarization-audio` | `diarization-audio-result` | URL video/audio gốc → danh sách `segments` đã cắt và lưu trên RustFS |
| `wk-speechbrain` | `embedding-audio` | `embedding-audio-result` | Audio mẫu nhân sự → mảng `embedding` 192 chiều |
| `wk-speechbrain` | `Identification` | `Identification-result` | `voiceProfiles` + `segments` → danh sách segments đã gán `person` & `similarity` |
| `wk-stt` | `stt-audio` | `stt-audio-result` | Mảng `segments` (hoặc 1 segment) → `segments` kèm `text` / `transcript` |
| `wk-tran-embedding` | `embedding-audio-tran` | `embedding-audio-tran-result` | Mảng `transcripts` → vector `embedding` 1024 chiều cho từng câu |
| `wk-llm` (v2) | `processing-transcription` | `processing-transcription-result` | `transcripts` (kèm UUID) → `meeting_minutes`, `key_decisions`, `action_items` |

### Log & Health Gateway (`http://<HOST>:8999`)

| Endpoint | Giao thức | Mô tả |
|---|---|---|
| `GET /health` | REST | Kiểm tra gateway, kết nối PM2 và ping HTTP từng worker (`status: "ok" \| "degraded"`, `alive_workers: 5/5`) |
| `GET /docs` | HTML | Giao diện **Swagger UI** (OpenAPI 3.0.3) để Frontend xem schema và gọi thử API |
| `GET /workers` | REST | Danh sách tiến trình PM2 cùng trạng thái `online/stopped`, PID, CPU, RAM, uptime, số lần restart |
| `WS /ws/logs` | WebSocket | Stream log realtime qua WebSocket (`?app=all&history=50&stream=all`), hỗ trợ đổi bộ lọc động (`{"action":"subscribe","app":"wk-llm"}`) |

## Things worth knowing

- **Dual-input architecture trên mọi worker.** Mỗi worker khởi chạy consumer RabbitMQ trong một daemon thread ngay tại sự kiện `lifespan` của FastAPI, cho phép vừa tiêu thụ queue trong production vừa gọi REST API trực tiếp để debug từng model.
- **Giữ kết nối RabbitMQ sống khi suy luận AI kéo dài.** Tác vụ nặng như tách câu cả video hoặc phiên âm 70+ segments có thể mất vài phút; mọi worker đều đẩy phần xử lý sang `threading.Thread` riêng và gọi `ch.connection.sleep(1.0)` ở luồng chính để duy trì heartbeat AMQP.
- **Tự động chọn phần cứng tăng tốc (`CUDA` → `MPS` → `CPU`).** Hàm `get_device()` tự nhận diện GPU NVIDIA trên Linux/Windows, Apple Silicon GPU trên macOS và fallback về CPU khi cần; có thể ép cố định qua biến `DEVICE` trong `.env`.
- **Caching audio gốc thông minh trong `WK-stt`.** Ở chế độ Batch STT, khi nhiều segments trỏ cùng về một file audio lớn, `WK-stt` cache file đã tải theo URL trong phạm vi batch và tự dọn toàn bộ file `temp_*` trong khối `finally`.
- **Truy vết nguồn câu thoại trong `WK-llm` v2.** Toàn bộ payload đầu ra được chuẩn hóa về `snake_case` và gắn mảng `transcript_ids` (UUID câu thoại gốc) vào từng phần tử trong `key_decisions` và `action_items`.
- **Chạy được ở mọi thư mục và người dùng.** `ecosystem.config.js` dùng `path.join(__dirname, ...)` (tự phân biệt `venv/bin/python` và `venv/Scripts/python.exe`), còn `WK-log-gateway` tự dò `npm root -g` để khớp phiên bản PM2 daemon trên mọi máy.

## License

Internal AI service suite for **iCAMS**. Uses open-source models and libraries under their respective licenses (`pyannote.audio`, `speechbrain`, `openai-whisper`, `BAAI/bge-m3`, `Ollama`).
