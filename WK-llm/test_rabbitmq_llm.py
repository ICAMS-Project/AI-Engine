import os
import json
import pika
from dotenv import load_dotenv

load_dotenv()

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "100.103.219.4")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", 5672))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "123@123AbcTH")
QUEUE_NAME = os.getenv("QUEUE_NAME", "processing-transcription")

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

    # Đọc mẫu từ file sample_meeting.json
    sample_file = "sample_meeting.json"
    if os.path.exists(sample_file):
        with open(sample_file, "r", encoding="utf-8") as f:
            message_data = json.load(f)
    else:
        message_data = {
            "audioUploadId": 7,
            "fullTranscriptText": "[0.03s - 2.16s] khánh Ly: Thảo luận đề tài\n[54.54s - 55.26s] An: Thầy có ý kiến"
        }

    channel.basic_publish(
        exchange="",
        routing_key=QUEUE_NAME,
        body=json.dumps(message_data),
        properties=pika.BasicProperties(
            delivery_mode=2,
        )
    )

    print(f"[v] ĐÃ GỬI THÀNH CÔNG task mẫu vào queue '{QUEUE_NAME}':")
    print(f"[*] Audio Upload ID: {message_data.get('audioUploadId')}")
    connection.close()

if __name__ == "__main__":
    send_test_message()
