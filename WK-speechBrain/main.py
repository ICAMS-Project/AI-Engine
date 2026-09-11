import os
import uuid
import shutil
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, File, HTTPException
from dotenv import load_dotenv
from speech_utils import get_embedding
from worker import start_worker_thread

load_dotenv()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Khởi động RabbitMQ Worker chạy ngầm song song với FastAPI
    print("[*] Đang khởi động RabbitMQ Worker chạy song song cùng Web API...")
    start_worker_thread()
    yield
    print("[*] Đang tắt service...")

app = FastAPI(title="SpeechBrain Embedding Service", lifespan=lifespan)

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8000))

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

if __name__ == "__main__":
    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)