<h1 align="center">iCAMS AI Workers</h1>

<h3 align="center">Hệ Thống Xử Lý Âm Thanh &amp; Tổng Hợp Biên Bản Cuộc Họp Phân Tán</h3>

<p align="center">
Tổ hợp các AI worker độc lập giúp chuyển đổi bản ghi âm cuộc họp thô thành transcript theo từng người nói,<br>
vector ngữ nghĩa và biên bản cuộc họp có truy vết nguồn quyết định &amp; công việc.<br>
Xây dựng trên FastAPI &amp; RabbitMQ · CUDA / Apple Silicon MPS / CPU · Điều phối bằng PM2
</p>

---

## Tại sao xây dựng kiến trúc này

Một file ghi âm cuộc họp kéo dài hàng chục phút thường có nhiều người nói đan xen, tạp âm nền và các quyết định quan trọng nằm rải rác. Nếu dồn toàn bộ quy trình xử lý (Voice Activity Detection, nhận diện người nói, Whisper STT, vector embedding và LLM tóm tắt) vào chung một service nguyên khối, chỉ một tác vụ nặng cũng có thể làm nghẽn toàn hệ thống và không thể mở rộng độc lập từng khâu.

**iCAMS AI Workers** tách mỗi bước xử lý AI thành một worker độc lập giao tiếp qua **RabbitMQ** (xử lý bất đồng bộ theo sự kiện) kết hợp **FastAPI** (cung cấp REST API để kiểm thử riêng lẻ). Mỗi worker chỉ giữ đúng một mô hình trong VRAM/RAM, xử lý tuần tự với `prefetch_count=1` và duy trì heartbeat AMQP trên luồng riêng trong suốt quá trình suy luận.

## Hệ thống làm được gì

Từ một file video hoặc âm thanh cuộc họp thô, pipeline AI tự động trích xuất dữ liệu có cấu trúc gắn liền với từng người nói:

- **Tách phân đoạn giọng nói (`WK-payannote`)** — chuẩn hóa âm thanh sang WAV 16kHz Mono, lọc khoảng lặng và cắt từng đoạn thoại hợp lệ.
- **Trích xuất &amp; Định danh người nói (`WK-speechBrain`)** — tạo vector giọng nói 192 chiều bằng ECAPA-TDNN và đối sánh với hồ sơ giọng mẫu bằng Cosine Similarity.
- **Phiên âm tiếng nói theo lô (`WK-stt`)** — cache file âm thanh gốc theo từng batch, cắt đoạn theo timestamp và phiên âm tiếng Việt bằng OpenAI Whisper.
- **Vector hóa ngữ nghĩa (`WK-tran-embedding`)** — sinh vector embedding 1024 chiều chuẩn hóa L2 bằng `BAAI/bge-m3` phục vụ tìm kiếm ngữ nghĩa và RAG.
- **Tổng hợp biên bản cuộc họp v2 (`WK-llm`)** — trích xuất `meeting_minutes`, `key_decisions` và `action_items`, gắn kèm mảng `transcript_ids` (UUID) làm bằng chứng truy vết cho từng mục.

**Tự động tối ưu phần cứng**: mặc định tự chọn NVIDIA GPU (`cuda`) trên Linux/Windows, Apple Silicon (`mps`) trên macOS, hoặc tự động lùi về `cpu`.

## Cách hoạt động

![iCAMS AI Workers pipeline: RabbitMQ and Object Storage connected to the five AI workers and local inference runtimes](brand/how-it-works.png)

1. **Tách đoạn &amp; Cắt audio (`WK-payannote`)** — Nhận URL media từ queue `diarization-audio`, chuyển đổi sang WAV 16kHz Mono, chạy `pyannote/segmentation-3.0` (`>= MIN_SEGMENT_DURATION`), upload các đoạn đã cắt lên Object Storage và trả metadata về queue `diarization-audio-result`.
2. **Đăng ký &amp; Định danh người nói (`WK-speechBrain`)** — Lắng nghe 2 queue: `embedding-audio` trích xuất vector giọng nói 192 chiều cho hồ sơ mẫu, trong khi `Identification` đối chiếu các segment cuộc họp với `voiceProfiles` và trả nhãn người nói về `Identification-result`.
3. **Phiên âm hàng loạt (`WK-stt`)** — Nhận danh sách segment từ `stt-audio`, cache file âm thanh gốc theo URL, cắt theo `startTime`/`endTime` (hoặc dùng trực tiếp nếu là file đã cắt sẵn), chạy OpenAI Whisper (`large`) và trả transcript về `stt-audio-result`.
4. **Vector hóa câu thoại (`WK-tran-embedding`)** — Nhận các câu đã phiên âm từ `embedding-audio-tran`, chuẩn hóa văn bản, mã hóa theo batch thành vector 1024 chiều bằng `BAAI/bge-m3` và trả kết quả về `embedding-audio-tran-result`.
5. **Tóm tắt &amp; Truy vết (`WK-llm` v2)** — Nhận toàn bộ transcript cuộc họp (kèm UUID từng câu) từ `processing-transcription`, gửi tới Ollama (`qwen2.5:3b`) để tạo `meeting_minutes`, `key_decisions` và `action_items` chuẩn `snake_case` gắn với `transcript_ids` trên queue `processing-transcription-result`.

