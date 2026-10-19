# WK-speechBrain (Voice Embedding & Speaker Identification)

Worker chuyên trách trích xuất đặc trưng giọng nói (Voice Embedding 192 chiều) sử dụng mô hình **SpeechBrain ECAPA-TDNN** (`spkrec-ecapa-voxceleb`).

---

## 🚀 Kiến trúc Message Queue 2 chiều (Event-Driven)

Hệ thống hoạt động theo mô hình Producer-Consumer 2 chiều qua RabbitMQ. Backend và AI không cần biết địa chỉ IP của nhau và **không lo về xác thực HTTP hay JWT token**.

```
[Backend NestJS]
       │
       │ 1. Đẩy task (audio URL + profileId)
       ▼
 [Queue: embedding-audio]
       │
       │ 2. Nhận task & tải audio từ MinIO/RustFS
       ▼
 [WK-speechBrain] ─── Trích xuất 192-dim vector bằng ECAPA-TDNN
       │
       │ 3. Đẩy kết quả (status, embedding, profileId,...)
       ▼
 [Queue: embedding-audio-result]
       │
       │ 4. Lắng nghe kết quả & cập nhật DB
       ▼
[Backend NestJS]
```

---

## 1. Luồng đi: Task Input (`embedding-audio`)

Backend publish message vào queue `embedding-audio`:

```json
{
  "profileId": "1dc69fe4-91e4-4a69-b461-82af7497afa4",
  "userId": "b816bfe7-5703-414f-a93c-da7b9fe5990f",
  "storageObjectId": "fcbaa05e-615c-468b-ba64-05bc30f2a78e",
  "durationSeconds": 104,
  "file_url": "http://192.168.20.251:7001/voice-samples/audio.wav"
}
```

*Lưu ý: Hỗ trợ linh hoạt cả `profileId`, `profile_id`, `id`, `sample_id` và `file_url`, `url`, `audio_url`.*

---

## 2. Luồng về: Result Output (`embedding-audio-result`)

Sau khi xử lý xong, AI Worker đẩy kết quả vào queue `embedding-audio-result`:

### Khi thành công (`status: "success"`):
```json
{
  "status": "success",
  "profileId": "1dc69fe4-91e4-4a69-b461-82af7497afa4",
  "profile_id": "1dc69fe4-91e4-4a69-b461-82af7497afa4",
  "sample_id": "1dc69fe4-91e4-4a69-b461-82af7497afa4",
  "id": "1dc69fe4-91e4-4a69-b461-82af7497afa4",
  "userId": "b816bfe7-5703-414f-a93c-da7b9fe5990f",
  "user_id": "b816bfe7-5703-414f-a93c-da7b9fe5990f",
  "storageObjectId": "fcbaa05e-615c-468b-ba64-05bc30f2a78e",
  "storage_object_id": "fcbaa05e-615c-468b-ba64-05bc30f2a78e",
  "durationSeconds": 104,
  "duration_seconds": 104,
  "embedding": [
    -21.422033309936523,
    -7.943455219268799,
    ...
  ],
  "sampleStatus": "completed",
  "completedAt": "2026-10-12T17:20:22Z"
}
```

### Khi thất bại (`status: "failed"`):
```json
{
  "status": "failed",
  "profileId": "1dc69fe4-91e4-4a69-b461-82af7497afa4",
  "error": "Lỗi chi tiết...",
  "sampleStatus": "failed",
  "failedAt": "2026-10-12T17:20:22Z"
}
```

---

## 3. Cấu hình môi trường (`.env`)

```ini
# Cấu hình mạng FastAPI nội bộ
HOST=0.0.0.0
PORT=8000
WK_VOICE_URL=http://127.0.0.1:8000

# RabbitMQ
RABBITMQ_HOST=100.103.219.4
RABBITMQ_USER=admin
RABBITMQ_PASSWORD=...
RABBITMQ_PORT=5672

# Hàng đợi Task 1: Voice Sample Embedding Profile
QUEUE_NAME=embedding-audio
RESULT_QUEUE_NAME=embedding-audio-result

# Hàng đợi Task 2: Speaker Identification cho từng Segment
QUEUE_NAME_IDENTIFICATION=Identification
RESULT_QUEUE_NAME_Identification=Identification-result
```

---

## 4. Kiểm thử luồng 2 chiều (End-to-End)

1. Kiểm thử trích xuất vector mẫu giọng nói:
```bash
./venv/bin/python test_rabbitmq.py
```

2. Kiểm thử nhận diện người nói (Speaker Identification):
```bash
./venv/bin/python test_rabbitmq_identification.py
```
