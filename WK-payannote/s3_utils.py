import os
import time
from datetime import timedelta
from minio import Minio
from dotenv import load_dotenv
from diarize_utils import slice_audio_segment

def get_s3_client():
    load_dotenv(override=True)
    s3_endpoint = os.getenv("S3_ENDPOINT", "192.168.20.251")
    s3_port = os.getenv("S3_PORT", "7001")
    access_key = os.getenv("S3_ACCESS_KEY", "70hS9uziEmRPsm8oUMEd")
    secret_key = os.getenv("S3_SECRET_KEY", "iLUE067FGIRG17RtAnVzbAZ8ujkwufnb3Bllmiuw")
    
    endpoint = f"{s3_endpoint}:{s3_port}" if s3_port else s3_endpoint
    use_ssl = os.getenv("S3_USE_SSL", "false").lower() in ("true", "1") or str(s3_port) == "443"

    return Minio(
        endpoint=endpoint,
        access_key=access_key,
        secret_key=secret_key,
        secure=use_ssl
    )

def ensure_bucket_exists(client: Minio, bucket_name: str):
    try:
        if not client.bucket_exists(bucket_name):
            client.make_bucket(bucket_name)
            print(f"[v] [RustFS] Đã tạo mới bucket [{bucket_name}]")
    except Exception as e:
        print(f"[!] [RustFS] Kiểm tra bucket [{bucket_name}]: {e}")

def upload_file_to_rustfs(file_path: str, object_name: str = None, bucket_name: str = None, content_type: str = "audio/wav") -> dict:
    """
    Upload 1 file lên RustFS/S3 và trả về metadata kèm URL (Presigned URL & Direct URL)
    """
    load_dotenv(override=True)
    client = get_s3_client()
    bucket = bucket_name or os.getenv("S3_BUCKET_DIARIZE", "meeting-diarize")
    ensure_bucket_exists(client, bucket)

    if not object_name:
        filename = os.path.basename(file_path)
        timestamp_ms = int(time.time() * 1000)
        object_name = f"{timestamp_ms}-{filename}"

    file_size = os.path.getsize(file_path)
    client.fput_object(
        bucket_name=bucket,
        object_name=object_name,
        file_path=file_path,
        content_type=content_type
    )

    s3_endpoint = os.getenv("S3_ENDPOINT", "192.168.20.251")
    s3_port = os.getenv("S3_PORT", "7001")
    scheme = "https" if os.getenv("S3_USE_SSL", "false").lower() in ("true", "1") or str(s3_port) == "443" else "http"
    direct_url = f"{scheme}://{s3_endpoint}:{s3_port}/{bucket}/{object_name}"

    try:
        presigned_url = client.get_presigned_url("GET", bucket, object_name, expires=timedelta(days=7))
    except Exception:
        presigned_url = direct_url

    return {
        "bucketName": bucket,
        "bucket_name": bucket,
        "objectKey": object_name,
        "object_key": object_name,
        "fileSize": file_size,
        "file_size": file_size,
        "url": presigned_url,
        "file_url": presigned_url,
        "direct_url": direct_url
    }

def slice_and_upload_segments_to_rustfs(
    input_wav: str,
    segments: list,
    audio_upload_id: any,
    task_id: str,
    progress_callback = None
) -> list:
    """
    Sau khi PyAnnote tách câu:
    1. Cắt từng segment âm thanh theo mốc start, end
    2. Upload trực tiếp từng file segment lên RustFS bucket S3_BUCKET_DIARIZE
    3. Gắn thông tin URL và objectKey vào từng segment
    4. Dọn dẹp các file wav tạm trên ổ cứng
    """
    load_dotenv(override=True)
    bucket_name = os.getenv("S3_BUCKET_DIARIZE", "meeting-diarize")
    client = get_s3_client()
    ensure_bucket_exists(client, bucket_name)

    total = len(segments)
    print(f"\n[*] [RustFS] Bắt đầu cắt và upload {total} file segments lên RustFS bucket [{bucket_name}]...")

    s3_endpoint = os.getenv("S3_ENDPOINT", "192.168.20.251")
    s3_port = os.getenv("S3_PORT", "7001")
    scheme = "https" if os.getenv("S3_USE_SSL", "false").lower() in ("true", "1") or str(s3_port) == "443" else "http"

    upload_id_tag = audio_upload_id if audio_upload_id is not None else task_id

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
                timestamp_ms = int(time.time() * 1000)
                object_name = f"{timestamp_ms}-temp_seg_{upload_id_tag}_{sentence_index}.wav"

                # 2. Upload lên RustFS
                client.fput_object(
                    bucket_name=bucket_name,
                    object_name=object_name,
                    file_path=temp_seg_file,
                    content_type="audio/wav"
                )

                # 3. Tạo URLs
                direct_url = f"{scheme}://{s3_endpoint}:{s3_port}/{bucket_name}/{object_name}"
                try:
                    presigned_url = client.get_presigned_url("GET", bucket_name, object_name, expires=timedelta(days=7))
                except Exception:
                    presigned_url = direct_url

                # 4. Gắn metadata đầy đủ vào segment
                seg["audioUploadId"] = int(upload_id_tag) if str(upload_id_tag).isdigit() else upload_id_tag
                seg["audio_upload_id"] = int(upload_id_tag) if str(upload_id_tag).isdigit() else upload_id_tag
                seg["sentence_index"] = sentence_index
                seg["sentenceIndex"] = sentence_index
                seg["startTime"] = seg["start"]
                seg["endTime"] = seg["end"]
                seg["start_time"] = seg["start"]
                seg["end_time"] = seg["end"]
                seg["duration"] = seg.get("duration", round(seg["end"] - seg["start"], 2))
                seg["objectKey"] = object_name
                seg["object_key"] = object_name
                seg["bucketName"] = bucket_name
                seg["bucket_name"] = bucket_name
                seg["fileSize"] = file_size
                seg["file_size"] = file_size
                seg["url"] = presigned_url
                seg["file_url"] = presigned_url
                seg["direct_url"] = direct_url
                seg["confidenceScore"] = seg.get("confidence_score", 0.95)
                seg["confidence_score"] = seg.get("confidence_score", 0.95)

                if idx % 10 == 0 or idx == total:
                    print(f"[-] [RustFS] Đã upload {idx}/{total} segments lên [{bucket_name}]")
                if progress_callback:
                    pct = min(98, 80 + int((idx / total) * 18))
                    progress_callback(pct, f"Đang cắt và upload segment {idx}/{total} lên RustFS...")
            else:
                print(f"[!] Không thể cắt segment {sentence_index} ({seg.get('start')}s -> {seg.get('end')}s)")
        except Exception as e:
            print(f"[x] Lỗi khi upload segment {sentence_index} lên RustFS: {e}")
        finally:
            if os.path.exists(temp_seg_file):
                try:
                    os.remove(temp_seg_file)
                except Exception:
                    pass

    print(f"[v] [RustFS] Hoàn tất lưu {total} segments lên RustFS bucket [{bucket_name}].")
    return segments