| Thành phần | Port | Queue đầu vào | Chức năng chính |
|---|:---:|---|---|
| [`WK-payannote`](WK-payannote/README.md) | `8008` | `diarization-audio` | Tách phân đoạn giọng nói (`pyannote/segmentation-3.0`), cắt WAV 16kHz và upload lên Object Storage |
| [`WK-speechBrain`](WK-speechBrain/README.md) | `7894` | `embedding-audio`, `Identification` | Trích xuất voiceprint 192 chiều (`spkrec-ecapa-voxceleb`) và định danh người nói theo Cosine Similarity |
| [`WK-stt`](WK-stt/main.py) | `8088` | `stt-audio` | Phiên âm tiếng Việt bằng OpenAI Whisper hỗ trợ Batch Mode (có cache audio) và Single Mode |
| [`WK-tran-embedding`](WK-tran-embedding/README.md) | `7895` | `embedding-audio-tran` | Sinh vector ngữ nghĩa 1024 chiều bằng `BAAI/bge-m3` (`sentence-transformers`) |
| [`WK-llm`](WK-llm/README.md) | `8888` | `processing-transcription` | Trích xuất biên bản họp, `key_decisions` và `action_items` gắn `transcript_ids` qua Ollama |
| [`WK-log-gateway`](WK-log-gateway/README.md) | `8999` | — | Gateway nhẹ kiểm tra health PM2 và stream log realtime qua WebSocket |

Chi tiết cấu trúc payload và cấu hình riêng của từng service được tài liệu hóa trong [`WK-payannote/README.md`](WK-payannote/README.md), [`WK-speechBrain/README.md`](WK-speechBrain/README.md), [`WK-tran-embedding/README.md`](WK-tran-embedding/README.md), [`WK-llm/README.md`](WK-llm/README.md) và [`WK-log-gateway/README.md`](WK-log-gateway/README.md).

## Cấu trúc thư mục

```text
WK-payannote/       FastAPI + RabbitMQ worker tách phân đoạn giọng nói (PyAnnote + S3/RustFS)
WK-speechBrain/     FastAPI + RabbitMQ worker trích xuất voiceprint & nhận diện người nói (ECAPA-TDNN)
WK-stt/             FastAPI + RabbitMQ worker phiên âm giọng nói theo lô & đơn lẻ (OpenAI Whisper)
WK-tran-embedding/  FastAPI + RabbitMQ worker sinh vector ngữ nghĩa cho transcript (BAAI/bge-m3)
WK-llm/             FastAPI + RabbitMQ worker tổng hợp biên bản họp v2 & truy vết quyết định (Ollama)
WK-log-gateway/     Node.js service kiểm tra health PM2 & stream log realtime qua WebSocket
ecosystem.config.js Cấu hình PM2 đa nền tảng tự phân giải đường dẫn động qua __dirname
brand/              Sơ đồ kiến trúc hệ thống (file nguồn là how-it-works.html)
setup.sh            Script khởi tạo .env, Python venv, cài pip packages và npm dependencies
start.sh            Script chạy 1 lệnh: gọi setup.sh và bật/restart toàn bộ tiến trình PM2
set-env.sh          Tiện ích cập nhật nhanh biến môi trường đồng loạt trên tất cả WK-*/.env
```

## Cài đặt &amp; Chạy cục bộ

Yêu cầu: **Python 3.10+**, **Node.js 18+**, **npm**, **ffmpeg** và **Ollama** (đã tải model `qwen2.5:3b` cho `WK-llm`). Chạy được trên **Linux**, **macOS** và **Windows (WSL2 / Git Bash)**.

