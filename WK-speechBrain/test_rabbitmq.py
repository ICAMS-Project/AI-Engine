import os
import json
import pika
from dotenv import load_dotenv

load_dotenv()

RABBITMQ_HOST = os.getenv('RABBITMQ_HOST', '192.168.1.130')
RABBITMQ_PORT = int(os.getenv('RABBITMQ_PORT', 5672))
RABBITMQ_USER = os.getenv('RABBITMQ_USER', 'guest')
RABBITMQ_PASSWORD = os.getenv('RABBITMQ_PASSWORD', 'guest')
QUEUE_NAME = os.getenv('QUEUE_NAME', 'embedding-audio')
RESULT_QUEUE_NAME = os.getenv('RESULT_QUEUE_NAME', 'embedding-audio-result')

def send_test_message():
    print(f"[*] Đang kết nối tới RabbitMQ: {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASSWORD)
    conn_params = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        port=RABBITMQ_PORT,
        credentials=credentials
    )
    
    connection = pika.BlockingConnection(conn_params)
    channel = connection.channel()
    channel.queue_declare(queue=QUEUE_NAME, durable=True)
    channel.queue_declare(queue=RESULT_QUEUE_NAME, durable=True)

    # Dữ liệu task mẫu
    message_data = {
        "profileId": "test_profile_888",
        "sample_id": "test_profile_888",
        "userId": "user_123_abc",
        "storageObjectId": "storage_456_def",
        "file_url": "https://raw.githubusercontent.com/speechbrain/speechbrain/develop/tests/samples/single-mic/example1.wav"
    }

    channel.basic_publish(
        exchange='',
        routing_key=QUEUE_NAME,
        body=json.dumps(message_data),
        properties=pika.BasicProperties(
            delivery_mode=2,  # Đảm bảo message không bị mất khi restart broker
            reply_to=RESULT_QUEUE_NAME
        )
    )

    print(f"\n[v] 1. ĐÃ BẮN TASK VÀO QUEUE '{QUEUE_NAME}':")
    print(json.dumps(message_data, indent=2))
    
    print(f"\n[*] 2. Đang đợi nhận kết quả từ Result Queue '{RESULT_QUEUE_NAME}' (tối đa 15s)...")
    
    start_time = time.time()
    result_received = False
    import time as pytime
    while pytime.time() - start_time < 15:
        method_frame, header_frame, body = channel.basic_get(queue=RESULT_QUEUE_NAME, auto_ack=True)
        if method_frame:
            result = json.loads(body)
            print(f"[v] 3. NHẬN KẾT QUẢ THÀNH CÔNG TỪ '{RESULT_QUEUE_NAME}':")
            # Cắt ngắn mảng vector embedding khi in console
            emb = result.get("embedding", [])
            print_result = dict(result)
            if isinstance(emb, list) and len(emb) > 5:
                print_result["embedding"] = f"[{emb[0]}, {emb[1]}, ..., {emb[-1]}] (Tổng {len(emb)} chiều)"
            print(json.dumps(print_result, indent=2, ensure_ascii=False))
            result_received = True
            break
        pytime.sleep(1)

    if not result_received:
        print(f"[!] Hết thời gian chờ (15s), chưa thấy kết quả trong '{RESULT_QUEUE_NAME}'.")
        
    connection.close()

if __name__ == '__main__':
    import time
    send_test_message()

