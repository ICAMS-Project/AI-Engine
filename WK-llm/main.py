import os
import json
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, File, HTTPException, Body, Query
from pydantic import BaseModel
from typing import Optional, Any, Dict, List, Union
from dotenv import load_dotenv

from llm_utils import (
    process_meeting_json,
    process_meeting_json_file,
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    LLM_PROVIDER
)
from worker import start_worker_thread

load_dotenv()

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8888))

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("\n" + "="*55)
    print("[*] Đang khởi động LLM Meeting Summarizer Service...")
    print(f"[*] Provider: {LLM_PROVIDER.upper()} | Model: {OLLAMA_MODEL}")
    print(f"[*] Ollama Endpoint: {OLLAMA_BASE_URL}")
    print(f"[*] Server Listening: http://{HOST}:{PORT}")
    print("="*55)
    
    # Khởi động RabbitMQ Worker chạy ngầm song song
    start_worker_thread()
    yield
    print("[*] Đang tắt LLM Service...")

app = FastAPI(
    title="LLM Meeting Minutes & Action Items Extractor",
    description="Service AI tổng hợp biên bản cuộc họp (Meeting Minutes) và trích xuất nhiệm vụ (Action Items) từ file JSON cuộc họp",
    version="1.0.0",
    lifespan=lifespan
)

class SummarizeRequest(BaseModel):
    model_config = {"extra": "allow"}

    audioUploadId: Optional[Union[str, int]] = None
    audio_upload_id: Optional[Union[str, int]] = None
    speakers: Optional[List[Any]] = None
    transcripts: Optional[List[Any]] = None
    segments: Optional[List[Any]] = None
    fullTranscriptText: Optional[str] = None
    sync_to_backend: Optional[bool] = False

@app.get("/")
def root():
    return {
        "service": "LLM Meeting Minutes & Action Items Service",
        "status": "online",
        "provider": LLM_PROVIDER,
        "model": OLLAMA_MODEL,
        "ollama_url": OLLAMA_BASE_URL,
        "rabbitmq_queue": os.getenv("QUEUE_NAME", "processing-transcription")
    }

@app.post("/meeting-minutes/process")
@app.post("/summarize")
async def summarize_meeting(
    payload: Dict[str, Any] = Body(...),
    sync_to_backend: bool = Query(False, description="Tự động đồng bộ kết quả lên Backend NestJS")
):
    """
    API nhận JSON cuộc họp trực tiếp và trích xuất meeting_minutes + key_decisions + action_items:
    - Nhận vào payload chứa audioUploadId, speakers, transcripts/segments (kèm id) hoặc fullTranscriptText
    - Trả về cấu trúc meeting_minutes, key_decisions (mảng object) và action_items (mảng object)
    """
    try:
        # Nếu payload có chỉ định sync_to_backend trong body
        do_sync = payload.get("sync_to_backend", sync_to_backend)
        result = process_meeting_json(payload, sync_to_backend=do_sync)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi phân tích cuộc họp: {str(e)}")

@app.post("/meeting-minutes/upload-json")
async def summarize_from_json_file(
    file: UploadFile = File(...),
    sync_to_backend: bool = Query(False, description="Tự động đồng bộ kết quả lên Backend NestJS")
):
    """
    API tải lên 1 file JSON cuộc họp để tổng hợp nội dung
    """
    try:
        content = await file.read()
        payload = json.loads(content.decode("utf-8"))
        result = process_meeting_json(payload, sync_to_backend=sync_to_backend)
        return result
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="File tải lên không phải định dạng JSON hợp lệ.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi xử lý file JSON: {str(e)}")

@app.get("/meeting-minutes/process-audio/{audio_upload_id}")
async def summarize_by_audio_id(
    audio_upload_id: str,
    sync_to_backend: bool = Query(False, description="Tự động đồng bộ kết quả lên Backend NestJS")
):
    """
    API tự động lấy transcript từ Backend theo audioUploadId và chạy tổng hợp
    """
    try:
        payload = {"audioUploadId": audio_upload_id}
        result = process_meeting_json(payload, sync_to_backend=sync_to_backend)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi xử lý audioUploadId {audio_upload_id}: {str(e)}")

if __name__ == "__main__":
    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)
