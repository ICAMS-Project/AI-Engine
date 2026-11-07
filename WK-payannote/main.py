import os
import uuid
import shutil
import uvicorn
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, BackgroundTasks, HTTPException
from dotenv import load_dotenv

from diarize_utils import convert_video_to_wav, run_diarization, slice_audio_segment, get_device
from progress_notifier import ProgressNotifier

from contextlib import asynccontextmanager

load_dotenv()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Tự động khởi chạy RabbitMQ Worker chạy ngầm song song với API
    if os.getenv("RABBITMQ_HOST"):
        from worker import start_worker_thread
        print("[*] [System] Đang khởi động RabbitMQ Worker chạy song song cùng Web API...")
        start_worker_thread()
    yield
    print("[*] [System] Đang tắt service...")

app = FastAPI(
    title="PyAnnote Video Diarization & Segmentation Service",
    description="Dịch vụ nhận video, tự trích xuất WAV 16kHz, tách câu theo từng người nói và liên tục báo cáo tiến độ về Backend.",
    lifespan=lifespan
)

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8008))


def process_video_pipeline(
    task_id: str, 
    video_path: str, 
    audio_upload_id: Optional[int] = None,
    upload_to_api: bool = False,
    min_duration: Optional[float] = None
) -> dict:
    """
    Quy trình xử lý video ngầm (Background Task / Worker):
    1. Convert video -> WAV 16kHz
    2. Chạy PyAnnote Diarization tách các câu theo người nói (lọc bỏ các câu < min_duration)
    3. Cắt từng câu và upload lên Backend qua API nếu upload_to_api=True
    4. Báo cáo tiến độ và trả về diarize_result
    """
    wav_path = f"temp_audio_{task_id}.wav"

    try:
        # Bước 1: Khởi động
        ProgressNotifier.notify(
            task_id=task_id,
            status="STARTED",
            progress=10,
            stage="RECEIVING",
            message="Đã nhận video thành công, bắt đầu chuẩn bị xử lý."
        )

        # Bước 2: Convert Video sang WAV
        ProgressNotifier.notify(
            task_id=task_id,
            status="PROCESSING",
            progress=25,
            stage="CONVERTING",
            message="Đang trích xuất âm thanh từ video sang định dạng WAV 16kHz Mono..."
        )
        convert_video_to_wav(video_path, wav_path)

        # Bước 3: Chạy AI Diarization
        def progress_callback(pct, msg):
            ProgressNotifier.notify(
                task_id=task_id,
                status="PROCESSING",
                progress=pct,
                stage="DIARIZING",
                message=msg
            )

        ProgressNotifier.notify(
            task_id=task_id,
            status="PROCESSING",
            progress=35,
            stage="DIARIZING",
            message="Bắt đầu phân tích AI, nhận diện người nói và tách từng câu..."
        )

        diarize_result = run_diarization(wav_path, progress_callback=progress_callback, min_duration=min_duration)
        segments = diarize_result.get("segments", [])

        total_segs = len(segments)

        # Bước 4: Cắt nhỏ từng câu (Upload RustFS hoặc gọi BACKEND_URL nếu có cấu hình)
        if total_segs > 0:
            backend_url = os.getenv("BACKEND_URL", "").strip()
            if backend_url:
                from backend_api import slice_and_save_segments_to_db
                print(f"[*] Bắt đầu cắt và gọi BACKEND_URL để lưu {total_segs} segments về DB...")
                segments = slice_and_save_segments_to_db(
                    input_wav=wav_path,
                    segments=segments,
                    audio_upload_id=audio_upload_id,
                    task_id=task_id,
                    progress_callback=progress_callback
                )
            else:
                from s3_utils import slice_and_upload_segments_to_rustfs
                print(f"[*] [RustFS] Bắt đầu cắt và upload {total_segs} segments lên RustFS...")
                segments = slice_and_upload_segments_to_rustfs(
                    input_wav=wav_path,
                    segments=segments,
                    audio_upload_id=audio_upload_id,
                    task_id=task_id,
                    progress_callback=progress_callback
                )
            diarize_result["segments"] = segments

        # Bước 5: Hoàn tất
        ProgressNotifier.notify(
            task_id=task_id,
            status="COMPLETED",
            progress=100,
            stage="DONE",
            message=f"Hoàn thành xuất sắc! Đã cắt và tách thành công {diarize_result['total_sentences']} đoạn câu nói.",
            data=diarize_result
        )

        return diarize_result


    except Exception as e:
        print(f"[x] Lỗi xử lý Task {task_id}: {e}")
        ProgressNotifier.notify(
            task_id=task_id,
            status="FAILED",
            progress=0,
            stage="ERROR",
            message=f"Xử lý thất bại: {str(e)}",
            data={"error": str(e)}
        )
        raise e
    finally:
        # Dọn dẹp an toàn các file tạm
        for p in [video_path, wav_path]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