```bash
# 1. Khởi tạo môi trường (trên máy mới) và chạy toàn bộ worker trên PM2
./start.sh

# 2. Hoặc ép cài lại toàn bộ thư viện Python & Node sau khi cập nhật requirements.txt
./setup.sh --install

# 3. Cập nhật nhanh một biến môi trường cho tất cả worker và restart PM2
./set-env.sh --restart RABBITMQ_HOST <RABBITMQ_HOST>
./set-env.sh --restart HF_TOKEN <YOUR_HF_TOKEN>
```

Ở lần chạy đầu tiên, `./start.sh` sẽ tự kiểm tra các công cụ hệ thống (`python3`, `node`, `npm`, `ffmpeg`), cài đặt `pm2` global nếu thiếu, sao chép từng file `.env.example` sang `.env`, tạo virtualenv riêng, cài đầy đủ dependencies và khởi chạy toàn bộ worker thông qua [`ecosystem.config.js`](ecosystem.config.js).

## Danh sách Queues

| Worker | Queue đầu vào (Consume) | Queue đầu ra (Publish) | Tóm tắt dữ liệu |
|---|---|---|---|
| `wk-payannote` | `diarization-audio` | `diarization-audio-result` | URL media → metadata các `segments` đã cắt &amp; URL lưu trữ |
| `wk-speechbrain` | `embedding-audio` | `embedding-audio-result` | URL giọng mẫu → vector `embedding` 192 chiều |
| `wk-speechbrain` | `Identification` | `Identification-result` | `voiceProfiles` + `segments` → `segments` kèm `person` &amp; `similarity` |
| `wk-stt` | `stt-audio` | `stt-audio-result` | Danh sách `segments` (hoặc 1 segment) → `segments` kèm `text` / `transcript` |
| `wk-tran-embedding` | `embedding-audio-tran` | `embedding-audio-tran-result` | `transcripts` → các vector `embedding` 1024 chiều |
| `wk-llm` (v2) | `processing-transcription` | `processing-transcription-result` | `transcripts` (kèm UUID) → `meeting_minutes`, `key_decisions`, `action_items` |

## Những điểm kỹ thuật đáng chú ý

- **Kiến trúc nhận việc song song (Dual-input).** Mỗi AI worker khởi chạy RabbitMQ consumer trên một daemon thread bên trong sự kiện `lifespan` của FastAPI, cho phép vừa tiêu thụ queue thực tế vừa mở sẵn REST endpoint cục bộ để test độc lập.
- **Duy trì heartbeat AMQP không chặn luồng.** Các tác vụ suy luận nặng (tách giọng cả cuộc họp hoặc phiên âm 70+ segments) chạy trên `threading.Thread` riêng trong khi luồng chính gọi `ch.connection.sleep(1.0)` để giữ kết nối RabbitMQ luôn sống.
- **Tự động chọn bộ tăng tốc phần cứng (`CUDA` → `MPS` → `CPU`).** Hàm `get_device()` tự động ưu tiên NVIDIA CUDA trên Linux/Windows, Apple Silicon MPS trên macOS hoặc lùi về CPU; có thể chỉ định cứng qua biến `DEVICE` trong `.env`.
- **Cache audio theo batch trong `WK-stt`.** Khi nhiều segment cùng trỏ về một file ghi âm gốc, `WK-stt` chỉ tải và cache file đó một lần cho cả batch và tự dọn toàn bộ file `temp_*` trong khối `finally`. Đồng thời tự nhận diện file segment đã cắt sẵn để tránh cắt nhầm timestamp.
- **Truy vết nguồn quyết định trong `WK-llm` v2.** Dữ liệu đầu ra được chuẩn hóa sang `snake_case` và mọi phần tử trong `key_decisions` cũng như `action_items` đều mang theo mảng `transcript_ids` trỏ ngược về đúng UUID câu thoại gốc.
- **Không phụ thuộc đường dẫn máy cục bộ.** `ecosystem.config.js` tự phân giải đường dẫn interpreter động bằng `path.join(__dirname, ...)` (hỗ trợ cả `venv/bin/python` và `venv/Scripts/python.exe`), còn `WK-log-gateway` tự tìm `pm2` global qua `npm root -g`.

## Giấy phép

Bộ AI service nội bộ của **iCAMS**. Sử dụng các mô hình và thư viện mã nguồn mở theo giấy phép tương ứng (`pyannote.audio`, `speechbrain`, `openai-whisper`, `BAAI/bge-m3`, `Ollama`).
