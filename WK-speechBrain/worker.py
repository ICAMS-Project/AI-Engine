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

BACKEND_URL = os.getenv('BACKEND_URL', 'http://192.168.1.17:8080')

# 2. Cấu hình RabbitMQ
RABBITMQ_HOST = os.getenv('RABBITMQ_HOST', '192.168.1.130')
QUEUE_NAME = os.getenv('QUEUE_NAME', 'embedding-audio')
RESULT_QUEUE_NAME = os.getenv('RESULT_QUEUE_NAME', 'embedding-audio-result')
RABBITMQ_USER = os.getenv('RABBITMQ_USER', 'guest')
RABBITMQ_PASSWORD = os.getenv('RABBITMQ_PASSWORD', 'guest')
RABBITMQ_PORT = int(os.getenv('RABBITMQ_PORT', 5672))

def process_message(ch, method, properties, body):
    sample_id = "unknown"
    try:
        load_dotenv(override=True)
        data = json.loads(body)
        print(f"\n[*] Nhận task mới từ queue '{QUEUE_NAME}': {data}")

        # Trích xuất sample_id linh hoạt từ nhiều định dạng key có thể có của Backend
        sample_id = (
            data.get("sample_id")
            or data.get("id")
            or data.get("voice_sample_id")
            or data.get("voiceSampleId")
            or data.get("sampleId")
            or data.get("profileId")
            or data.get("profile_id")
        )
        
        # Trích xuất link tải âm thanh
        file_url = (
            data.get("file_url")
            or data.get("audio_url")
            or data.get("url")
            or (data.get("storageObject", {}).get("url") if isinstance(data.get("storageObject"), dict) else None)
        )
        
        print(f"[*] Đang xử lý Task ID: {sample_id}")

        # Bước 1: Tải file audio từ NAS
        print(f"[-] Đang tải file từ: {file_url}")
        audio_res = requests.get(file_url, timeout=30)
        audio_res.raise_for_status()
        
        # Bước 2: Trích xuất embedding bằng SpeechBrain
        print(f"[-] Đang trích xuất Voice Embedding...")
        embedding = None
        try:
            from speech_utils import get_embedding
            temp_file = f"temp_worker_{sample_id}.wav"
            with open(temp_file, "wb") as f:
                f.write(audio_res.content)
            try:
                embedding = get_embedding(temp_file)
            finally:
                if os.path.exists(temp_file):
                    os.remove(temp_file)
        except Exception as direct_err:
            print(f"[!] Trích xuất trực tiếp gặp lỗi ({direct_err}), fallback qua FastAPI ({WK_VOICE_URL})...")
            files = {'file': ('audio.wav', audio_res.content, 'audio/wav')}
            ai_res = requests.post(WK_VOICE_URL, files=files, timeout=60)
            ai_res.raise_for_status()
            ai_data = ai_res.json()
            embedding = ai_data.get('embedding')
            
        # Bước 3: Đẩy kết quả vào Result Queue (Message Queue Architecture)
        if embedding:
            target_result_queue = (properties.reply_to if properties and properties.reply_to else None) or os.getenv('RESULT_QUEUE_NAME', 'embedding-audio-result')
            
            result_payload = {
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
            
            # Đảm bảo queue kết quả bền vững (durable)
            ch.queue_declare(queue=target_result_queue, durable=True)
            
            # Đẩy kết quả vào RabbitMQ
            ch.basic_publish(
                exchange='',
                routing_key=target_result_queue,
                body=json.dumps(result_payload),
                properties=pika.BasicProperties(
                    delivery_mode=2,  # Persistent message
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            print(f"[v] HOÀN TẤT: Đã đẩy kết quả vào Queue '{target_result_queue}' cho ID {sample_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            raise Exception("Không trích xuất được embedding từ âm thanh.")

    except Exception as e:
        err_res = getattr(e, 'response', None)
        detail = err_res.text if err_res is not None else ""
        print(f"[x] LỖI XỬ LÝ TASK {sample_id}: {e} {detail}")
        
        # Báo cáo trạng thái thất bại vào Result Queue để Backend biết
        try:
            target_result_queue = (properties.reply_to if properties and properties.reply_to else None) or os.getenv('RESULT_QUEUE_NAME', 'embedding-audio-result')
            error_payload = {
                "status": "failed",
                "profileId": sample_id,
                "profile_id": sample_id,
                "sample_id": sample_id,
                "id": sample_id,
                "error": str(e),
                "sampleStatus": "failed",
                "failedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
            ch.queue_declare(queue=target_result_queue, durable=True)
            ch.basic_publish(
                exchange='',
                routing_key=target_result_queue,
                body=json.dumps(error_payload),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            print(f"[-] Đã gửi báo lỗi vào Queue '{target_result_queue}' cho ID {sample_id}")
        except Exception as pub_err:
            print(f"[!] Lỗi khi gửi error payload vào result queue: {pub_err}")

        # Xác nhận để tránh nghẽn hàng đợi vì kết quả đã được gửi về result queue
        ch.basic_ack(delivery_tag=method.delivery_tag)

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
            
            # Khai báo cả Task Queue (in) và Result Queue (out)
            channel.queue_declare(queue=QUEUE_NAME, durable=True)
            channel.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)
            
            # Chỉ nhận 1 task tại 1 thời điểm, đảm bảo không bị quá tải
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_message)
            
            print(f"[*] SẴN SÀNG! Đang nghe queue '{QUEUE_NAME}', kết quả trả về '{RESULT_QUEUE_NAME}'...")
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

