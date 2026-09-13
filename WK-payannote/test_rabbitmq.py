import os
import json
import pika
from dotenv import load_dotenv

load_dotenv()

RABBITMQ_HOST = os.getenv('RABBITMQ_HOST', '100.103.219.4')
RABBITMQ_PORT = int(os.getenv('RABBITMQ_PORT', 5672))
RABBITMQ_USER = os.getenv('RABBITMQ_USER', 'admin')
RABBITMQ_PASSWORD = os.getenv('RABBITMQ_PASSWORD', '123@123AbcTH')
QUEUE_NAME = os.getenv('QUEUE_NAME', 'diarization-audio')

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

    # Dữ liệu task mẫu gửi qua RabbitMQ
    message_data = {
        "audioUploadId": 6,
        # Link file âm thanh mẫu trực tuyến (hoặc link file video từ NAS/S3)
        "file_url": "https://raw.githubusercontent.com/speechbrain/speechbrain/develop/tests/samples/single-mic/example1.wav"
    }

    channel.basic_publish(
        exchange='',
        routing_key=QUEUE_NAME,
        body=json.dumps(message_data),
        properties=pika.BasicProperties(
            delivery_mode=2,  # Lưu bền vững
        )
    )

    print(f"\n[v] ĐÃ BẮN THÀNH CÔNG VÀO QUEUE '{QUEUE_NAME}':")
    print(json.dumps(message_data, indent=2))
    connection.close()

if __name__ == '__main__':
    send_test_message()
