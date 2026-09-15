import os
import json
import time
import pika
import requests
from dotenv import load_dotenv

# 0. Nạp toàn bộ cấu hình từ file .env
load_dotenv()

# 1. Cấu hình URL gọi AI (Logic xử lý URL linh hoạt)
BASE_AI_URL = os.getenv('WK_VOICE_URL', 'http://127.0.0.1')
PORT = os.getenv('PORT', '8000')

# Kiểm tra xem BASE_AI_URL đã có port chưa
if ":" not in BASE_AI_URL.replace("http://", "").replace("https://", ""):
    WK_VOICE_URL = f"{BASE_AI_URL}:{PORT}/extract-embedding"
else:
    WK_VOICE_URL = f"{BASE_AI_URL}/extract-embedding"

BACKEND_URL = os.getenv('BACKEND_URL', 'http://192.168.1.17:8080')

# 2. Cấu hình RabbitMQ
RABBITMQ_HOST = os.getenv('RABBITMQ_HOST', '192.168.1.130')
QUEUE_NAME = os.getenv('QUEUE_NAME', 'embedding-audio')
RABBITMQ_USER = os.getenv('RABBITMQ_USER', 'guest')
RABBITMQ_PASSWORD = os.getenv('RABBITMQ_PASSWORD', 'guest')
RABBITMQ_PORT = int(os.getenv('RABBITMQ_PORT', 5672))

def process_message(ch, method, properties, body):
    sample_id = "unknown"
    try:
        data = json.loads(body)
        sample_id = data.get("sample_id")
        file_url = data.get("file_url")
        
        print(f"\n[*] Đang xử lý Task ID: {sample_id}")

        # Bước 1: Tải file audio từ NAS
        print(f"[-] Đang tải file từ: {file_url}")
        audio_res = requests.get(file_url, timeout=30)
        audio_res.raise_for_status()
        
        # Bước 2: Gọi sang FastAPI (AI)
        print(f"[-] Đang gọi AI tại: {WK_VOICE_URL}")
        files = {'file': ('audio.wav', audio_res.content, 'audio/wav')}
        ai_res = requests.post(WK_VOICE_URL, files=files, timeout=60)
        ai_res.raise_for_status()
            
        ai_data = ai_res.json()
        
        # Bước 3: Nếu AI xử lý thành công, báo cáo về NestJS
        if ai_data.get('status') == 'success':
            backend_voice_sample = os.getenv('BACKEND_URL_VOICE_SAMPLE')
            if backend_voice_sample and "{sample_id}" in backend_voice_sample:
                patch_url = backend_voice_sample.format(sample_id=sample_id)
            elif backend_voice_sample:
                patch_url = f"{backend_voice_sample.rstrip('/')}/{sample_id}/embedding"
            else:
                patch_url = f"{BACKEND_URL}/voice-samples/{sample_id}/embedding"
            print(f"[-] Gửi kết quả về: {patch_url}")
            
            nest_res = requests.patch(patch_url, json={"embedding": ai_data['embedding']}, timeout=15)
            nest_res.raise_for_status()

            print(f"[v] HOÀN TẤT: ID {sample_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            raise Exception(f"AI trả về lỗi logic: {ai_data}")

    except Exception as e:
        print(f"[x] LỖI XỬ LÝ TASK {sample_id}: {e}")
        # Không requeue để tránh kẹt hàng đợi nếu file hỏng
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

def main():
    while True:
        try:
            print(f"[*] Kết nối RabbitMQ tại {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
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
            # Chỉ nhận 1 task tại 1 thời điểm, đảm bảo không bị quá tải
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_message)
            
            print(f"[*] SẴN SÀNG! Đang nghe queue '{QUEUE_NAME}'...")
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] Mất kết nối RabbitMQ ({e}). Thử lại sau 5 giây...")
            time.sleep(5)
        except Exception as e:
            print(f"[!] Lỗi không xác định: {e}. Thử lại sau 5 giây...")
            time.sleep(5)

def start_worker_thread():
    import threading
    t = threading.Thread(target=main, daemon=True, name="RabbitMQWorker")
    t.start()
    return t

if __name__ == '__main__':
    main()

