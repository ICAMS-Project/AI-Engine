# WK-tran-embedding: Transcript Text Embedding Service & Worker

Worker dịch vụ chuyên sinh **Vector Embedding** từ văn bản phiên âm (**Transcript**) của các cuộc họp và phân đoạn âm thanh (Segments), giao tiếp qua **RabbitMQ** và cung cấp **REST API (FastAPI)**.

---

## 1. Cấu hình RabbitMQ Queues

| Biến môi trường | Tên Queue mặc định | Hướng dữ liệu | Mô tả |
| :--- | :--- | :---: | :--- |
| `RABBITMQ_QUEUE_TRA` | `embedding-audio-tran` | **Input** $\rightarrow$ | Nhận yêu cầu tạo embedding cho transcript / segment text |
| `RABBITMQ_QUEUE_VOICE_RESULT` | `embedding-audio-tran-result` | $\leftarrow$ **Output** | Trả kết quả embedding (vector kèm metadata) về cho Backend / downstream |

---

## 2. Định dạng Dữ liệu (Message Schemas)

### A. Chế độ 1: Batch Segments (Nhiều phân đoạn của cuộc họp)
Được sử dụng khi sau khi STT xong toàn bộ cuộc họp, muốn nhúng vector cho từng câu:

**Input gửi vào `embedding-audio-tran`:**
```json
{
  "taskId": "task-uuid-1234",
  "correlationId": "corr-uuid-5678",
  "audioUploadId": 12,
  "meetingId": 5,
  "segments": [
    {
      "id": "seg_01",
      "audioSegmentId": 101,
      "text": "Chào cả lớp, hôm nay chúng ta bắt đầu học bài mô hình ngôn ngữ lớn.",
      "speaker": "SPEAKER_00",
      "startTime": 0.0,
      "endTime": 3.5
    },
    {
      "id": "seg_02",
      "audioSegmentId": 102,
      "text": "Thưa thầy, chúng em sẽ thực hành trên thư viện Sentence-Transformers đúng không ạ?",
      "speaker": "SPEAKER_01",
      "startTime": 4.0,
      "endTime": 8.2
    }
  ],
  "fullTranscriptText": "Chào cả lớp, hôm nay chúng ta bắt đầu học bài mô hình ngôn ngữ lớn. Thưa thầy, chúng em sẽ thực hành trên thư viện Sentence-Transformers đúng không ạ?"
}
```

**Output trả về từ `embedding-audio-tran-result`:**
```json
{
  "status": "success",
  "success": true,
  "audioUploadId": 12,
  "meetingId": 5,
  "taskId": "task-uuid-1234",
  "correlationId": "corr-uuid-5678",
  "model": "BAAI/bge-m3",
  "dimension": 1024,
  "normalized": true,
  "totalSegments": 2,
  "segments": [
    {
      "id": "seg_01",
      "audioSegmentId": 101,
      "text": "Chào cả lớp, hôm nay chúng ta bắt đầu học bài mô hình ngôn ngữ lớn.",
      "speaker": "SPEAKER_00",
      "startTime": 0.0,
      "endTime": 3.5,
      "embedding": [0.0124, -0.0345, 0.0812, ...],
      "dimension": 1024
    },
    {
      "id": "seg_02",
      "audioSegmentId": 102,
      "text": "Thưa thầy, chúng em sẽ thực hành trên thư viện Sentence-Transformers đúng không ạ?",
      "speaker": "SPEAKER_01",
      "startTime": 4.0,
      "endTime": 8.2,
      "embedding": [0.0051, 0.0412, -0.0198, ...],
      "dimension": 1024
    }
  ],
  "fullTranscriptText": "Chào cả lớp, ...",
  "fullEmbedding": [0.0211, -0.0104, ...],
  "completedAt": "2026-11-03T15:30:00Z"
}
```

---

### B. Chế độ 2: Single Segment / Single Text
Dành cho trường hợp gửi lẻ từng câu hoặc văn bản đơn:

**Input:**
```json
{
  "audioSegmentId": 101,
  "audioUploadId": 12,
  "text": "Hôm nay thời tiết rất đẹp."
}
```

**Output:**
```json
{
  "status": "success",
  "success": true,
  "audioSegmentId": 101,
  "audioUploadId": 12,
  "text": "Hôm nay thời tiết rất đẹp.",
  "embedding": [0.0124, -0.0345, ...],
  "dimension": 1024,
  "model": "BAAI/bge-m3",
  "completedAt": "2026-11-03T15:30:00Z"
}
```

---

## 3. Cài đặt Môi trường (Setup)

### Bước 1: Tạo môi trường ảo Python
```bash
cd WK-tran-embedding
python3 -m venv venv
source venv/bin/activate
```

### Bước 2: Cài đặt thư viện
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

> **Lưu ý**: Nếu bạn muốn dùng mô hình nhẹ hơn hoặc chuyên biệt:
> - `BAAI/bge-m3`: Chất lượng cao nhất cho tiếng Việt, đa ngôn ngữ, độ dài 8192 tokens (dim 1024).
> - `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`: Rất nhẹ, chạy cực nhanh trên CPU (dim 384).
> Bạn chỉ cần sửa biến `EMBEDDING_MODEL` trong `.env`.

---

## 4. Cách chạy Worker

### Chạy trực tiếp (Dev mode):
```bash
# Khởi động FastAPI server kèm RabbitMQ Worker ngầm
python main.py

# Hoặc chỉ chạy riêng RabbitMQ Worker:
python worker.py
```

### Chạy bằng PM2:
```bash
pm2 start ecosystem.config.js
# hoặc khởi động từ file root chung:
pm2 start ../ecosystem.config.js --only wk-tran-embedding
```

---

## 5. Kiểm thử (Testing)

Chạy file kiểm thử tích hợp gửi nhận message mẫu qua RabbitMQ:
```bash
python test_rabbitmq_tran_embedding.py
```

### REST API Docs:
Khi chạy service, bạn có thể truy cập Swagger UI trực quan tại:
`http://localhost:7895/docs`
* `GET /health` : Kiểm tra trạng thái service và thông tin model.
* `POST /embed` : Nhúng vector cho một đoạn text đơn.
* `POST /embed-batch` : Nhúng vector cho danh sách nhiều câu.
* `POST /process` : API HTTP nhận payload JSON y hệt như message RabbitMQ.
