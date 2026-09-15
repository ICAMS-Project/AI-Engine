import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
import json
import time
import uuid
import threading
import pika
import requests
from dotenv import load_dotenv
from stt_utils import download_audio_from_url, transcribe_audio, send_transcript_to_backend

load_dotenv()

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "100.103.219.4")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", 5672))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "123@123AbcTH")
QUEUE_NAME = os.getenv("QUEUE_NAME", "stt-audio")

def process_message(ch, method, properties, body):
    task_id = "unknown"
    temp_file_path = None
    task_result = {"success": False, "error": None}

    def run_worker():
        nonlocal temp_file_path, task_id
        try:
            data = json.loads(body)

            # 1. Nhận diện linh hoạt trường segment_id
            segment_id = (
                data.get("audio-segment-id") or
                data.get("audio_segment_id") or
                data.get("audioSegmentId") or
                data.get("segment_id") or
                data.get("id") or
                (data.get("audioSegment", {}).get("id") if isinstance(data.get("audioSegment"), dict) else None) or
                (data.get("audioSegment", {}).get("audioSegmentId") if isinstance(data.get("audioSegment"), dict) else None)
            )
            task_id = str(segment_id or uuid.uuid4().hex[:12])

            # 2. Nhận diện link audio (từ RustFS/MinIO/S3)
            file_url = (
                (data.get("audioSegment", {}).get("url") if isinstance(data.get("audioSegment"), dict) else None) or
                data.get("audio-url") or
                data.get("file-url") or
                data.get("file_url") or
                data.get("audio_url") or
                data.get("url")
            )

            if not file_url:
                raise ValueError(f"Message không chứa 'file_url' hoặc 'url' hợp lệ: {data}")

            print(f"\n{'='*50}")
            print(f"[*] [RabbitMQ STT] Nhận Task Segment ID: {segment_id}")
            print(f"[*] File URL: {file_url}")
            print(f"{'='*50}")

            # 3. Tải file về thư mục tạm
            file_ext = os.path.splitext(file_url.split("?")[0])[1] or ".wav"
            temp_file_path = f"temp_stt_{task_id}{file_ext}"

            download_audio_from_url(file_url, temp_file_path)

            # 4. Chạy Speech-To-Text bằng Whisper
            lang = data.get("language")
            stt_result = transcribe_audio(temp_file_path, language=lang)
            text = stt_result.get("text", "").strip()

            print(f"[v] [STT Hoàn tất] ID {segment_id} -> \"{text}\"")

            # 5. Gửi kết quả về Backend NestJS
            if segment_id:
                backend_res = send_transcript_to_backend(segment_id=segment_id, text=text)
                if not backend_res.get("success"):
                    print(f"[!] Cảnh báo: Backend chưa ghi nhận được kết quả cho ID {segment_id}")

            task_result["success"] = True

        except Exception as e:
            print(f"[x] [RabbitMQ STT] LỖI XỬ LÝ TASK {task_id}: {e}")
            task_result["error"] = e
        finally:
            if temp_file_path and os.path.exists(temp_file_path):
                try:
                    os.remove(temp_file_path)
                except Exception:
                    pass

    # Chạy xử lý trong Thread riêng biệt
    worker_thread = threading.Thread(target=run_worker, name=f"STTWorker-{task_id}")
    worker_thread.start()

    # Trong khi thread đang chạy, liên tục giữ kết nối RabbitMQ và xử lý Heartbeat
    while worker_thread.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception as e:
            print(f"[!] [RabbitMQ STT] Ngoại lệ khi duy trì heartbeat: {e}")
            break

    worker_thread.join()

    # Xác nhận ACK hoặc NACK trên luồng chính
    try:
        if task_result["success"]:
            print(f"[v] [RabbitMQ STT] Gửi xác nhận hoàn tất (ACK) Task ID: {task_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            print(f"[!] [RabbitMQ STT] Từ chối task lỗi (NACK, requeue=False) Task ID: {task_id}")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
    except Exception as e:
        print(f"[x] [RabbitMQ STT] Lỗi khi gửi ACK/NACK: {e}")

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
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_message)

            print(f"[*] [RabbitMQ STT] SẴN SÀNG! Đang lắng nghe queue '{QUEUE_NAME}'...")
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
