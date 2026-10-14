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
RESULT_QUEUE_NAME = os.getenv('RESULT_QUEUE_NAME', 'diarization-audio-result')

def send_test_message():
    import time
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

    TEST_REPLY_QUEUE = 'diarization-audio-test-result'
    channel.queue_declare(queue=TEST_REPLY_QUEUE, durable=True)

    # Dữ liệu task mẫu gửi qua RabbitMQ
    message_data = {
        "audioUploadId": "27a26b09-37b9-4b46-a40b-5eaa0b6e7c36",
        "task_id": "test_diarize_db_001",
        # Link file âm thanh mẫu trực tuyến (hoặc link file video từ NAS/S3)
        "file_url": "https://raw.githubusercontent.com/speechbrain/speechbrain/develop/tests/samples/single-mic/example1.wav"
    }

    channel.basic_publish(
        exchange='',
        routing_key=QUEUE_NAME,
        body=json.dumps(message_data),
        properties=pika.BasicProperties(
            delivery_mode=2,  # Lưu bền vững
            reply_to=TEST_REPLY_QUEUE
        )
    )

    print(f"\n[v] 1. ĐÃ BẮN THÀNH CÔNG VÀO QUEUE '{QUEUE_NAME}':")
    print(json.dumps(message_data, indent=2))

    print(f"\n[*] 2. Đang đợi nhận kết quả từ Result Queue '{TEST_REPLY_QUEUE}' (tối đa 90s)...")
    start_time = time.time()
    result_received = False
    while time.time() - start_time < 90:
        method_frame, header_frame, body = channel.basic_get(queue=TEST_REPLY_QUEUE, auto_ack=True)
        if method_frame:
            result = json.loads(body)
            print(f"\n[v] 3. NHẬN KẾT QUẢ THÀNH CÔNG TỪ '{TEST_REPLY_QUEUE}':")
            # In tóm tắt kết quả
            print(f"- Trạng thái: {result.get('status')}")
            print(f"- audioUploadId: {result.get('audioUploadId')}")
            print(f"- Tổng số câu (segments): {result.get('total_sentences')}")
            print(f"- Danh sách người nói: {result.get('speakers_list')}")
            print(f"- Chi tiết segments (đã lưu DB qua BACKEND_URL):")
            for s in result.get('segments', [])[:5]:
                print(f"  + [{s.get('start')}s -> {s.get('end')}s] {s.get('speaker', 'SPEAKER')} | DB ID: {s.get('id')} | objectKey: {s.get('objectKey')}")
                print(f"    URL: {s.get('url')}")
            if len(result.get('segments', [])) > 5:
                print(f"  ... và {len(result.get('segments', [])) - 5} segments khác.")
            result_received = True
            break
        time.sleep(2)

    if not result_received:
        print(f"[!] Hết thời gian chờ (90s), chưa thấy kết quả trong '{RESULT_QUEUE_NAME}'.")

    connection.close()

if __name__ == '__main__':
    send_test_message()
