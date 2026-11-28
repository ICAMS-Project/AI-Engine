<h1 align="center">iCAMS AI Workers</h1>

<h3 align="center">Distributed Audio &amp; Meeting Intelligence Pipeline</h3>

<p align="center">
Hệ thống 6 microservice AI xử lý trọn gói âm thanh cuộc họp: tách câu theo giọng nói, định danh người phát biểu,<br>
phiên âm tiếng Việt, vector hóa ngữ nghĩa và tổng hợp biên bản họp có trích dẫn nguồn.<br>
Built on FastAPI &amp; RabbitMQ · CUDA / Apple Silicon MPS / CPU · Orchestrated with PM2
</p>

<p align="center">
<b>Health API:</b> <code>http://localhost:8999/health</code> · <b>Swagger UI:</b> <code>http://localhost:8999/docs</code> · <b>Live Logs UI:</b> <code>http://localhost:8999/ui</code>
</p>

---

## Why

Một file ghi âm cuộc họp dài hàng chục phút chứa nhiều người nói đan xen, tiếng ồn nền và các quyết định quan trọng nằm rải rác. Nếu nhồi toàn bộ quy trình xử lý (VAD, Speaker Recognition, Whisper STT, Vector Embedding, LLM Summarization) vào chung một service nguyên khối, chỉ một tác vụ nặng cũng đủ làm nghẽn toàn bộ hệ thống và không thể mở rộng độc lập từng khâu.

**iCAMS AI Workers** tách mỗi bài toán AI thành một worker độc lập giao tiếp qua **RabbitMQ** (bất đồng bộ theo sự kiện) kết hợp **FastAPI** (gọi trực tiếp để kiểm thử). Mỗi worker chỉ giữ đúng một mô hình trong VRAM/RAM, xử lý tuần tự với `prefetch_count=1`, tự duy trì heartbeat và trả kết quả về hàng đợi đích (`*-result`).

## What it does

Từ một file video hoặc âm thanh cuộc họp thô trên S3 / RustFS, hệ thống tự động biến đổi thành dữ liệu có cấu trúc cho Backend NestJS và Frontend:

- **Tách phân đoạn giọng nói (`WK-payannote`)** — chuẩn hóa WAV 16kHz Mono, lọc khoảng lặng và cắt từng câu hợp lệ đẩy lên RustFS.
- **Định danh người nói (`WK-speechBrain`)** — trích xuất vector giọng nói 192 chiều bằng ECAPA-TDNN và đối sánh Cosine Similarity với hồ sơ giọng mẫu.
- **Phiên âm tiếng Việt theo lô (`WK-stt`)** — tải và cache file audio gốc một lần, cắt từng đoạn theo timestamp và phiên âm bằng OpenAI Whisper.
- **Vector hóa ngữ nghĩa (`WK-tran-embedding`)** — sinh embedding 1024 chiều bằng `BAAI/bge-m3` phục vụ tìm kiếm ngữ nghĩa và RAG trên nội dung cuộc họp.
- **Tổng hợp biên bản cuộc họp v2 (`WK-llm`)** — trích xuất tiêu đề, tóm tắt, kết luận, mảng `key_decisions` và `action_items` kèm danh sách UUID `transcript_ids` làm bằng chứng truy vết.
- **Giám sát & stream log realtime (`WK-log-gateway`)** — cung cấp `/health`, Swagger `/docs` và đẩy log thời gian thực của toàn bộ PM2 workers ra Frontend qua **SSE** và **WebSocket**.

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
        GW["WK-log-gateway :8999\nPM2 Bus · SSE · WS · Health"]
    end

    BE["NestJS Backend"] <-->|Publish / Consume| RMQ
    RMQ <--> W1 & W2 & W3 & W4 & W5
    W1 & W2 & W3 <-->|Download / Upload Audio| S3
    GW -.->|Monitor & Tail Logs| W1 & W2 & W3 & W4 & W5
    FE["Frontend UI"] -->|GET /health · SSE · WS| GW
