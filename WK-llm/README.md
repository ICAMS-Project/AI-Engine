# WK-LLM: Trích Xuất Biên Bản Cuộc Họp & Đầu Việc (Meeting Minutes & Action Items)

Dịch vụ AI sử dụng Mô hình Ngôn ngữ Lớn (LLM) để tiếp nhận dữ liệu transcript cuộc họp (từ file JSON, API REST, hoặc RabbitMQ queue `processing-transcription`), tự động phân tích ngữ cảnh, trích xuất biên bản cuộc họp (`meeting_minutes`) và danh sách nhiệm vụ cần thực hiện (`action_items`) theo đúng cấu trúc cơ sở dữ liệu.

---

## 1. Cấu Trúc Bảng Dữ Liệu Đầu Ra

### Bảng `meeting_minutes`
| Trường | Kiểu dữ liệu | Mô tả |
| :--- | :--- | :--- |
| `id` | UUID | ID biên bản cuộc họp |
| `audio_upload_id` | UUID | Khóa ngoại trỏ đến file ghi âm gốc |
| `generated_at` | Timestamp (ISO) | Thời điểm tạo biên bản |
| `title` | String | Tiêu đề cuộc họp chuyên nghiệp, súc tích |
| `participants` | String | Danh sách người tham gia |
| `summary` | Text | Tóm tắt chi tiết toàn bộ nội dung cuộc họp |
| `conclusions` | Text | Đánh giá và kết luận cuộc họp |
| `status` | String | Trạng thái (`completed`) |

### Bảng `key_decisions`
| Trường | Kiểu dữ liệu | Mô tả |
| :--- | :--- | :--- |
| `id` | UUID | ID quyết định |
| `meeting_minutes_id` | UUID | Khóa ngoại liên kết với `meeting_minutes.id` |
| `description` | Text | Nội dung quyết định chính đã được thống nhất |
| `transcript_ids` | Array<UUID> | Danh sách UUID các transcript liên quan đến quyết định |
| `decided_by` | String | Người hoặc nhóm đưa ra quyết định |
| `status` | String | Trạng thái quyết định (`approved`) |
| `created_at` | Timestamp (ISO) | Thời điểm tạo quyết định |

### Bảng `action_items`
| Trường | Kiểu dữ liệu | Mô tả |
| :--- | :--- | :--- |
| `id` | UUID | ID nhiệm vụ |
| `meeting_minutes_id` | UUID | Khóa ngoại liên kết với `meeting_minutes.id` |
| `description` | Text | Nội dung công việc cụ thể cần làm |
| `transcript_ids` | Array<UUID> | Danh sách UUID các transcript liên quan đến nhiệm vụ |
| `start_time` | Timestamp / String | Thời điểm bắt đầu |
| `deadline` | Timestamp / String | Hạn chót hoàn thành |
| `status` | String | Trạng thái nhiệm vụ (`pending`) |
| `created_at` | Timestamp (ISO) | Thời điểm tạo nhiệm vụ |
| `person_responsible` | String | Người hoặc nhóm chịu trách nhiệm thực hiện |

---

## 2. Cấu Hình `.env`

File `.env` nằm tại thư mục gốc của `WK-llm`:

```env
# Cấu hình mạng & Web API
HOST=0.0.0.0
PORT=8888

# Cấu hình Backend Callback (tùy chọn)
BACKEND_URL=http://<BACKEND_HOST>:8080/meeting-minutes/callback

# Model Configuration (Sử dụng Ollama cục bộ)
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen2.5:3b

# RabbitMQ Configuration
RABBITMQ_HOST=<RABBITMQ_HOST>
RABBITMQ_USER=<RABBITMQ_USER>
RABBITMQ_PASSWORD=<RABBITMQ_PASSWORD>
RABBITMQ_PORT=5672
QUEUE_NAME=processing-transcription
RABBITMQ_QUEUE_LLM_RESULT=processing-transcription-result
```

---

## 3. Cách Chạy & Sử Dụng

### Cách 1: Chạy trực tiếp từ file JSON mẫu (CLI Test)
Chạy script kiểm tra với file JSON cuộc họp:
```bash
./venv/bin/python test_meeting_summary.py sample_meeting.json
```
Kết quả được hiển thị trực tiếp trên terminal và tự động lưu ra file `output_meeting_summary.json`.

---

### Cách 2: Khởi chạy REST API & RabbitMQ Worker
Khởi chạy dịch vụ FastAPI (tự động khởi động worker chạy ngầm):
```bash
./venv/bin/python main.py
```
Hoặc bằng Uvicorn:
```bash
./venv/bin/uvicorn main:app --host 0.0.0.0 --port 8888
```

#### Các API Endpoint có sẵn:
1. **Kiểm tra trạng thái service**:
   ```bash
   curl http://localhost:8888/
   ```

2. **Upload file JSON cuộc họp**:
   ```bash
   curl -X POST "http://localhost:8888/meeting-minutes/upload-json?sync_to_backend=false" \
     -F "file=@sample_meeting.json"
   ```

3. **Gửi JSON trực tiếp qua HTTP Body**:
   ```bash
   curl -X POST "http://localhost:8888/meeting-minutes/process" \
     -H "Content-Type: application/json" \
     -d @sample_meeting.json
   ```

4. **Tự động lấy dữ liệu từ Backend theo audioUploadId**:
   ```bash
   curl "http://localhost:8888/meeting-minutes/process-audio/7"
   ```

---

### Cách 3: Gửi Task qua RabbitMQ Queue
Gửi một task cuộc họp vào queue `processing-transcription`:
```bash
./venv/bin/python test_rabbitmq_llm.py
```
Worker chạy ngầm sẽ tự động nhận diện, phân tích bằng LLM, đồng bộ về backend và gửi ACK hoàn tất.

---

### Cách 4: Quản lý dịch vụ qua PM2
```bash
pm2 start ecosystem.config.js
pm2 logs wk-llm
pm2 restart wk-llm
```
