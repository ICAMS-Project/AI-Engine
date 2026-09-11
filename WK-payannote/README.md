# WK-payannote: Dịch vụ AI Tách Câu Theo Người Nói Từ Video

Dịch vụ Microservice AI chuyên trách:
1. Tiếp nhận file Video (MP4, MKV, MOV, AVI...) qua REST API.
2. Tự động trích xuất và chuẩn hóa âm thanh sang định dạng **WAV 16kHz Mono** bằng `ffmpeg`.
3. Ứng dụng **PyAnnote.audio** để nhận diện và tách các câu theo từng người nói (`SPEAKER_00`, `SPEAKER_01`...).
4. **Liên tục báo cáo trạng thái và tiến độ (%)** về Backend NestJS trong suốt quá trình xử lý.

---

## 1. Cấu hình biến môi trường (`.env`)

Tạo file `.env` từ `.env.example`:
```env
HOST=0.0.0.0
PORT=8001

# Địa chỉ Backend NestJS
BACKEND_URL=http://192.168.1.17:8080
# Endpoint nhận tiến độ ({task_id} sẽ tự thay bằng ID tương ứng)
PROGRESS_ENDPOINT=/video-tasks/{task_id}/progress
PROGRESS_HTTP_METHOD=PATCH

# Token Hugging Face
HF_TOKEN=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
PYANNOTE_MODEL=pyannote/speaker-diarization-3.1
```

> **Lưu ý quan trọng về `HF_TOKEN`:**
> Tài khoản Hugging Face của bạn cần bấm **"Accept conditions"** trên 2 trang sau để được cấp quyền tải model:
> 1. [pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
> 2. [pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0)

---

## 2. Các API Endpoints

### 1. `POST /diarize/process` (Bất đồng bộ - Khuyên dùng)
- **Mục đích**: Người dùng upload video, hệ thống trả về ngay `202 Accepted` kèm `task_id`. Quá trình convert và AI tách câu chạy ngầm và **liên tục bắn webhook về Backend**.
- **Body (`form-data`)**:
  - `file`: File video (bắt buộc)
  - `task_id`: Mã định danh task từ Backend (tùy chọn, nếu bỏ trống hệ thống tự sinh UUID).
- **Response trả về ngay**:
  ```json
  {
    "status": "ACCEPTED",
    "task_id": "task_abc12345",
    "filename": "meeting.mp4",
    "message": "Video đã được tiếp nhận thành công. Hệ thống đang xử lý và sẽ liên tục cập nhật tiến độ về Backend."
  }
  ```

### 2. `POST /diarize/sync` (Đồng bộ - Dùng để test nhanh)
- **Mục đích**: Giữ kết nối HTTP cho đến khi AI xử lý xong và trả về kết quả JSON trực tiếp.

### 3. `GET /health`
- Kiểm tra trạng thái service và phần cứng (CUDA GPU, Apple MPS, hoặc CPU).

---

## 3. Định dạng dữ liệu gửi về Backend (`PATCH /video-tasks/{task_id}/progress`)

Trong suốt quá trình xử lý, worker sẽ liên tục gửi payload có dạng:

```json
{
  "task_id": "task_abc12345",
  "status": "PROCESSING",
  "progress": 65,
  "stage": "DIARIZING",
  "message": "Đang phân tích AI bước: segmentation (15/20)",
  "data": null,
  "updated_at": 1726075600
}
```

### Khi hoàn tất thành công (`100%`):
```json
{
  "task_id": "task_abc12345",
  "status": "COMPLETED",
  "progress": 100,
  "stage": "DONE",
  "message": "Hoàn thành xuất sắc! Đã phát hiện 2 người nói và tách thành 5 câu.",
  "data": {
    "total_speakers": 2,
    "speakers_list": ["SPEAKER_00", "SPEAKER_01"],
    "total_sentences": 5,
    "total_audio_duration_seconds": 24.5,
    "segments": [
      {
        "sentence_index": 1,
        "start": 0.52,
        "end": 4.10,
        "duration": 3.58,
        "speaker": "SPEAKER_00"
      },
      {
        "sentence_index": 2,
        "start": 4.60,
        "end": 8.35,
        "duration": 3.75,
        "speaker": "SPEAKER_01"
      }
    ]
  },
  "updated_at": 1726075650
}
```

---

## 4. Hướng dẫn chạy

### Cách 1: Chạy trực tiếp trên máy Mac (Dev)
Yêu cầu đã cài đặt `ffmpeg` (`brew install ffmpeg`):

```bash
cd /Users/tanhuynh/Documents/ai-woker/WK-payannote
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Khởi động server
python main.py
```

### Cách 2: Chạy bằng Docker
```bash
# Build image
docker build -t wk-payannote:v1 .

# Chạy container
docker run -d \
  --name wk-payannote \
  --env-file .env \
  -p 8001:8001 \
  --restart unless-stopped \
  wk-payannote:v1

# Xem log
docker logs -f wk-payannote
```

---

## 5. Lệnh Test nhanh qua cURL

```bash
curl -X POST "http://localhost:8001/diarize/process" \
  -F "file=@/duong_dan/toi/video.mp4" \
  -F "task_id=task_demo_001"
```
