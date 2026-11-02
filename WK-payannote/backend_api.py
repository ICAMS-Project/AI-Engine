import os
import time
import uuid
import requests
from dotenv import load_dotenv
from diarize_utils import slice_audio_segment

def is_valid_uuid(val: any) -> bool:
    if not val:
        return False
    try:
        uuid_obj = uuid.UUID(str(val))
        return str(uuid_obj) == str(val).lower()
    except (ValueError, AttributeError, TypeError):
        return False

def get_backend_upload_url() -> str:
    load_dotenv(override=True)
    raw_url = os.getenv("BACKEND_URL", "").strip()
    if not raw_url:
        return ""
    if not raw_url.endswith("/upload-audio"):
        if raw_url.endswith("/audio-segments"):
            raw_url = f"{raw_url}/upload-audio"
        else:
            raw_url = f"{raw_url.rstrip('/')}/audio-segments/upload-audio"
    return raw_url

def upload_single_segment(
    file_path: str,
    audio_upload_id: any,
    start_time: float,
    end_time: float,
    speaker: str = "SPEAKER",
    confidence_score: float = 0.95,
    max_retries: int = 3
) -> dict:
    url = get_backend_upload_url()
    if not url:
        return {}
    
    data = {
        "startTime": str(start_time),
        "endTime": str(end_time),
        "person": str(speaker) if speaker else "SPEAKER",
        "confidenceScore": str(confidence_score)
    }
    
    # Chỉ truyền audioUploadId nếu là định dạng UUID hợp lệ
    target_uuid = audio_upload_id if is_valid_uuid(audio_upload_id) else None
    if target_uuid:
        data["audioUploadId"] = str(target_uuid)
        
    filename = os.path.basename(file_path)

    for attempt in range(1, max_retries + 1):
        try:
            with open(file_path, "rb") as f:
                files = {"file": (filename, f, "audio/wav")}
                res = requests.post(url, data=data, files=files, timeout=(20, 60))
                
            if res.status_code in (200, 201):
                return res.json()
            else:
                print(f"[!] [Backend API] Lần thử {attempt}/{max_retries} trả về mã {res.status_code}: {res.text}")
        except Exception as e:
            print(f"[!] [Backend API] Lần thử {attempt}/{max_retries} gặp lỗi: {e}")
        
        if attempt < max_retries:
            time.sleep(1.5)
            
    return {}

def slice_and_save_segments_to_db(
    input_wav: str,
    segments: list,
    audio_upload_id: any,
    task_id: str,
    progress_callback = None
) -> list:
    """
    1. Cắt từng segment âm thanh theo mốc start, end
    2. Gọi BACKEND_URL (POST /audio-segments/upload-audio) để lưu từng segment vào DB
    3. Gắn thông tin trả về từ DB (id, audioSegmentId, url, objectKey,...) vào từng segment
    4. Dọn dẹp các file wav tạm trên ổ cứng
    """
    total = len(segments)
    upload_url = get_backend_upload_url()
    print(f"\n[*] [Backend API] Bắt đầu cắt và gọi API để lưu {total} segments về DB qua {upload_url}...")

    # Xác định UUID hợp lệ nếu có
    valid_upload_id = audio_upload_id if is_valid_uuid(audio_upload_id) else (task_id if is_valid_uuid(task_id) else None)

    for idx, seg in enumerate(segments, 1):
        sentence_index = seg.get("sentence_index", idx)
        temp_seg_file = f"temp_seg_{task_id}_{sentence_index}.wav"

        try:
            # 1. Cắt đoạn âm thanh
            sliced = slice_audio_segment(
                input_wav=input_wav,
                start_sec=seg["start"],
                end_sec=seg["end"],
                output_segment_wav=temp_seg_file
            )

            if sliced and os.path.exists(temp_seg_file):
                file_size = os.path.getsize(temp_seg_file)

                # 2. Upload file segment lên BACKEND_URL để lưu DB
                speaker_name = seg.get("speaker") or "SPEAKER"
                resp = upload_single_segment(
                    file_path=temp_seg_file,
                    audio_upload_id=valid_upload_id,
                    start_time=seg["start"],
                    end_time=seg["end"],
                    speaker=speaker_name,
                    confidence_score=seg.get("confidence_score", 0.95)
                )

                audio_segment = resp.get("audioSegment", {})
                storage_object = resp.get("storageObject", {})
                segment_url = resp.get("url") or resp.get("file_url")

                # 3. Gắn metadata đầy đủ từ DB vào segment
                seg_db_id = audio_segment.get("id")
                if seg_db_id:
                    seg["id"] = seg_db_id
                    seg["audioSegmentId"] = seg_db_id
                    seg["audio_segment_id"] = seg_db_id

                if valid_upload_id:
                    seg["audioUploadId"] = str(valid_upload_id)
                    seg["audio_upload_id"] = str(valid_upload_id)

                seg["sentence_index"] = sentence_index
                seg["sentenceIndex"] = sentence_index
                seg["startTime"] = seg["start"]
                seg["endTime"] = seg["end"]
                seg["start_time"] = seg["start"]
                seg["end_time"] = seg["end"]
                seg["duration"] = seg.get("duration", round(seg["end"] - seg["start"], 2))
                seg["speaker"] = audio_segment.get("person") or speaker_name
                seg["confidenceScore"] = seg.get("confidence_score", 0.95)
                seg["confidence_score"] = seg.get("confidence_score", 0.95)

                if storage_object:
                    seg["objectKey"] = storage_object.get("objectKey")
                    seg["object_key"] = storage_object.get("objectKey")
                    seg["bucketName"] = storage_object.get("bucketName")
                    seg["bucket_name"] = storage_object.get("bucketName")
                    seg["fileSize"] = storage_object.get("fileSize", file_size)
                    seg["file_size"] = storage_object.get("fileSize", file_size)
                    seg["segmentStorageObjectId"] = audio_segment.get("segmentStorageObjectId")

                if segment_url:
                    seg["url"] = segment_url
                    seg["file_url"] = segment_url

                if idx % 5 == 0 or idx == total:
                    print(f"[-] [Backend API] Đã lưu {idx}/{total} segments về DB (segment_id: {seg_db_id or 'ok'})")

                if progress_callback:
                    pct = min(98, 80 + int((idx / total) * 18))
                    progress_callback(pct, f"Đã lưu đoạn câu {idx}/{total} về DB qua BACKEND_URL...")
            else:
                print(f"[!] Không thể cắt segment {sentence_index} ({seg.get('start')}s -> {seg.get('end')}s)")
        except Exception as e:
            print(f"[x] Lỗi khi cắt/lưu segment {sentence_index} về DB: {e}")
        finally:
            if os.path.exists(temp_seg_file):
                try:
                    os.remove(temp_seg_file)
                except Exception:
                    pass

    print(f"[v] [Backend API] Hoàn tất lưu {total} segments về DB qua BACKEND_URL.")
    return segments