@app.post("/diarize/process", status_code=202)
async def process_video_async(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    task_id: Optional[str] = Form(None),
    audioUploadId: Optional[int] = Form(None)
):
    """
    API tiếp nhận file video từ người dùng:
    - Trả về ngay mã 202 Accepted kèm task_id
    - Tự động chạy tiến trình ngầm, cắt câu và đẩy lên Backend /audio-segments/upload-segment.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="Không tìm thấy tên file.")

    # Sinh task_id nếu người dùng không truyền
    assigned_task_id = task_id or (str(audioUploadId) if audioUploadId else f"task_{uuid.uuid4().hex[:12]}")
    
    # Lưu file video tạm
    file_ext = os.path.splitext(file.filename)[1] or ".mp4"
    temp_video_path = f"temp_video_{assigned_task_id}{file_ext}"

    try:
        with open(temp_video_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        
        if os.path.getsize(temp_video_path) == 0:
            if os.path.exists(temp_video_path):
                os.remove(temp_video_path)
            raise HTTPException(status_code=400, detail="File video tải lên bị rỗng (0 bytes).")
    except Exception as e:
        if os.path.exists(temp_video_path):
            os.remove(temp_video_path)
        raise HTTPException(status_code=500, detail=f"Không thể lưu file video tạm: {str(e)}")

    # Giao việc cho Background Tasks
    background_tasks.add_task(process_video_pipeline, assigned_task_id, temp_video_path, audioUploadId)

    return {
        "status": "ACCEPTED",
        "task_id": assigned_task_id,
        "audioUploadId": audioUploadId,
        "filename": file.filename,
        "message": "Video đã được tiếp nhận thành công. Hệ thống đang tách câu và sẽ tự động cắt từng file audio gửi lên Backend."
    }


@app.post("/diarize/sync")
async def process_video_sync(
    file: UploadFile = File(...),
    task_id: Optional[str] = Form(None)
):
    """
    API xử lý đồng bộ (Dành cho việc test trực tiếp trên Postman/Curl để đợi lấy kết quả ngay).
    """
    assigned_task_id = task_id or f"sync_{uuid.uuid4().hex[:8]}"
    file_ext = os.path.splitext(file.filename)[1] or ".mp4"
    temp_video_path = f"temp_sync_{assigned_task_id}{file_ext}"
    temp_wav_path = f"temp_sync_{assigned_task_id}.wav"

    try:
        with open(temp_video_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        convert_video_to_wav(temp_video_path, temp_wav_path)
        result = run_diarization(temp_wav_path)
        segments = result.get("segments", [])
        if segments:
            from backend_api import slice_and_save_segments_to_db
            segments = slice_and_save_segments_to_db(
                input_wav=temp_wav_path,
                segments=segments,
                audio_upload_id=assigned_task_id,
                task_id=assigned_task_id
            )
            result["segments"] = segments
        return {
            "status": "SUCCESS",
            "task_id": assigned_task_id,
            "data": result
        }
    finally:
        for p in [temp_video_path, temp_wav_path]:
            if os.path.exists(p):
                os.remove(p)

@app.get("/health")
def health_check():
    """Kiểm tra sức khỏe hệ thống và phần cứng suy luận"""
    return {
        "status": "HEALTHY",
        "service": "WK-payannote",
        "device": str(get_device()),
        "port": PORT
    }

if __name__ == "__main__":
    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)
