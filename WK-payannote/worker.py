import os
import json
import time
import uuid
import threading
import pika
import requests
from dotenv import load_dotenv

load_dotenv()

# Cấu hình RabbitMQ
RABBITMQ_HOST = os.getenv('RABBITMQ_HOST', '100.103.219.4')
RABBITMQ_PORT = int(os.getenv('RABBITMQ_PORT', 5672))
RABBITMQ_USER = os.getenv('RABBITMQ_USER', 'admin')
RABBITMQ_PASSWORD = os.getenv('RABBITMQ_PASSWORD', '123@123AbcTH')
QUEUE_NAME = os.getenv('QUEUE_NAME', 'diarization-audio')
RESULT_QUEUE_NAME = os.getenv('RESULT_QUEUE_NAME', 'diarization-audio-result')

def download_file(file_url: str, output_path: str, timeout: int = 60, max_retries: int = 3):
    """Tải file video/audio từ URL về máy với streaming và tự động thử lại tối đa 3 lần"""
    import time
    last_err = None
    for attempt in range(1, max_retries + 1):
        try:
            print(f"[-] Đang tải file (lần {attempt}/{max_retries}): {file_url}")
            with requests.get(file_url, stream=True, timeout=timeout) as res:
                res.raise_for_status()
                with open(output_path, 'wb') as f:
                    for chunk in res.iter_content(chunk_size=1024 * 1024):  # 1MB chunk
                        if chunk:
                            f.write(chunk)
            if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                print(f"[v] Đã tải xong file: {output_path} ({os.path.getsize(output_path)} bytes)")
                return True
            else:
                raise ValueError("File tải về bị rỗng.")
        except Exception as e:
            last_err = e
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except Exception:
                    pass
            if attempt < max_retries:
                print(f"[!] Lỗi tải file lần {attempt}/{max_retries} ({e}). Thử lại sau 2 giây...")
                time.sleep(2)
            else:
                print(f"[x] Tải file thất bại sau {max_retries} lần thử: {e}")
    raise last_err

