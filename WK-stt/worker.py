import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
import json
import time
import uuid
import threading
import pika
import requests
from dotenv import load_dotenv
from stt_utils import download_audio_from_url, transcribe_audio, send_transcript_to_backend, slice_segment_audio_ffmpeg

load_dotenv()

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "100.103.219.4")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", 5672))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "123@123AbcTH")

QUEUE_NAME = os.getenv("QUEUE_NAME", "stt-audio")
RABBITMQ_QUEUE_STT_RESULT = os.getenv("RABBITMQ_QUEUE_STT_RESULT", "stt-audio-result")


def process_message(ch, method, properties, body):
    """
    Xử lý task Speech-To-Text (Whisper):
    Hỗ trợ 2 chế độ:
    1. BATCH MODE: Nhận danh sách `segments` (sau khi đã nhận diện người nói từ SpeechBrain),
       phiên âm từng đoạn audio, thêm text/transcript vào mỗi segment và trả kết quả tổng hợp về 'stt-audio-result'.
    2. SINGLE SEGMENT MODE: Nhận 1 segment đơn lẻ và trả kết quả về 'stt-audio-result'.
    """
    task_id = "unknown"
    audio_upload_id = None
    task_result = {"success": False, "error": None, "payload": None}

    def run_worker():
        nonlocal task_id, audio_upload_id
        try:
            load_dotenv(override=True)
            data = json.loads(body)

            # 1. Trích xuất thông tin chung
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
            lang = data.get("language")

            segments_list = data.get("segments")

            if isinstance(segments_list, list) and len(segments_list) > 0:
                # ========================================================
                # CHẾ ĐỘ 1: BATCH MODE (Duyệt mảng segments của meeting)
                # ========================================================
                total_segments = len(segments_list)
                print(f"\n{'='*55}")
                print(f"[*] [RabbitMQ STT BATCH] Nhận Upload ID: {audio_upload_id} (Meeting: {meeting_id})")
                print(f"[*] Tổng số segments cần phiên âm Whisper: {total_segments}")
                print(f"{'='*55}")

                processed_segments = []
                audio_cache = {}
                consecutive_download_errors = 0

                try:
                    for idx, seg in enumerate(segments_list):
                        if not isinstance(seg, dict):
                            continue

                        seg_copy = dict(seg)
                        seg_id = (
                            seg.get("id")
                            or seg.get("segmentId")
                            or seg.get("audioSegmentId")
                            or f"seg_{idx}"
                        )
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

                        # Nếu gặp lỗi kết nối quá 3 lần liên tiếp: tự động gán rỗng cho các segment còn lại
                        if consecutive_download_errors >= 3:
                            print(f"[!] Lỗi kết nối RustFS/Storage quá 3 lần liên tiếp -> Bỏ qua phiên âm Segment {idx+1}/{total_segments} ({seg_id})")
                            seg_copy["text"] = ""
                            seg_copy["transcript"] = ""
                            processed_segments.append(seg_copy)
                            continue

                        if not seg_url:
                            print(f"[!] Segment {idx+1}/{total_segments} (ID: {seg_id}) không có URL audio -> Bỏ qua")
                            seg_copy["text"] = ""
                            seg_copy["transcript"] = ""
                            processed_segments.append(seg_copy)
                            continue

                        # 1. Quản lý tải audio & Caching theo URL để tránh tải lặp lại file 70MB nhiều lần
                        master_audio_file = None
                        if seg_url in audio_cache and os.path.exists(audio_cache[seg_url]):
                            master_audio_file = audio_cache[seg_url]
                        else:
                            file_ext = os.path.splitext(seg_url.split("?")[0])[1] or ".wav"
                            temp_download_path = f"temp_master_stt_{task_id}_{uuid.uuid4().hex[:6]}{file_ext}"
                            try:
                                # Tự động thử lại tối đa 3 lần
                                download_audio_from_url(seg_url, temp_download_path, timeout=25, max_retries=3)
                                audio_cache[seg_url] = temp_download_path
                                master_audio_file = temp_download_path
                                consecutive_download_errors = 0
                            except Exception as dl_err:
                                consecutive_download_errors += 1
                                print(f"[x] Lỗi tải audio segment {seg_id} quá 3 lần ({dl_err}) -> Đặt text rỗng và chạy tiếp (Lỗi liên tiếp: {consecutive_download_errors}/3)")
                                seg_copy["text"] = ""
                                seg_copy["transcript"] = ""
                                seg_copy["error"] = str(dl_err)
                                processed_segments.append(seg_copy)
                                continue

                        # 2. Cắt segment nếu có startTime & endTime
                        start_time = seg.get("startTime") if seg.get("startTime") is not None else seg.get("start")
                        end_time = seg.get("endTime") if seg.get("endTime") is not None else seg.get("end")

                        temp_slice_file = None
                        audio_for_stt = master_audio_file

                        if start_time is not None and end_time is not None:
                            try:
                                s_val = float(start_time)
                                e_val = float(end_time)
                                if e_val > s_val:
                                    temp_slice_file = f"temp_stt_slice_{seg_id}_{uuid.uuid4().hex[:6]}.wav"
                                    sliced_ok = slice_segment_audio_ffmpeg(master_audio_file, s_val, e_val, temp_slice_file)
                                    if sliced_ok:
                                        audio_for_stt = temp_slice_file
                            except Exception as slice_err:
                                print(f"[!] Cảnh báo không cắt được segment {seg_id}: {slice_err}")

                        # 3. Chạy Whisper STT
                        try:
                            stt_result = transcribe_audio(audio_for_stt, language=lang)
                            text = stt_result.get("text", "").strip()

                            seg_copy["text"] = text
                            seg_copy["transcript"] = text
                            person_info = seg_copy.get("person") or seg_copy.get("fullName") or "Unknown"
                            print(f"[{idx+1}/{total_segments}] Segment {seg_id} ({person_info}) -> \"{text}\"")

                            # Gọi thêm callback API nếu được bật
                            if data.get("notifyBackendHttp", False):
                                try:
                                    send_transcript_to_backend(segment_id=seg_id, text=text)
                                except Exception:
                                    pass

                        except Exception as seg_err:
                            print(f"[x] Lỗi phiên âm segment {seg_id}: {seg_err}")
                            seg_copy["text"] = ""
                            seg_copy["transcript"] = ""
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
                    "segments": processed_segments,
                    "results": processed_segments,
                    "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                }

                task_result["success"] = True
                task_result["payload"] = res_payload
                print(f"[v] [RabbitMQ STT BATCH] Hoàn tất phiên âm {len(processed_segments)}/{total_segments} segments")

            else:
                # ========================================================
                # CHẾ ĐỘ 2: SINGLE SEGMENT MODE (Tương thích ngược)
                # ========================================================
                segment_id = (
                    data.get("audio-segment-id")
                    or data.get("audio_segment_id")
                    or data.get("audioSegmentId")
                    or data.get("segment_id")
                    or data.get("id")
                    or (data.get("audioSegment", {}).get("id") if isinstance(data.get("audioSegment"), dict) else None)
                )

                file_url = (
                    (data.get("audioSegment", {}).get("url") if isinstance(data.get("audioSegment"), dict) else None)
                    or data.get("audio-url")
                    or data.get("file-url")
                    or data.get("file_url")
                    or data.get("audio_url")
                    or data.get("url")
                )

                if not file_url:
                    raise ValueError(f"Message STT không chứa 'file_url' hoặc 'url' hợp lệ: {data}")

                print(f"\n{'='*50}")
                print(f"[*] [RabbitMQ STT SINGLE] Nhận Task Segment ID: {segment_id} (Upload ID: {audio_upload_id})")
                print(f"[*] File URL: {file_url}")
                print(f"{'='*50}")

                file_ext = os.path.splitext(file_url.split("?")[0])[1] or ".wav"
                temp_file_path = f"temp_stt_{segment_id}_{uuid.uuid4().hex[:6]}{file_ext}"

                try:
                    download_audio_from_url(file_url, temp_file_path, timeout=25, max_retries=3)
                    stt_result = transcribe_audio(temp_file_path, language=lang)
                    text = stt_result.get("text", "").strip()

                    print(f"[v] [STT Hoàn tất] ID {segment_id} -> \"{text}\"")

                    res_payload = {
                        "status": "success",
                        "audioUploadId": audio_upload_id,
                        "audio_upload_id": audio_upload_id,
                        "audioSegmentId": segment_id,
                        "audio_segment_id": segment_id,
                        "segment_id": segment_id,
                        "id": segment_id,
                        "text": text,
                        "transcript": text,
                        "language": stt_result.get("language", "vi"),
                        "taskId": task_id,
                        "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    }

                    if segment_id and data.get("notifyBackendHttp", False):
                        try:
                            send_transcript_to_backend(segment_id=segment_id, text=text)
                        except Exception:
                            pass

                    task_result["success"] = True
                    task_result["payload"] = res_payload
                except Exception as single_err:
                    print(f"[x] Lỗi phiên âm single segment {segment_id} quá 3 lần ({single_err}) -> Trả về text rỗng và hoàn tất")
                    res_payload = {
                        "status": "success",
                        "audioUploadId": audio_upload_id,
                        "audio_upload_id": audio_upload_id,
                        "audioSegmentId": segment_id,
                        "audio_segment_id": segment_id,
                        "segment_id": segment_id,
                        "id": segment_id,
                        "text": "",
                        "transcript": "",
                        "error": str(single_err),
                        "language": "vi",
                        "taskId": task_id,
                        "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    }
                    task_result["success"] = True
                    task_result["payload"] = res_payload
                finally:
                    if os.path.exists(temp_file_path):
                        try:
                            os.remove(temp_file_path)
                        except Exception:
                            pass

        except Exception as e:
            print(f"[x] [RabbitMQ STT] LỖI XỬ LÝ TASK {task_id}: {e}")
            task_result["error"] = e

    # Chạy xử lý trong Thread riêng biệt để liên tục giữ Heartbeat RabbitMQ
    worker_thread = threading.Thread(target=run_worker, name=f"STTWorker-{task_id}")
    worker_thread.start()

    while worker_thread.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception as e:
            print(f"[!] [RabbitMQ STT] Ngoại lệ khi duy trì heartbeat: {e}")
            break

    worker_thread.join()

    # Xác định queue trả kết quả
    try:
        data_body = json.loads(body) if isinstance(body, (str, bytes)) else {}
    except Exception:
        data_body = {}

    target_result_queue = (
        data_body.get("sttResultQueue")
        or data_body.get("resultQueue")
        or (properties.reply_to if properties and properties.reply_to else None)
        or os.getenv("RABBITMQ_QUEUE_STT_RESULT", "stt-audio-result")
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
            print(f"[v] [RabbitMQ STT] Đã đẩy kết quả hoàn tất vào Queue '{target_result_queue}' cho Task ID: {task_id}")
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
        print(f"[x] [RabbitMQ STT] Lỗi khi gửi ACK / Result: {ack_err}")
        try:
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception:
            pass


def main():
    while True:
        try:
            print(f"[*] [RabbitMQ STT] Đang kết nối tới {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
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

            channel.queue_declare(queue=QUEUE_NAME, durable=True)
            channel.queue_declare(queue=RABBITMQ_QUEUE_STT_RESULT, durable=True)

            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_message)

            print(f"[*] [RabbitMQ STT] SẴN SÀNG!")
            print(f"    - Lắng nghe task từ Queue: '{QUEUE_NAME}'")
            print(f"    - Trả kết quả về Queue:     '{RABBITMQ_QUEUE_STT_RESULT}'")
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] [RabbitMQ STT] Mất kết nối ({e}). Tự động thử lại sau 5 giây...")
            time.sleep(5)
        except Exception as e:
            print(f"[!] [RabbitMQ STT] Lỗi ({e}). Tự động thử lại sau 5 giây...")
            time.sleep(5)


def start_worker_thread():
    t = threading.Thread(target=main, daemon=True, name="SpeechToTextRabbitMQWorker")
    t.start()
    return t


if __name__ == "__main__":
    main()
