import os
import json
import time
import uuid
import threading
import pika
import requests
from dotenv import load_dotenv
from speech_utils import (
    get_embedding, 
    download_audio_from_url, 
    identify_speaker_from_embedding, 
    extract_speaker_candidates,
    slice_segment_audio_ffmpeg
)

load_dotenv()

# Cấu hình mạng & RabbitMQ
RABBITMQ_HOST = os.getenv('RABBITMQ_HOST', '100.103.219.4')
RABBITMQ_PORT = int(os.getenv('RABBITMQ_PORT', 5672))
RABBITMQ_USER = os.getenv('RABBITMQ_USER', 'admin')
RABBITMQ_PASSWORD = os.getenv('RABBITMQ_PASSWORD', '123@123AbcTH')

# 1. Voice Embedding Profile Queues
QUEUE_NAME = os.getenv('QUEUE_NAME', 'embedding-audio')
RESULT_QUEUE_NAME = os.getenv('RESULT_QUEUE_NAME', 'embedding-audio-result')

# 2. Speaker Identification Queues
QUEUE_NAME_IDENTIFICATION = os.getenv('QUEUE_NAME_IDENTIFICATION', 'Identification')
RESULT_QUEUE_NAME_IDENTIFICATION = os.getenv('RESULT_QUEUE_NAME_Identification', 'Identification-result')

BASE_AI_URL = os.getenv('WK_VOICE_URL', 'http://127.0.0.1:7894')


