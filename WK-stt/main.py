import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
import uuid
import shutil
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, File, HTTPException, Form
from pydantic import BaseModel
from typing import Optional, Union, Any, Dict
from dotenv import load_dotenv
from stt_utils import (
    load_whisper_model,
    transcribe_audio,
    download_audio_from_url,
    send_transcript_to_backend
)
from worker import start_worker_thread

load_dotenv()

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[*] Đang khởi động Speech-To-Text RabbitMQ Worker chạy ngầm song song...")
    # Preload model Whisper khi service bật lên
    try:
        load_whisper_model()
    except Exception as e:
        print(f"[!] Cảnh báo nạp model Whisper: {e}")

    start_worker_thread()
    yield
    print("[*] Đang tắt STT service...")

app = FastAPI(title="Speech-To-Text (STT) Service - Whisper", lifespan=lifespan)

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8088))

class TranscribeRequest(BaseModel):
    model_config = {"extra": "allow"}

    id: Optional[Union[int, str]] = None
    segment_id: Optional[Union[int, str]] = None
    audio_segment_id: Optional[Union[int, str]] = None
    audioSegmentId: Optional[Union[int, str]] = None
    audioSegment: Optional[Dict[str, Any]] = None
    audio_url: Optional[str] = None
    file_url: Optional[str] = None
    url: Optional[str] = None
    language: Optional[str] = "vi"
    notify_backend: Optional[bool] = True

@app.get("/")
def root():
    return {
        "service": "Speech-To-Text (Whisper)",
        "status": "online",
        "device": os.getenv("DEVICE", "auto"),
        "model": os.getenv("WHISPER_MODEL", "small")
    }

@app.post("/audio-segments/transcribe")
@app.post("/transcribe")
async def transcribe_from_url(payload: TranscribeRequest):
    """
    API Phiên âm audio từ link RustFS/S3/URL:
    - Nhận URL âm thanh và ID đoạn segment
    - Dùng OpenAI Whisper trích xuất văn bản tiếng Việt
    - Tự động gọi PATCH về Backend NestJS:
      PATCH http://100.93.89.16:8080/audio-segments/{id}
    """
    # 1. Trích xuất segment_id (hỗ trợ cả audio-segment-id, audio_segment_id, audioSegmentId, ...)
    extra = payload.model_extra or {}
    segment_id = (
        extra.get("audio-segment-id") or
        payload.audio_segment_id or
        payload.audioSegmentId or
        (payload.audioSegment.get("id") if isinstance(payload.audioSegment, dict) else None) or
        (payload.audioSegment.get("audioSegmentId") if isinstance(payload.audioSegment, dict) else None) or
        payload.id or
        payload.segment_id
    )

    # 2. Trích xuất audio url
    audio_url = (
        (payload.audioSegment.get("url") if isinstance(payload.audioSegment, dict) else None) or
        extra.get("audio-url") or
        extra.get("file-url") or
        payload.audio_url or
        payload.file_url or
        payload.url
    )

    if not audio_url:
        raise HTTPException(status_code=400, detail="Thiếu link âm thanh 'url' hoặc 'audio_url'.")

    file_ext = os.path.splitext(audio_url.split("?")[0])[1] or ".wav"
    temp_path = f"temp_api_stt_{uuid.uuid4().hex}{file_ext}"

    try:
        # Bước 1: Tải audio từ RustFS
        download_audio_from_url(audio_url, temp_path)

        # Bước 2: Phiên âm sang văn bản
        stt_result = transcribe_audio(temp_path, language=payload.language)
        text = stt_result.get("text", "").strip()

        # Bước 3: Gửi kết quả về Backend nếu có segment_id và được yêu cầu
        backend_response = None
        if segment_id and payload.notify_backend:
            backend_response = send_transcript_to_backend(segment_id=segment_id, text=text)

        return {
            "status": "success",
            "audio-segment-id": segment_id,
            "audio_segment_id": segment_id,
            "audioSegmentId": segment_id,
            "segment_id": segment_id,
            "transcript-text": text,
            "transcript_text": text,
            "transcriptText": text,
            "text": text,
            "language": stt_result.get("language"),
            "segments": stt_result.get("segments", []),
            "backend_notification": backend_response
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi phiên âm Speech-To-Text: {str(e)}")
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

@app.post("/transcribe-file")
async def transcribe_from_file(
    file: UploadFile = File(...),
    language: str = Form("vi")
):
    """
    API Phiên âm trực tiếp từ file upload lên
    """
    file_ext = os.path.splitext(file.filename)[1] or ".wav"
    temp_path = f"temp_upload_stt_{uuid.uuid4().hex}{file_ext}"

    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        if os.path.getsize(temp_path) == 0:
            raise HTTPException(status_code=400, detail="File tải lên bị rỗng.")

        stt_result = transcribe_audio(temp_path, language=language)
        return {
            "status": "success",
            "text": stt_result.get("text", "").strip(),
            "language": stt_result.get("language"),
            "segments": stt_result.get("segments", [])
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi phiên âm file: {str(e)}")
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

if __name__ == "__main__":
    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)