def process_message(ch, method, properties, body):
    from main import process_video_pipeline

    task_id = "unknown"
    audio_upload_id = None
    file_url = None
    data = {}
    temp_file_path = None
    task_result = {"success": False, "error": None, "result": None}

    def run_worker():
        nonlocal temp_file_path, task_id, audio_upload_id, file_url, data
        try:
            load_dotenv(override=True)
            data = json.loads(body)
            print(f"\n[*] [RabbitMQ] Nhận task mới từ queue '{QUEUE_NAME}': {data}")
            
            # Nhận diện linh hoạt các trường dữ liệu
            audio_upload_id = (
                data.get("audioUploadId") 
                or data.get("audio_upload_id") 
                or data.get("id")
                or data.get("uploadId")
            )
            file_url = data.get("file_url") or data.get("video_url") or data.get("url") or data.get("fileUrl")
            task_id = str(audio_upload_id or data.get("task_id") or uuid.uuid4().hex[:12])

            if not file_url:
                raise ValueError(f"Message không chứa 'file_url' hợp lệ: {data}")

            print(f"\n{'='*50}")
            print(f"[*] [RabbitMQ] Nhận được Task ID / audioUploadId: {audio_upload_id}")
            print(f"[*] File URL: {file_url}")
            print(f"{'='*50}")

            # Tải file về thư mục tạm
            file_ext = os.path.splitext(file_url.split("?")[0])[1] or ".mp4"
            temp_file_path = f"temp_mq_{task_id}{file_ext}"
            
            download_file(file_url, temp_file_path)

            # Trích xuất cấu hình độ dài tối thiểu nếu client có chỉ định (hoặc dùng mặc định MIN_SEGMENT_DURATION từ .env)
            min_duration = None
            if isinstance(data, dict):
                raw_min = data.get("min_segment_duration") or data.get("min_duration") or data.get("minDuration")
                if raw_min is not None:
                    try:
                        min_duration = float(raw_min)
                    except (ValueError, TypeError):
                        pass

            # Chạy quy trình cắt câu, gọi BACKEND_URL lưu về DB và nhận kết quả diarization
            upload_to_api = data.get("upload_to_api", False)
            diarize_result = process_video_pipeline(
                task_id=task_id,
                video_path=temp_file_path,
                audio_upload_id=audio_upload_id,
                upload_to_api=upload_to_api,
                min_duration=min_duration
            )


            print(f"[v] [RabbitMQ] XỬ LÝ HOÀN TẤT TASK ID: {task_id}")
            task_result["success"] = True
            task_result["result"] = diarize_result

        except Exception as e:
            print(f"[x] [RabbitMQ] LỖI XỬ LÝ TASK {task_id}: {e}")
            task_result["error"] = e
        finally:
            if temp_file_path and os.path.exists(temp_file_path):
                try:
                    os.remove(temp_file_path)
                except Exception:
                    pass

    # Chạy tác vụ xử lý video/AI trong Thread riêng biệt
    worker_thread = threading.Thread(target=run_worker, name=f"Worker-{task_id}")
    worker_thread.start()

    # Trong lúc thread AI đang tính toán, liên tục duy trì Heartbeat và bắt sự kiện RabbitMQ
    while worker_thread.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception as e:
            print(f"[!] [RabbitMQ] Ngoại lệ khi duy trì heartbeat: {e}")
            break

    # Đảm bảo thread hoàn thành
    worker_thread.join()

    # Sau khi xử lý xong, đẩy kết quả vào Result Queue (Message Queue Architecture)
    target_result_queue = (
        (properties.reply_to if properties and properties.reply_to else None) 
        or os.getenv('RESULT_QUEUE_NAME', 'diarization-audio-result')
    )

    try:
        if task_result["success"]:
            diarize_result = task_result["result"] or {}
            
            # Chuẩn bị payload kết quả gửi về Result Queue cho Backend
            result_payload = {
                "status": "success",
                "audioUploadId": int(audio_upload_id) if str(audio_upload_id).isdigit() else audio_upload_id,
                "audio_upload_id": int(audio_upload_id) if str(audio_upload_id).isdigit() else audio_upload_id,
                "id": int(audio_upload_id) if str(audio_upload_id).isdigit() else audio_upload_id,
                "task_id": task_id,
                "file_url": file_url,
                "total_speakers": diarize_result.get("total_speakers"),
                "speakers_list": diarize_result.get("speakers_list"),
                "total_sentences": diarize_result.get("total_sentences"),
                "total_audio_duration_seconds": diarize_result.get("total_audio_duration_seconds"),
                "segments": diarize_result.get("segments", []),
                "data": diarize_result,
                "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }

            # Kèm các trường bổ sung từ input message nếu có
            if isinstance(data, dict):
                for k, v in data.items():
                    if k not in result_payload and k not in ["file_url", "video_url", "url", "fileUrl"]:
                        result_payload[k] = v

            # Đảm bảo queue kết quả tồn tại nếu là queue mặc định
            if target_result_queue == RESULT_QUEUE_NAME:
                try:
                    ch.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)
                except Exception:
                    pass

            ch.basic_publish(
                exchange='',
                routing_key=target_result_queue,
                body=json.dumps(result_payload, ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,  # Persistent message
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            total_segs = len(diarize_result.get("segments", []))
            print(f"[v] [RabbitMQ] Đã đẩy kết quả ({total_segs} segments) vào Queue '{target_result_queue}' cho Task ID: {task_id}")
            print(f"[v] [RabbitMQ] Gửi xác nhận hoàn tất (ACK) Task ID: {task_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            # Gửi thông báo thất bại vào Result Queue để Backend biết
            try:
                error_payload = {
                    "status": "failed",
                    "audioUploadId": audio_upload_id,
                    "audio_upload_id": audio_upload_id,
                    "task_id": task_id,
                    "id": audio_upload_id,
                    "error": str(task_result["error"]),
                    "failedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                }
                if target_result_queue == RESULT_QUEUE_NAME:
                    try:
                        ch.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)
                    except Exception:
                        pass

                ch.basic_publish(
                    exchange='',
                    routing_key=target_result_queue,
                    body=json.dumps(error_payload, ensure_ascii=False),
                    properties=pika.BasicProperties(
                        delivery_mode=2,
                        correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                        content_type="application/json"
                    )
                )
                print(f"[-] [RabbitMQ] Đã gửi báo lỗi vào Queue '{target_result_queue}' cho Task ID: {task_id}")
            except Exception as pub_err:
                print(f"[!] [RabbitMQ] Lỗi khi gửi error payload vào result queue: {pub_err}")

            # Đã ghi nhận lỗi về result queue nên ACK để tránh nghẽn hàng đợi
            ch.basic_ack(delivery_tag=method.delivery_tag)

    except Exception as e:
        print(f"[x] [RabbitMQ] Lỗi khi gửi kết quả / ACK: {e}")
        try:
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception:
            pass

def main():
    while True:
        try:
            print(f"[*] [RabbitMQ] Đang kết nối tới {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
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

            # Khai báo cả Task Queue (in) và Result Queue (out)
            channel.queue_declare(queue=QUEUE_NAME, durable=True)
            channel.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)

            # Mỗi thời điểm chỉ xử lý 1 task video để tránh tràn CPU/GPU
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_message)

            print(f"[*] [RabbitMQ] SẴN SÀNG! Đang lắng nghe queue '{QUEUE_NAME}', kết quả trả về '{RESULT_QUEUE_NAME}'...")
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] [RabbitMQ] Mất kết nối ({e}). Tự động thử lại sau 5 giây...")
            time.sleep(5)
        except Exception as e:
            print(f"[!] [RabbitMQ] Lỗi ({e}). Tự động thử lại sau 5 giây...")
            time.sleep(5)

def start_worker_thread():
    t = threading.Thread(target=main, daemon=True, name="PyAnnoteRabbitMQWorker")
    t.start()
    return t

if __name__ == '__main__':
    main()