```

1. **Diarize & Slice** (`WK-payannote`). Nhận URL video/audio từ queue `diarization-audio`, tải file về, trích xuất âm thanh chuẩn 16kHz Mono, chạy `pyannote/segmentation-3.0` để tách các phân đoạn có tiếng người (`>= MIN_SEGMENT_DURATION`), cắt thành từng file segment đẩy lên RustFS bucket `meeting-diarize` và trả danh sách segment về `diarization-audio-result`.
2. **Enroll & Identify Speaker** (`WK-speechBrain`). Lắng nghe 2 luồng:
   - `embedding-audio`: trích xuất voice vector mẫu của nhân sự khi đăng ký giọng nói và trả về `embedding-audio-result`.
   - `Identification`: nhận danh sách segments của cuộc họp, so khớp vector giọng từng đoạn với danh sách `voiceProfiles` và trả tên người nói + điểm tương đồng về `Identification-result`.
3. **Batch Transcribe** (`WK-stt`). Nhận mảng segments từ `stt-audio`, cache file audio gốc theo URL để tránh tải lặp, cắt từng đoạn theo `startTime`/`endTime`, chạy Whisper (`large`) trên GPU/MPS và trả toàn bộ văn bản phiên âm về `stt-audio-result`.
4. **Embed Transcripts** (`WK-tran-embedding`). Nhận danh sách câu thoại đã phiên âm từ `embedding-audio-tran`, chuẩn hóa văn bản, mã hóa batch bằng `BAAI/bge-m3` (1024 chiều, L2-normalized) và trả về `embedding-audio-tran-result`.
5. **Summarize & Ground Decisions** (`WK-llm` v2). Nhận toàn bộ transcript cuộc họp (kèm UUID từng câu) từ `processing-transcription`, gọi Ollama (`qwen2.5:3b`) sinh biên bản chuẩn `snake_case` gồm `meeting_minutes`, `key_decisions` và `action_items` (mỗi quyết định và đầu việc đều gắn mảng `transcript_ids` dẫn chứng) rồi đẩy về `processing-transcription-result`.
6. **Observe & Stream Logs** (`WK-log-gateway`). Kết nối trực tiếp vào `pm2.launchBus()` để phát trực tiếp `stdout`/`stderr` của cả 5 worker qua SSE (`/logs/stream`) và WebSocket (`/ws/logs`), đồng thời kiểm tra tình trạng sống thực tế qua `/health`.

| Piece | Port | What it does |
|---|:---:|---|
| [`WK-payannote/`](WK-payannote/README.md) | `8008` | Tách phân đoạn giọng nói bằng `pyannote/segmentation-3.0`, cắt WAV 16kHz và upload lên RustFS / S3 |
| [`WK-speechBrain/`](WK-speechBrain/README.md) | `7894` | Trích xuất embedding giọng nói (`speechbrain/spkrec-ecapa-voxceleb`) và định danh người nói theo Cosine Similarity |
| [`WK-stt/`](WK-stt/main.py) | `8088` | Phiên âm tiếng Việt bằng OpenAI Whisper hỗ trợ cả Batch Mode (kèm audio caching) và Single Segment Mode |
| [`WK-tran-embedding/`](WK-tran-embedding/README.md) | `7895` | Sinh vector ngữ nghĩa 1024 chiều cho từng câu transcript bằng `BAAI/bge-m3` (`sentence-transformers`) |
| [`WK-llm/`](WK-llm/README.md) | `8888` | Tổng hợp biên bản cuộc họp v2 (`meeting_minutes`, `key_decisions`, `action_items` kèm `transcript_ids`) qua Ollama |
| [`WK-log-gateway/`](WK-log-gateway/README.md) | `8999` | Gateway Node.js cung cấp `/health`, `/workers`, `/logs/history`, stream log realtime (SSE & WebSocket), Swagger `/docs` và `/ui` |

Chi tiết schema payload và hướng dẫn riêng của từng service nằm trong [`WK-payannote/README.md`](WK-payannote/README.md), [`WK-speechBrain/README.md`](WK-speechBrain/README.md), [`WK-tran-embedding/README.md`](WK-tran-embedding/README.md), [`WK-llm/README.md`](WK-llm/README.md) và [`WK-log-gateway/README.md`](WK-log-gateway/README.md).

## Repository layout

```text
WK-payannote/       FastAPI + RabbitMQ worker tách phân đoạn âm thanh (PyAnnote + MinIO/RustFS)
WK-speechBrain/     FastAPI + RabbitMQ worker trích xuất voice profile & nhận diện người nói (ECAPA-TDNN)
WK-stt/             FastAPI + RabbitMQ worker phiên âm giọng nói sang văn bản (OpenAI Whisper)
WK-tran-embedding/  FastAPI + RabbitMQ worker vector hóa câu thoại (SentenceTransformers BAAI/bge-m3)
WK-llm/             FastAPI + RabbitMQ worker tóm tắt biên bản họp v2, quyết định & công việc (Ollama)
WK-log-gateway/     Node.js gateway stream PM2 logs realtime (SSE + WebSocket), Swagger UI (/docs) & Playground (/ui)
ecosystem.config.js Cấu hình PM2 tổng hợp tự động phân giải đường dẫn động (__dirname) trên mọi hệ điều hành
setup.sh            Script tự động khởi tạo .env, Python venv, pip packages và npm dependencies
start.sh            Script 1 lệnh: kiểm tra môi trường qua setup.sh và khởi chạy toàn bộ PM2 services
set-env.sh          Tiện ích đổi nhanh biến môi trường đồng loạt trên tất cả WK-*/.env và tự restart PM2
```

## Run it on any machine

Yêu cầu hệ thống: **Python 3.10+**, **Node.js 18+**, **npm**, **ffmpeg** và **Ollama** (chạy model `qwen2.5:3b` cho `WK-llm`). Tương thích **Linux (Ubuntu/Debian)**, **macOS (Apple Silicon / Intel)** và **Windows (WSL2 / Git Bash)**.

```bash
# 1. Tự động kiểm tra công cụ, tạo .env (từ .env.example), tạo venv, cài thư viện và bật toàn bộ 6 app trên PM2
./start.sh

