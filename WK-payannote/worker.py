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
    task_result = {"success": False, "error": None}

    def run_worker():
        nonlocal temp_file_path, task_id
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
            task_result["success"] = True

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
    # connection.sleep(1.0) sẽ gửi ping/pong đều đặn giúp không bao giờ bị rớt mạng hay BrokenPipe
    while worker_thread.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception as e:
            print(f"[!] [RabbitMQ] Ngoại lệ khi duy trì heartbeat: {e}")
            break

    # Đảm bảo thread hoàn thành
    worker_thread.join()

    # Sau khi xong, gửi ACK hoặc NACK trên chính thread quản lý connection
    try:
        if task_result["success"]:
            print(f"[v] [RabbitMQ] Gửi xác nhận hoàn tất (ACK) Task ID: {task_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            print(f"[!] [RabbitMQ] Từ chối task lỗi (NACK, requeue=False) Task ID: {task_id}")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
    except Exception as e:
        print(f"[x] [RabbitMQ] Lỗi khi gửi ACK/NACK: {e}")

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
    t = threading.Thread(target=main, daemon=True, name="PyAnnoteRabbitMQWorker")
    t.start()
    return t

if __name__ == '__main__':
    main()
