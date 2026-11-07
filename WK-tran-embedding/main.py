import os
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Body
from pydantic import BaseModel
from typing import Optional, List, Dict, Any, Union
from dotenv import load_dotenv

from embedding_utils import (
    load_embedding_model,
    get_text_embedding,
    get_batch_embeddings,
    process_transcript_payload,
    EMBEDDING_MODEL_NAME,
    get_device
)
from worker import start_worker_thread, QUEUE_INPUT, QUEUE_OUTPUT

load_dotenv()

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 7895))


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("\n" + "="*60)
    print("[*] Đang khởi động Transcript Text Embedding Service...")
    print(f"[*] Embedding Model: {EMBEDDING_MODEL_NAME}")
    print(f"[*] Device: {get_device().upper()}")
    print(f"[*] RabbitMQ Input Queue:  {QUEUE_INPUT}")
    print(f"[*] RabbitMQ Output Queue: {QUEUE_OUTPUT}")
    print(f"[*] HTTP Server Listening: http://{HOST}:{PORT}")
    print("="*60)

    # 1. Nạp trước model
    try:
        load_embedding_model()
    except Exception as e:
        print(f"[!] Cảnh báo nạp trước model embedding: {e}")

    # 2. Khởi động RabbitMQ Worker ngầm
    start_worker_thread()
    yield
    print("[*] Đang tắt Transcript Text Embedding Service...")


app = FastAPI(
    title="Transcript Text Embedding Service",
    description="Service tạo vector embedding từ transcript text, hỗ trợ RabbitMQ và REST API",
    version="1.0.0",
    lifespan=lifespan
)


class EmbedSingleRequest(BaseModel):
    model_config = {"extra": "allow"}

    text: Optional[str] = None
    transcript: Optional[str] = None
    transcriptText: Optional[str] = None
    audioSegmentId: Optional[Union[int, str]] = None
    audioUploadId: Optional[Union[int, str]] = None


class EmbedBatchRequest(BaseModel):
    texts: List[str]


@app.get("/")
@app.get("/health")
def root():
    model = load_embedding_model()
    return {
        "service": "Transcript Text Embedding Service",
        "status": "online",
        "model": EMBEDDING_MODEL_NAME,
        "dimension": (model.get_embedding_dimension() if hasattr(model, "get_embedding_dimension") else model.get_sentence_embedding_dimension()) if model else None,
        "device": get_device(),
        "rabbitmq": {
            "input_queue (RABBITMQ_QUEUE_TRA)": QUEUE_INPUT,
            "output_queue (RABBITMQ_QUEUE_VOICE_RESULT)": QUEUE_OUTPUT
        }
    }


@app.post("/embed")
async def embed_single(payload: EmbedSingleRequest):
    """
    API tạo embedding cho 1 câu văn bản hoặc 1 segment.
    """
    try:
        data = payload.model_dump()
        result = process_transcript_payload(data)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi tạo embedding: {str(e)}")


@app.post("/embed-batch")
async def embed_batch(payload: EmbedBatchRequest):
    """
    API tạo embedding hàng loạt cho danh sách chuỗi văn bản.
    """
    try:
        embeddings = get_batch_embeddings(payload.texts)
        model = load_embedding_model()
        return {
            "status": "success",
            "model": EMBEDDING_MODEL_NAME,
            "dimension": model.get_sentence_embedding_dimension(),
            "count": len(embeddings),
            "embeddings": embeddings
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi batch embedding: {str(e)}")


@app.post("/process")
async def process_payload(payload: Dict[str, Any] = Body(...)):
    """
    API xử lý trực tiếp toàn bộ payload JSON (tương đương message từ RabbitMQ),
    hỗ trợ cả batch segments của cuộc họp hoặc single segment.
    """
    try:
        result = process_transcript_payload(payload)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi xử lý payload: {str(e)}")


if __name__ == "__main__":
    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)
