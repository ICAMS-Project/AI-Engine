import os
import json
import time
import uuid
import threading
import pika
from dotenv import load_dotenv
from llm_utils import process_meeting_json

load_dotenv()

# Cấu hình RabbitMQ từ .env
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "100.103.219.4")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", 5672))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "123@123AbcTH")
QUEUE_NAME = os.getenv("QUEUE_NAME", "processing-transcription")

def process_message(ch, method, properties, body):
    task_id = "unknown"
    task_result = {"success": False, "error": None}

    def run_worker():
        nonlocal task_id
        try:
            raw_text = body.decode("utf-8")
            data = json.loads(raw_text)

            audio_upload_id = (
                data.get("audioUploadId") or
                data.get("audio_upload_id") or
                (data.get("audioUpload", {}).get("id") if isinstance(data.get("audioUpload"), dict) else None) or
                data.get("id")
            )
            task_id = str(audio_upload_id or uuid.uuid4().hex[:12])

            print(f"\n{'='*55}")
            print(f"[*] [RabbitMQ LLM] Nhận Task Biên Bản Cuộc Họp ID: {task_id}")
            print(f"{'='*55}")

            # Chạy quy trình phân tích LLM và đồng bộ Backend
            res = process_meeting_json(data, sync_to_backend=True)

            print(f"[v] [RabbitMQ LLM] XỬ LÝ HOÀN TẤT TASK ID: {task_id}")
            print(f"[*] Tiêu đề: {res.get('meeting_minutes', {}).get('title')}")
            print(f"[*] Số lượng Action Items: {len(res.get('action_items', []))}")
            task_result["success"] = True

        except Exception as e:
            print(f"[x] [RabbitMQ LLM] LỖI XỬ LÝ TASK {task_id}: {e}")
            task_result["error"] = e

    worker_thread = threading.Thread(target=run_worker, name=f"LLMWorker-{task_id}")
    worker_thread.start()

    # Trong khi thread AI đang chạy, duy trì kết nối RabbitMQ và heartbeat
    while worker_thread.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception as e:
            print(f"[!] [RabbitMQ LLM] Ngoại lệ khi duy trì heartbeat: {e}")
            break

    worker_thread.join()

    try:
        if task_result["success"]:
            print(f"[v] [RabbitMQ LLM] Gửi xác nhận hoàn tất (ACK) Task ID: {task_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            print(f"[!] [RabbitMQ LLM] Từ chối task lỗi (NACK, requeue=False) Task ID: {task_id}")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
    except Exception as e:
        print(f"[x] [RabbitMQ LLM] Lỗi khi gửi ACK/NACK: {e}")

def main():
    while True:
        try:
            print(f"[*] [RabbitMQ LLM] Đang kết nối tới {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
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

            print(f"[*] [RabbitMQ LLM] SẴN SÀNG! Đang lắng nghe queue '{QUEUE_NAME}'...")
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] [RabbitMQ LLM] Mất kết nối ({e}). Thử lại sau 5 giây...")
            time.sleep(5)
        except Exception as e:
            print(f"[!] [RabbitMQ LLM] Lỗi ({e}). Thử lại sau 5 giây...")
            time.sleep(5)

def start_worker_thread():
    t = threading.Thread(target=main, daemon=True, name="LLMRabbitMQWorker")
    t.start()
    return t

if __name__ == "__main__":
    main()