# 2. Đổi nhanh địa chỉ RabbitMQ hoặc HuggingFace Token đồng loạt cho cả 6 service rồi tự restart PM2
./set-env.sh --restart RABBITMQ_HOST 100.103.219.4
./set-env.sh --restart HF_TOKEN hf_your_token_here

# 3. Nếu cập nhật requirements.txt và muốn ép cài đặt lại toàn bộ thư viện Python/Node
./setup.sh --install
```

Khi chạy `./start.sh` lần đầu trên một máy mới, script sẽ:
1. Kiểm tra `python3`, `node`, `npm`, `ffmpeg` và tự cài đặt `pm2` global nếu máy chưa có.
2. Tự động copy `.env.example` sang `.env` trong từng thư mục `WK-*` (nếu chưa có `.env`).
3. Tự tạo mới `venv` riêng cho từng worker Python, cài đầy đủ `requirements.txt`, cài `node_modules` cho `WK-log-gateway`, rồi khởi chạy cả 6 tiến trình qua [`ecosystem.config.js`](ecosystem.config.js).

## Queues & API Reference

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
| `GET /openapi.json` | JSON | Đặc tả OpenAPI 3.0.3 dùng để import vào Postman hoặc sinh kiểu dữ liệu TypeScript |
| `GET /ui` | HTML | Giao diện **Realtime Logs & Health Playground** xem trực tiếp log 5 worker qua SSE / WebSocket |
| `GET /workers` | REST | Danh sách tiến trình PM2 cùng trạng thái `online/stopped`, PID, CPU, RAM, uptime, số lần restart |
| `GET /logs/history` | REST | Lấy `N` dòng log gần nhất từ file log PM2 (`?app=all&lines=100&stream=all`) |
| `GET /logs/stream` | SSE | Stream log realtime qua `EventSource` (`?app=all&history=50&stream=all`) |
| `WS /ws/logs` | WebSocket | Stream log realtime qua WebSocket, hỗ trợ đổi bộ lọc động không cần kết nối lại (`{"action":"subscribe","app":"wk-llm"}`) |

## Things worth knowing

- **Dual-input architecture trên mọi worker.** Mỗi worker khởi chạy consumer RabbitMQ trong một daemon thread ngay tại sự kiện `lifespan` của FastAPI. Nhờ vậy mỗi service vừa tự động tiêu thụ message từ queue trong production, vừa mở sẵn REST API (`/docs`) để test độc lập từng model.
- **Giữ kết nối RabbitMQ sống khi suy luận AI kéo dài.** Tác vụ nặng như tách câu cả video hoặc phiên âm 70+ segments có thể mất vài phút. Thay vì chặn luồng chính làm đứt kết nối AMQP, mọi worker đều đẩy tác vụ AI sang `threading.Thread` riêng và gọi `ch.connection.sleep(1.0)` liên tục ở luồng chính để duy trì heartbeat với RabbitMQ.
- **Tự động chọn phần cứng tăng tốc (`CUDA` → `MPS` → `CPU`).** Các hàm `get_device()` tự động ưu tiên GPU NVIDIA (`cuda`) trên máy chủ Linux/Windows, chuyển sang Apple Silicon GPU (`mps`) trên máy Mac dòng M, và fallback về `cpu` nếu không có GPU. Có thể ép cố định bằng biến `DEVICE` trong `.env`.
- **Caching audio gốc thông minh trong `WK-stt`.** Khi chạy chế độ Batch STT với hàng chục segments cùng trỏ về một file ghi âm lớn (hoặc từng file cắt sẵn), `WK-stt` cache file đã tải theo URL trong phạm vi batch và tự động dọn sạch toàn bộ file `temp_*` trong khối `finally`.
- **Truy vết nguồn câu thoại trong `WK-llm` version 2.** Khác với bản v1 chỉ xuất chuỗi văn bản đơn thuần, `WK-llm` v2 chuẩn hóa toàn bộ đầu ra về `snake_case` và bắt buộc gắn mảng `transcript_ids` (UUID của các câu thoại gốc) vào từng phần tử trong `key_decisions` và `action_items`.
- **Không phụ thuộc đường dẫn máy cục bộ.** `ecosystem.config.js` sử dụng `path.join(__dirname, ...)` và `WK-log-gateway` tự động dò `npm root -g`, đảm bảo repo có thể `git pull` và chạy `./start.sh` ở bất kỳ thư mục hay tài khoản người dùng nào.
