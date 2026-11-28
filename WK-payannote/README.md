# WK-payannote: Dịch vụ AI Tách Câu Theo Người Nói Từ Video

Dịch vụ Microservice AI chuyên trách:
1. Tiếp nhận file Video/Audio qua RabbitMQ Queue (`diarization-audio`) hoặc REST API.
2. Tự động trích xuất và chuẩn hóa âm thanh sang định dạng **WAV 16kHz Mono** bằng `ffmpeg`.
3. Ứng dụng **PyAnnote.audio** (`segmentation-3.0` / `speaker-diarization-3.1`) để nhận diện và tách các câu theo từng người nói (`SPEAKER_00`, `SPEAKER_01`...).
4. **Trả kết quả 2 chiều qua Message Queue** (`diarization-audio-result`), loại bỏ hoàn toàn phụ thuộc vào HTTP Callback và JWT authentication.

---

## 🚀 Kiến trúc Message Queue 2 chiều (Event-Driven)

```
[Backend NestJS]
       │
       │ 1. Đẩy task (video/audio URL + audioUploadId)
       ▼
 [Queue: diarization-audio]
       │
       │ 2. Tải file, convert WAV 16kHz & chạy PyAnnote Diarization
       ▼
 [WK-payannote] ─── Tách câu theo Speaker & Cắt từng đoạn WAV
       │
       │ 3. Gọi BACKEND_URL (POST /audio-segments/upload-audio)
       ▼
 [Backend DB & Storage] ─── Lưu vào bảng storage_objects & audio_segments
       │
       │ 4. Bắn kết quả task hoàn thành (kèm danh sách DB segment ID)
       ▼
 [Queue: diarization-audio-result]
       │
       │ 5. Backend nhận kết quả hoàn tất -> Kích hoạt tiếp quy trình
       ▼
[Backend NestJS]
```

---

## 1. Luồng đi: Task Input (`diarization-audio`)

Backend publish message vào queue `diarization-audio`:

```json
{
  "audioUploadId": 6,
  "file_url": "http://<S3_ENDPOINT>:7001/meeting-pipeline/meeting_01.mp4"
}
```

*Hỗ trợ linh hoạt các trường: `audioUploadId`, `audio_upload_id`, `id` và `file_url`, `video_url`, `url`, `fileUrl`.*

---

## 2. Luồng về: Result Output (`diarization-audio-result`)

Sau khi xử lý xong, AI Worker đẩy kết quả vào queue `diarization-audio-result`:

### Khi thành công (`status: "success"`):
```json
{
  "status": "success",
  "audioUploadId": 6,
  "audio_upload_id": 6,
  "id": 6,
  "task_id": "6",
  "file_url": "http://<S3_ENDPOINT>:7001/meeting-pipeline/meeting_01.mp4",
  "total_speakers": 2,
  "speakers_list": ["SPEAKER_00", "SPEAKER_01"],
  "total_sentences": 5,
  "total_audio_duration_seconds": 24.5,
  "segments": [
    {
      "audioUploadId": 6,
      "sentence_index": 1,
      "start": 0.52,
      "end": 4.10,
      "duration": 3.58,
      "speaker": "SPEAKER_00",
      "objectKey": "1792006820407-temp_seg_6_1.wav",
      "bucketName": "meeting-diarize",
      "fileSize": 102798,
      "url": "http://<S3_ENDPOINT>:7001/meeting-diarize/1792006820407-temp_seg_6_1.wav?X-Amz-...",
      "direct_url": "http://<S3_ENDPOINT>:7001/meeting-diarize/1792006820407-temp_seg_6_1.wav",
      "confidenceScore": 0.95
    }
  ],
  "data": { ... },
  "completedAt": "2026-10-14T19:15:00Z"
}
```

### Khi thất bại (`status: "failed"`):
```json
{
  "status": "failed",
  "audioUploadId": 6,
  "audio_upload_id": 6,
  "id": 6,
  "task_id": "6",
  "error": "Chi tiết lỗi...",
  "failedAt": "2026-10-14T19:15:00Z"
}
```

---

## 3. Cấu hình biến môi trường (`.env`)

```ini
# Cấu hình mạng
HOST=0.0.0.0
PORT=8008

# Cấu hình S3 / RustFS
S3_ENDPOINT=<S3_ENDPOINT>
S3_PORT=7001
S3_ACCESS_KEY=<S3_ACCESS_KEY>
S3_SECRET_KEY=<S3_SECRET_KEY>
S3_BUCKET_DIARIZE=meeting-diarize

# Model Configuration
HF_TOKEN=<YOUR_HF_TOKEN>
PYANNOTE_MODEL=pyannote/segmentation-3.0
MIN_SEGMENT_DURATION=1.0

# RabbitMQ Configuration
RABBITMQ_HOST=<RABBITMQ_HOST>
RABBITMQ_USER=<RABBITMQ_USER>
RABBITMQ_PASSWORD=<RABBITMQ_PASSWORD>
RABBITMQ_PORT=5672

# Hàng đợi (Queue)
QUEUE_NAME=diarization-audio
RESULT_QUEUE_NAME=diarization-audio-result
```

---

## 4. Kiểm thử luồng 2 chiều (End-to-End)

Chạy script test để bắn task, kiểm tra cắt segment lưu về DB qua BACKEND_URL và hứng kết quả từ RabbitMQ:

```bash
./venv/bin/python test_rabbitmq.py
```
