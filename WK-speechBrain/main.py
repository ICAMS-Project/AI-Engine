import os
import uuid
import shutil
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, File, HTTPException
from dotenv import load_dotenv
from speech_utils import (
    get_embedding,
    download_audio_from_url,
    identify_speaker_from_embedding,
    send_identification_result_to_backend
)
from pydantic import BaseModel
from typing import Optional, Union, Any, Dict, List
from worker import start_worker_thread

load_dotenv()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Khởi động RabbitMQ Worker chạy ngầm song song với FastAPI
    print("[*] Đang khởi động RabbitMQ Worker chạy song song cùng Web API...")
    start_worker_thread()
    yield
    print("[*] Đang tắt service...")

app = FastAPI(title="SpeechBrain Embedding & Speaker Identification Service", lifespan=lifespan)

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8000))

class IdentifySpeakerPayload(BaseModel):
    class Config:
        extra = "allow"

    id: Optional[Union[int, str]] = None
    segment_id: Optional[Union[int, str]] = None
    audio_segment_id: Optional[Union[int, str]] = None
    audioSegmentId: Optional[Union[int, str]] = None
    audioSegment: Optional[Dict[str, Any]] = None
    audioUploadId: Optional[Union[int, str]] = None
    speakersCount: Optional[int] = None
    audio_url: Optional[str] = None
    file_url: Optional[str] = None
    url: Optional[str] = None
    speakers: Optional[Any] = None
    speaker_vectors: Optional[Any] = None
    threshold: Optional[float] = 0.25
    notify_backend: Optional[bool] = True

@app.post("/extract-embedding")
async def extract_embedding(file: UploadFile = File(...)):
    # BẢO VỆ: Dùng UUID để tránh race condition khi nhiều người upload cùng lúc
    file_ext = os.path.splitext(file.filename)[1] or ".bin"
    temp_path = f"temp_{uuid.uuid4().hex}{file_ext}"

    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        
        # Kiểm tra file rỗng
        if os.path.getsize(temp_path) == 0:
            raise HTTPException(status_code=400, detail="File tải lên bị rỗng.")

        embedding = get_embedding(temp_path)
        return {"status": "success", "embedding": embedding}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi trích xuất vector: {str(e)}")
    finally:
        # Luôn luôn dọn dẹp file tạm
        if os.path.exists(temp_path):
            os.remove(temp_path)