def process_embedding_message(ch, method, properties, body):
    """Xử lý task trích xuất Voice Sample Embedding cho Profile người dùng"""
    sample_id = "unknown"
    task_result = {"success": False, "error": None, "payload": None}

    def run_worker():
        nonlocal sample_id
        temp_file = None
        try:
            load_dotenv(override=True)
            data = json.loads(body)
            print(f"\n[*] [RabbitMQ Embedding] Nhận task mới từ queue '{QUEUE_NAME}': {data}")

            sample_id = (
                data.get("profileId")
                or data.get("profile_id")
                or data.get("sample_id")
                or data.get("id")
                or data.get("voice_sample_id")
                or data.get("voiceSampleId")
                or data.get("sampleId")
            )

            file_url = (
                data.get("file_url")
                or data.get("audio_url")
                or data.get("url")
                or (data.get("storageObject", {}).get("url") if isinstance(data.get("storageObject"), dict) else None)
            )

            print(f"[*] [RabbitMQ Embedding] Đang xử lý Task Profile ID: {sample_id} | URL: {file_url}")

            if not file_url:
                raise ValueError("Không tìm thấy 'file_url' hoặc 'url' hợp lệ trong message.")

            # Tải audio và trích xuất vector embedding
            temp_file = f"temp_emb_{sample_id}_{uuid.uuid4().hex[:6]}.wav"
            download_audio_from_url(file_url, temp_file)
            embedding = get_embedding(temp_file)

            if not embedding:
                raise RuntimeError("Không trích xuất được embedding từ âm thanh.")

            res_payload = {
                "status": "success",
                "profileId": sample_id,
                "profile_id": sample_id,
                "sample_id": sample_id,
                "id": sample_id,
                "userId": data.get("userId") or data.get("user_id"),
                "user_id": data.get("userId") or data.get("user_id"),
                "storageObjectId": data.get("storageObjectId") or data.get("storage_object_id"),
                "storage_object_id": data.get("storageObjectId") or data.get("storage_object_id"),
                "durationSeconds": data.get("durationSeconds") or data.get("duration_seconds"),
                "duration_seconds": data.get("durationSeconds") or data.get("duration_seconds"),
                "embedding": embedding,
                "sampleStatus": "completed",
                "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }

            task_result["success"] = True
            task_result["payload"] = res_payload
            print(f"[v] [RabbitMQ Embedding] Trích xuất thành công vector 192-dim cho Profile ID: {sample_id}")

        except Exception as e:
            print(f"[x] [RabbitMQ Embedding] LỖI Profile ID {sample_id}: {e}")
            task_result["error"] = e
        finally:
            if temp_file and os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except Exception:
                    pass

    # Chạy inference trong Thread riêng để duy trì Heartbeat
    w_th = threading.Thread(target=run_worker, name=f"EmbWorker-{sample_id}")
    w_th.start()
    while w_th.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception:
            break
    w_th.join()

    target_queue = (
        (properties.reply_to if properties and properties.reply_to else None) 
        or os.getenv('RESULT_QUEUE_NAME', 'embedding-audio-result')
    )

    try:
        if task_result["success"]:
            if target_queue == RESULT_QUEUE_NAME:
                try:
                    ch.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)
                except Exception:
                    pass

            ch.basic_publish(
                exchange='',
                routing_key=target_queue,
                body=json.dumps(task_result["payload"], ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            print(f"[v] [RabbitMQ Embedding] Đã đẩy kết quả vào Queue '{target_queue}' cho ID {sample_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            err_payload = {
                "status": "failed",
                "profileId": sample_id,
                "profile_id": sample_id,
                "id": sample_id,
                "error": str(task_result["error"]),
                "sampleStatus": "failed",
                "failedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
            if target_queue == RESULT_QUEUE_NAME:
                try:
                    ch.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)
                except Exception:
                    pass

            ch.basic_publish(
                exchange='',
                routing_key=target_queue,
                body=json.dumps(err_payload, ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            ch.basic_ack(delivery_tag=method.delivery_tag)
    except Exception as e:
        print(f"[x] Lỗi ACK Embedding: {e}")
        try:
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception:
            pass


def process_identification_message(ch, method, properties, body):
    """
    Xử lý task Nhận diện người nói (Speaker Identification):
    Hỗ trợ 2 chế độ:
    1. BATCH MODE (Cấu trúc chuẩn mới): 1 message chứa meetingId, audioUploadId, mảng segments (VD: 90 segments), mảng profiles.
       Worker duyệt từng segment (tải file nhỏ từ meeting-diarize), nhận diện và trả về kết quả gom cụm vào queue 'Identification-result'.
    2. SINGLE SEGMENT MODE: 1 message cho 1 segment đơn lẻ (tương thích ngược).
    """
    task_id = "unknown"
    audio_upload_id = None
    task_result = {"success": False, "error": None, "payload": None}

    def run_identification():
        nonlocal task_id, audio_upload_id
        temp_audio_file = None
        try:
            load_dotenv(override=True)
            data = json.loads(body)

            # 1. Trích xuất thông tin định danh cấp tác vụ
            audio_upload_id = (
                data.get("audioUploadId")
                or data.get("audio_upload_id")
                or data.get("taskId")
                or data.get("correlationId")
                or (data.get("audioSegment", {}).get("audioUploadId") if isinstance(data.get("audioSegment"), dict) else None)
            )
            meeting_id = data.get("meetingId") or data.get("meeting_id")
            correlation_id = (
                (properties.correlation_id if properties and properties.correlation_id else None)
                or data.get("correlationId")
                or data.get("taskId")
                or audio_upload_id
            )
            task_id = str(data.get("taskId") or correlation_id or audio_upload_id or uuid.uuid4().hex[:12])
            threshold = float(data.get("threshold", 0.25))

            # 2. Trích xuất danh sách candidate profiles/speakers
            raw_candidates = (
                data.get("profiles")
                or data.get("speakers")
                or data.get("speaker_vectors")
                or data.get("speakerCandidates")
            )
            candidates = extract_speaker_candidates(raw_candidates) if raw_candidates else []

            # 3. Phân biệt BATCH MODE hay SINGLE SEGMENT MODE
            segments_list = data.get("segments")

            if isinstance(segments_list, list) and len(segments_list) > 0:
                # ========================================================
                # CHẾ ĐỘ 1: BATCH MODE (Xử lý toàn bộ segments của task)
                # ========================================================
                total_segments = len(segments_list)
                print(f"\n{'='*55}")
                print(f"[*] [RabbitMQ Identification BATCH] Nhận Upload ID: {audio_upload_id} (Meeting: {meeting_id})")
                print(f"[*] Tổng số segments: {total_segments} | Candidate profiles: {len(candidates)}")
                for c in candidates:
                    print(f"    + Profile: {c.get('speaker_name')} (ID: {c.get('profile_id')}) - {len(c.get('vectors', []))} vector(s)")
                print(f"{'='*55}")

                processed_segments = []
                matched_count = 0

                # Nếu không có candidate nào, không cần tải bất kỳ audio nào
                if len(candidates) == 0:
                    print(f"[!] Không có candidate profile nào -> Đánh dấu toàn bộ {total_segments} segments là 'Unknown' (bỏ qua download)")
                    for idx, seg in enumerate(segments_list):
                        if not isinstance(seg, dict):
                            continue
                        seg_copy = dict(seg)
                        seg_id = seg.get("id") or seg.get("segmentId") or seg.get("audioSegmentId") or f"seg_{idx}"
                        seg_copy["id"] = seg_id
                        seg_copy["segmentId"] = seg_id
                        seg_copy["audioSegmentId"] = seg_id
                        if audio_upload_id:
                            seg_copy["audioUploadId"] = audio_upload_id
                        seg_copy["person"] = "Unknown"
                        seg_copy["fullName"] = "Unknown"
                        seg_copy["speaker_name"] = "Unknown"
                        seg_copy["speakerId"] = None
                        seg_copy["profileId"] = None
                        seg_copy["userId"] = None
                        seg_copy["confidenceScore"] = 0.0
                        seg_copy["isMatched"] = False
                        processed_segments.append(seg_copy)
                else:
                    audio_cache = {}
                    consecutive_download_errors = 0

                    try:
                        for idx, seg in enumerate(segments_list):
                            if not isinstance(seg, dict):
                                continue

                            seg_copy = dict(seg)
                            seg_id = seg.get("id") or seg.get("segmentId") or seg.get("audioSegmentId") or f"seg_{idx}"
                            seg_url = (
                                seg.get("url")
                                or seg.get("fileUrl")
                                or seg.get("audioUrl")
                                or (seg.get("storageObject", {}).get("url") if isinstance(seg.get("storageObject"), dict) else None)
                            )

                            seg_copy["id"] = seg_id
                            seg_copy["segmentId"] = seg_id
                            seg_copy["audioSegmentId"] = seg_id
                            if audio_upload_id:
                                seg_copy["audioUploadId"] = audio_upload_id

                            # Nếu gặp lỗi kết nối quá 3 lần liên tiếp: tự động gán Unknown cho các segment còn lại
                            if consecutive_download_errors >= 3:
                                print(f"[!] Lỗi kết nối RustFS/Storage quá 3 lần liên tiếp -> Tự động đặt Segment {idx+1}/{total_segments} ({seg_id}) là 'Unknown' và chạy tiếp")
                                seg_copy["person"] = "Unknown"
                                seg_copy["fullName"] = "Unknown"
                                seg_copy["speaker_name"] = "Unknown"
                                seg_copy["speakerId"] = None
                                seg_copy["profileId"] = None
                                seg_copy["userId"] = None
                                seg_copy["confidenceScore"] = 0.0
                                seg_copy["isMatched"] = False
                                seg_copy["threshold"] = threshold
                                processed_segments.append(seg_copy)
                                continue

                            if not seg_url:
                                print(f"[!] Segment {idx+1}/{total_segments} (ID: {seg_id}) không có URL audio -> Bỏ qua")
                                seg_copy["person"] = "Unknown"
                                seg_copy["fullName"] = "Unknown"
                                seg_copy["speaker_name"] = "Unknown"
                                seg_copy["confidenceScore"] = 0.0
                                seg_copy["isMatched"] = False
                                processed_segments.append(seg_copy)
                                continue

                            # 1. Quản lý tải audio & Caching theo URL để tránh tải lặp lại file 70MB nhiều lần
                            master_audio_file = None
                            if seg_url in audio_cache and os.path.exists(audio_cache[seg_url]):
                                master_audio_file = audio_cache[seg_url]
                            else:
                                file_ext = os.path.splitext(seg_url.split("?")[0])[1] or ".wav"
                                temp_download_path = f"temp_master_{task_id}_{uuid.uuid4().hex[:6]}{file_ext}"
                                try:
                                    # Tự động thử lại tối đa 3 lần
                                    download_audio_from_url(seg_url, temp_download_path, timeout=25, max_retries=3)
                                    audio_cache[seg_url] = temp_download_path
                                    master_audio_file = temp_download_path
                                    consecutive_download_errors = 0
                                except Exception as dl_err:
                                    consecutive_download_errors += 1
                                    print(f"[x] Lỗi tải audio segment {seg_id} quá 3 lần ({dl_err}) -> Đặt 'Unknown' và chạy tiếp (Lỗi liên tiếp: {consecutive_download_errors}/3)")
                                    seg_copy["person"] = "Unknown"
                                    seg_copy["fullName"] = "Unknown"
                                    seg_copy["speaker_name"] = "Unknown"
                                    seg_copy["speakerId"] = None
                                    seg_copy["profileId"] = None
                                    seg_copy["userId"] = None
                                    seg_copy["confidenceScore"] = 0.0
                                    seg_copy["isMatched"] = False
                                    seg_copy["threshold"] = threshold
                                    seg_copy["error"] = str(dl_err)
                                    processed_segments.append(seg_copy)
                                    continue

                            # 2. Xác định cắt segment nếu có startTime & endTime
                            start_time = seg.get("startTime") if seg.get("startTime") is not None else seg.get("start")
                            end_time = seg.get("endTime") if seg.get("endTime") is not None else seg.get("end")

                            temp_slice_file = None
                            audio_for_embedding = master_audio_file

                            if start_time is not None and end_time is not None:
                                try:
                                    s_val = float(start_time)
                                    e_val = float(end_time)
                                    if e_val > s_val:
                                        temp_slice_file = f"temp_slice_{seg_id}_{uuid.uuid4().hex[:6]}.wav"
                                        sliced_ok = slice_segment_audio_ffmpeg(master_audio_file, s_val, e_val, temp_slice_file)
                                        if sliced_ok:
                                            audio_for_embedding = temp_slice_file
                                except Exception as slice_err:
                                    print(f"[!] Cảnh báo không cắt được segment {seg_id}: {slice_err}")

                            # 3. Trích xuất embedding và nhận diện speaker
                            try:
                                seg_embedding = get_embedding(audio_for_embedding)
                                match_res = identify_speaker_from_embedding(
                                    segment_embedding=seg_embedding,
                                    speaker_candidates=candidates,
                                    threshold=threshold
                                )

                                best_spk_id = match_res["best_speaker_id"]
                                best_spk_name = match_res["best_speaker_name"]
                                best_score = match_res["best_score"]
                                is_matched = match_res["is_matched"]
                                best_profile_id = match_res.get("best_profile_id")
                                best_user_id = match_res.get("best_user_id")
                                matched_cand = match_res.get("best_candidate") or next((c for c in candidates if c["speaker_id"] == best_spk_id), {})

                                if is_matched:
                                    matched_count += 1
                                    full_name = matched_cand.get("full_name") or best_spk_name
                                    seg_copy["person"] = full_name
                                    seg_copy["fullName"] = full_name
                                    seg_copy["speaker_name"] = full_name
                                    seg_copy["speakerId"] = best_profile_id or best_spk_id
                                    seg_copy["profileId"] = best_profile_id or best_spk_id
                                    seg_copy["userId"] = best_user_id or matched_cand.get("user_id")
                                    seg_copy["confidenceScore"] = best_score
                                    seg_copy["isMatched"] = True
                                else:
                                    seg_copy["person"] = "Unknown"
                                    seg_copy["fullName"] = "Unknown"
                                    seg_copy["speaker_name"] = "Unknown"
                                    seg_copy["speakerId"] = None
                                    seg_copy["profileId"] = None
                                    seg_copy["userId"] = None
                                    seg_copy["confidenceScore"] = best_score
                                    seg_copy["isMatched"] = False

                                seg_copy["threshold"] = threshold
                                print(f"[{idx+1}/{total_segments}] Segment {seg_id} -> {seg_copy['person']} (score: {best_score}, matched: {is_matched})")

                            except Exception as seg_err:
                                print(f"[x] Lỗi nhận diện segment {seg_id}: {seg_err} -> Đặt 'Unknown' và chạy tiếp")
                                seg_copy["person"] = "Unknown"
                                seg_copy["fullName"] = "Unknown"
                                seg_copy["speaker_name"] = "Unknown"
                                seg_copy["speakerId"] = None
                                seg_copy["profileId"] = None
                                seg_copy["userId"] = None
                                seg_copy["confidenceScore"] = 0.0
                                seg_copy["isMatched"] = False
                                seg_copy["error"] = str(seg_err)
                            finally:
                                if temp_slice_file and os.path.exists(temp_slice_file):
                                    try:
                                        os.remove(temp_slice_file)
                                    except Exception:
                                        pass

                            processed_segments.append(seg_copy)

                    finally:
                        # Dọn dẹp an toàn các file audio master đã cache trong batch
                        for cached_f in audio_cache.values():
                            if cached_f and os.path.exists(cached_f):
                                try:
                                    os.remove(cached_f)
                                except Exception:
                                    pass

                res_payload = {
                    "status": "success",
                    "audioUploadId": audio_upload_id,
                    "audio_upload_id": audio_upload_id,
                    "meetingId": meeting_id,
                    "meeting_id": meeting_id,
                    "taskId": task_id,
                    "task_id": task_id,
                    "correlationId": correlation_id,
                    "totalSegments": len(processed_segments),
                    "total_segments": len(processed_segments),
                    "matchedSegments": matched_count,
                    "matched_segments": matched_count,
                    "totalProfiles": len(candidates),
                    "total_profiles": len(candidates),
                    "segments": processed_segments,
                    "results": processed_segments,
                    "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                }

                task_result["success"] = True
                task_result["payload"] = res_payload
                print(f"[v] [RabbitMQ Identification BATCH] Hoàn tất {len(processed_segments)}/{total_segments} segments (Matched: {matched_count})")

            else:
                # ========================================================
                # CHẾ ĐỘ 2: SINGLE SEGMENT MODE (Tương thích ngược)
                # ========================================================
                segment_id = (
                    data.get("audioSegmentId")
                    or data.get("audio-segment-id")
                    or data.get("audio_segment_id")
                    or (data.get("audioSegment", {}).get("id") if isinstance(data.get("audioSegment"), dict) else None)
                    or data.get("segment_id")
                    or data.get("id")
                )

                file_url = (
                    (data.get("audioSegment", {}).get("url") if isinstance(data.get("audioSegment"), dict) else None)
                    or data.get("audio_url")
                    or data.get("file_url")
                    or data.get("url")
                )

                print(f"\n{'='*50}")
                print(f"[*] [RabbitMQ Identification SINGLE] Nhận Segment ID: {segment_id} (Upload ID: {audio_upload_id})")
                print(f"[*] Audio URL: {file_url}")
                print(f"[*] Số lượng candidate profiles: {len(candidates)}")
                print(f"{'='*50}")

                if len(candidates) == 0:
                    print(f"[!] Không có candidate nào -> Trả về Unknown ngay (bỏ qua download).")
                    res_payload = {
                        "status": "success",
                        "audioUploadId": audio_upload_id,
                        "audio_upload_id": audio_upload_id,
                        "audioSegmentId": segment_id,
                        "audio_segment_id": segment_id,
                        "segment_id": segment_id,
                        "id": segment_id,
                        "speakerId": None,
                        "profileId": None,
                        "userId": None,
                        "person": "Unknown",
                        "fullName": "Unknown",
                        "confidenceScore": 0.0,
                        "confidence_score": 0.0,
                        "isMatched": False,
                        "is_matched": False,
                        "threshold": threshold,
                        "ranking": [],
                        "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    }
                    task_result["success"] = True
                    task_result["payload"] = res_payload
                else:
                    if not file_url:
                        raise ValueError(f"Message Identification không chứa 'file_url' hoặc 'url' hợp lệ: {data}")

                    file_ext = os.path.splitext(file_url.split("?")[0])[1] or ".wav"
                    temp_audio_file = f"temp_identify_{segment_id}_{uuid.uuid4().hex[:8]}{file_ext}"

                    try:
                        download_audio_from_url(file_url, temp_audio_file, timeout=25, max_retries=3)
                        segment_embedding = get_embedding(temp_audio_file)

                        match_result = identify_speaker_from_embedding(
                            segment_embedding=segment_embedding,
                            speaker_candidates=candidates,
                            threshold=threshold
                        )
                        best_speaker_id = match_result["best_speaker_id"]
                        best_speaker_name = match_result["best_speaker_name"]
                        confidence_score = match_result["best_score"]
                        is_matched = match_result["is_matched"]
                        ranking = match_result.get("ranking", [])
                        best_profile_id = match_result.get("best_profile_id")
                        best_user_id = match_result.get("best_user_id")

                        res_payload = {
                            "status": "success",
                            "audioUploadId": audio_upload_id,
                            "audio_upload_id": audio_upload_id,
                            "audioSegmentId": segment_id,
                            "audio_segment_id": segment_id,
                            "segment_id": segment_id,
                            "id": segment_id,
                            "speakerId": best_profile_id if is_matched else None,
                            "speaker_id": best_profile_id if is_matched else None,
                            "profileId": best_profile_id if is_matched else None,
                            "userId": best_user_id if is_matched else None,
                            "person": best_speaker_name if is_matched else "Unknown",
                            "fullName": best_speaker_name if is_matched else None,
                            "speaker_name": best_speaker_name if is_matched else None,
                            "confidenceScore": confidence_score,
                            "confidence_score": confidence_score,
                            "isMatched": is_matched,
                            "is_matched": is_matched,
                            "threshold": threshold,
                            "ranking": ranking,
                            "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                        }
                        task_result["success"] = True
                        task_result["payload"] = res_payload
                        print(f"[v] [RabbitMQ Identification SINGLE] Segment {segment_id} -> {res_payload['person']} (score: {confidence_score}, matched: {is_matched})")
                    except Exception as single_err:
                        print(f"[x] Lỗi nhận diện single segment {segment_id} quá 3 lần ({single_err}) -> Trả về Unknown và hoàn tất")
                        res_payload = {
                            "status": "success",
                            "audioUploadId": audio_upload_id,
                            "audio_upload_id": audio_upload_id,
                            "audioSegmentId": segment_id,
                            "audio_segment_id": segment_id,
                            "segment_id": segment_id,
                            "id": segment_id,
                            "speakerId": None,
                            "profileId": None,
                            "userId": None,
                            "person": "Unknown",
                            "fullName": "Unknown",
                            "confidenceScore": 0.0,
                            "isMatched": False,
                            "threshold": threshold,
                            "error": str(single_err),
                            "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                        }
                        task_result["success"] = True
                        task_result["payload"] = res_payload
                    finally:
                        if temp_audio_file and os.path.exists(temp_audio_file):
                            try:
                                os.remove(temp_audio_file)
                            except Exception:
                                pass

        except Exception as e:
            print(f"[x] [RabbitMQ Identification] Lỗi task {task_id}: {e}")
            task_result["error"] = e

    # Chạy inference trong Thread riêng để duy trì RabbitMQ Heartbeat
    worker_th = threading.Thread(target=run_identification, name=f"IdentifyWorker-{task_id}")
    worker_th.start()
    while worker_th.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception:
            break
    worker_th.join()

    # Xác định queue trả kết quả
    try:
        data_body = json.loads(body) if isinstance(body, (str, bytes)) else {}
    except Exception:
        data_body = {}

    target_result_queue = (
        data_body.get("resultQueue")
        or data_body.get("result_queue")
        or (properties.reply_to if properties and properties.reply_to else None)
        or os.getenv("RESULT_QUEUE_NAME_Identification", "Identification-result")
    )

    try:
        if task_result["success"]:
            try:
                ch.queue_declare(queue=target_result_queue, durable=True)
            except Exception:
                pass

            ch.basic_publish(
                exchange='',
                routing_key=target_result_queue,
                body=json.dumps(task_result["payload"], ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            print(f"[v] [RabbitMQ Identification] Đã đẩy kết quả vào Queue '{target_result_queue}' cho Task ID: {task_id}")

            # Tự động đẩy tiếp sang STT nếu được cấu hình (mặc định: False - không tự động gọi STT)
            auto_forward = os.getenv("AUTO_FORWARD_TO_STT", "false").lower() in ("true", "1", "yes")
            should_forward_stt = data_body.get("forwardToStt", auto_forward) or data_body.get("forward_to_stt", auto_forward)

            if should_forward_stt:
                stt_queue = os.getenv("QUEUE_NAME_STT", "stt-audio")
                try:
                    ch.queue_declare(queue=stt_queue, durable=True)
                    ch.basic_publish(
                        exchange='',
                        routing_key=stt_queue,
                        body=json.dumps(task_result["payload"], ensure_ascii=False),
                        properties=pika.BasicProperties(
                            delivery_mode=2,
                            correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                            content_type="application/json"
                        )
                    )
                    print(f"[v] [RabbitMQ Identification -> STT] Đã đẩy task sang Queue '{stt_queue}' để chạy tiếp việc STT.")
                except Exception as fwd_err:
                    print(f"[!] Không thể đẩy task sang STT queue '{stt_queue}': {fwd_err}")
            else:
                print(f"[*] [RabbitMQ Identification] Đã tắt tự động gọi STT (AUTO_FORWARD_TO_STT=false).")


            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            err_payload = {
                "status": "failed",
                "audioUploadId": audio_upload_id,
                "audio_upload_id": audio_upload_id,
                "taskId": task_id,
                "error": str(task_result["error"]),
                "failedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
            try:
                ch.queue_declare(queue=target_result_queue, durable=True)
            except Exception:
                pass

            ch.basic_publish(
                exchange='',
                routing_key=target_result_queue,
                body=json.dumps(err_payload, ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            ch.basic_ack(delivery_tag=method.delivery_tag)
    except Exception as ack_err:
        print(f"[x] Lỗi ACK Identification: {ack_err}")
        try:
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception:
            pass


def main():
    while True:
        try:
            print(f"[*] [RabbitMQ SpeechBrain] Kết nối tới {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
            credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASSWORD)
            conn_params = pika.ConnectionParameters(
                host=RABBITMQ_HOST, 
                port=RABBITMQ_PORT, 
                credentials=credentials,
                heartbeat=60,
                blocked_connection_timeout=300
            )
            
            connection = pika.BlockingConnection(conn_params)
            channel = connection.channel()
            
            # Khai báo các hàng đợi
            channel.queue_declare(queue=QUEUE_NAME, durable=True)
            channel.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)
            channel.queue_declare(queue=QUEUE_NAME_IDENTIFICATION, durable=True)
            channel.queue_declare(queue=RESULT_QUEUE_NAME_IDENTIFICATION, durable=True)
            
            # Mỗi thời điểm chỉ lấy 1 message để tránh nghẽn RAM / GPU
            channel.basic_qos(prefetch_count=1)

            # Lắng nghe cả 2 queue: Embedding và Identification
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_embedding_message)
            channel.basic_consume(queue=QUEUE_NAME_IDENTIFICATION, on_message_callback=process_identification_message)
            
            print(f"[*] [RabbitMQ SpeechBrain] SẴN SÀNG!")
            print(f"    1. Task Profile: '{QUEUE_NAME}' -> Trả về '{RESULT_QUEUE_NAME}'")
            print(f"    2. Task Identification: '{QUEUE_NAME_IDENTIFICATION}' -> Trả về '{RESULT_QUEUE_NAME_IDENTIFICATION}'")
            channel.start_consuming()

        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] [RabbitMQ SpeechBrain] Mất kết nối ({e}). Thử lại sau 5 giây...")
            time.sleep(5)
        except Exception as e:
            print(f"[!] [RabbitMQ SpeechBrain] Lỗi ({e}). Thử lại sau 5 giây...")
            time.sleep(5)


def start_worker_thread():
    t = threading.Thread(target=main, daemon=True, name="SpeechBrainRabbitMQWorker")
    t.start()
    return t


if __name__ == '__main__':
    main()
