import os
import json
import time
import uuid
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

def download_file(file_url: str, output_path: str, timeout: int = 120):
    """Tải file video/audio từ URL về máy với streaming để tránh tràn RAM"""
    print(f"[-] Đang tải file từ: {file_url}")
    with requests.get(file_url, stream=True, timeout=timeout) as res:
        res.raise_for_status()
        with open(output_path, 'wb') as f:
            for chunk in res.iter_content(chunk_size=1024 * 1024):  # 1MB chunk
                if chunk:
                    f.write(chunk)
    print(f"[v] Đã tải xong file: {output_path} ({os.path.getsize(output_path)} bytes)")

def process_message(ch, method, properties, body):
    from main import process_video_pipeline

    task_id = "unknown"
    temp_file_path = None
    try:
        data = json.loads(body)
        
        # Nhận diện linh hoạt các trường dữ liệu
        audio_upload_id = data.get("audioUploadId") or data.get("audio_upload_id") or data.get("id")
        file_url = data.get("file_url") or data.get("video_url") or data.get("url")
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

        # Chạy quy trình cắt câu và upload lên Backend
        process_video_pipeline(
            task_id=task_id,
            video_path=temp_file_path,
            audio_upload_id=int(audio_upload_id) if audio_upload_id else None
        )

        print(f"[v] [RabbitMQ] XỬ LÝ HOÀN TẤT TASK ID: {task_id}")
        ch.basic_ack(delivery_tag=method.delivery_tag)

    except Exception as e:
        print(f"[x] [RabbitMQ] LỖI XỬ LÝ TASK {task_id}: {e}")
        # Không requeue để tránh vòng lặp kẹt hàng đợi nếu file hỏng
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
    finally:
        if temp_file_path and os.path.exists(temp_file_path):
            try:
                os.remove(temp_file_path)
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
                heartbeat=60
            )

            connection = pika.BlockingConnection(conn_params)
            channel = connection.channel()

            channel.queue_declare(queue=QUEUE_NAME, durable=True)
            # Mỗi thời điểm chỉ xử lý 1 task video để tránh tràn CPU/GPU
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_message)

            print(f"[*] [RabbitMQ] SẴN SÀNG! Đang lắng nghe queue '{QUEUE_NAME}'...")
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] [RabbitMQ] Mất kết nối ({e}). Tự động thử lại sau 5 giây...")
            time.sleep(5)
        except Exception as e:
            print(f"[!] [RabbitMQ] Lỗi ({e}). Tự động thử lại sau 5 giây...")
            time.sleep(5)

def start_worker_thread():
    import threading
    t = threading.Thread(target=main, daemon=True, name="PyAnnoteRabbitMQWorker")
    t.start()
    return t

if __name__ == '__main__':
    main()