@app.post("/audio-segments/identify")
async def identify_speaker(payload: IdentifySpeakerPayload):
    """
    API Nhận diện người nói cho đoạn âm thanh từ RustFS:
    - Hỗ trợ trực tiếp JSON format từ Backend NestJS:
      + audioSegmentId hoặc audioSegment.id
      + audioSegment.url (Link tải RustFS/S3)
      + speakers[].speaker.voiceSamples[].embedding
    - Trích xuất vector đoạn audio bằng SpeechBrain ECAPA-TDNN
    - So khớp Cosine Similarity và gửi kết quả về BACKEND_URL_Identification
    """
    # 1. Trích xuất segment_id linh hoạt (hỗ trợ cả audio-segment-id, audio_segment_id, audioSegmentId, ...)
    extra = getattr(payload, "model_extra", None) or getattr(payload, "__extra__", None) or {}
    segment_id = (
        extra.get("audio-segment-id") or
        payload.audioSegmentId or
        payload.audio_segment_id or
        (payload.audioSegment.get("id") if isinstance(payload.audioSegment, dict) else None) or
        (payload.audioSegment.get("audioSegmentId") if isinstance(payload.audioSegment, dict) else None) or
        payload.id or
        payload.segment_id
    )
    if segment_id is None:
        raise HTTPException(status_code=400, detail="Thiếu 'audioSegmentId' hoặc 'id' của đoạn âm thanh.")

    # 2. Trích xuất link audio từ audioSegment.url hoặc audio_url
    audio_url = (
        (payload.audioSegment.get("url") if isinstance(payload.audioSegment, dict) else None) or
        payload.audio_url or
        payload.file_url or
        payload.url
    )
    if not audio_url:
        raise HTTPException(status_code=400, detail="Thiếu link tải âm thanh 'url' trong audioSegment hoặc 'audio_url'.")

    # 3. Trích xuất danh sách speakers & embeddings từ NestJS Backend
    raw_speakers = payload.speakers or payload.speaker_vectors
    if not raw_speakers:
        raise HTTPException(status_code=400, detail="Thiếu danh sách vector của các speaker ('speakers').")

    candidates = []
    if isinstance(raw_speakers, list):
        for item in raw_speakers:
            if not isinstance(item, dict):
                continue

            spk_info = item.get("speaker") if isinstance(item.get("speaker"), dict) else {}
            spk_id = item.get("speakerId") or spk_info.get("id") or item.get("id")
            spk_name = spk_info.get("fullName") or item.get("fullName") or item.get("name") or f"Speaker_{spk_id}"

            vectors = []

            # Cấu trúc thực tế từ NestJS: speaker.voiceSamples[].embedding
            voice_samples = spk_info.get("voiceSamples") or item.get("voiceSamples")
            if isinstance(voice_samples, list):
                for vs in voice_samples:
                    if isinstance(vs, dict) and vs.get("embedding"):
                        emb = vs.get("embedding")
                        if isinstance(emb, list) and len(emb) > 0:
                            vectors.append(emb)

            # Dự phòng dạng trực tiếp: item['embedding'] hoặc item['vector']
            if not vectors:
                direct_emb = item.get("embedding") or item.get("vector") or item.get("embeddings")
                if direct_emb and isinstance(direct_emb, list):
                    if len(direct_emb) > 0 and isinstance(direct_emb[0], list):
                        vectors.extend(direct_emb)
                    else:
                        vectors.append(direct_emb)

            if spk_id is not None and vectors:
                candidates.append({
                    "speaker_id": spk_id,
                    "speaker_name": spk_name,
                    "vectors": vectors
                })

    elif isinstance(raw_speakers, dict):
        for spk_id, emb in raw_speakers.items():
            if isinstance(emb, list) and len(emb) > 0:
                vectors = emb if isinstance(emb[0], list) else [emb]
                candidates.append({
                    "speaker_id": spk_id,
                    "speaker_name": f"Speaker_{spk_id}",
                    "vectors": vectors
                })

    if not candidates:
        raise HTTPException(status_code=400, detail="Không tìm thấy dữ liệu vector speaker hợp lệ nào trong request.")

    file_ext = os.path.splitext(audio_url.split("?")[0])[1] or ".wav"
    temp_path = f"temp_identify_{uuid.uuid4().hex}{file_ext}"

    try:
        # Bước 1: Tải audio từ RustFS
        download_audio_from_url(audio_url, temp_path)

        # Bước 2: Trích xuất vector đặc trưng bằng SpeechBrain
        segment_embedding = get_embedding(temp_path)

        # Bước 3: So sánh Cosine Similarity tìm speaker khớp nhất
        match_result = identify_speaker_from_embedding(
            segment_embedding=segment_embedding,
            speaker_candidates=candidates,
            threshold=payload.threshold
        )

        best_speaker_id = match_result["best_speaker_id"]
        best_speaker_name = match_result["best_speaker_name"]
        confidence_score = match_result["best_score"]
        is_matched = match_result["is_matched"]

        # Bước 4: Gửi kết quả về Backend NestJS
        backend_response = None
        if payload.notify_backend:
            backend_response = send_identification_result_to_backend(
                segment_id=segment_id,
                speaker_id=best_speaker_id,
                confidence_score=confidence_score,
                is_matched=is_matched,
                full_name=best_speaker_name
            )

        return {
            "status": "success",
            "segment_id": segment_id,
            "speaker_id": best_speaker_id if is_matched else None,
            "fullName": best_speaker_name if is_matched else None,
            "speaker_name": best_speaker_name if is_matched else None,
            "closest_speaker_id": best_speaker_id,
            "closest_fullName": best_speaker_name,
            "closest_speaker_name": best_speaker_name,
            "confidence_score": confidence_score,
            "is_matched": is_matched,
            "threshold": payload.threshold,
            "ranking": match_result["ranking"],
            "backend_notification": backend_response
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi nhận diện speaker: {str(e)}")
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

if __name__ == "__main__":
    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)