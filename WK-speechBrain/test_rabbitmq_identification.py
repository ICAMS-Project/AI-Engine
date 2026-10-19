import os
import json
import time
import pika
from dotenv import load_dotenv

load_dotenv()

RABBITMQ_HOST = os.getenv('RABBITMQ_HOST', '100.103.219.4')
RABBITMQ_PORT = int(os.getenv('RABBITMQ_PORT', 5672))
RABBITMQ_USER = os.getenv('RABBITMQ_USER', 'admin')
RABBITMQ_PASSWORD = os.getenv('RABBITMQ_PASSWORD', '123@123AbcTH')

QUEUE_NAME_IDENTIFICATION = os.getenv('QUEUE_NAME_IDENTIFICATION', 'Identification')
RESULT_QUEUE_NAME_IDENTIFICATION = os.getenv('RESULT_QUEUE_NAME_Identification', 'Identification-result')

def send_test_identification():
    print(f"[*] Đang kết nối tới RabbitMQ: {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASSWORD)
    conn_params = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        port=RABBITMQ_PORT,
        credentials=credentials
    )
    
    connection = pika.BlockingConnection(conn_params)
    channel = connection.channel()
    channel.queue_declare(queue=QUEUE_NAME_IDENTIFICATION, durable=True)
    channel.queue_declare(queue=RESULT_QUEUE_NAME_IDENTIFICATION, durable=True)

    # Dữ liệu task mẫu Identification
    test_task = {
        "audioUploadId": "test_upload_999",
        "audioSegmentId": "seg_001",
        "file_url": "https://raw.githubusercontent.com/speechbrain/speechbrain/develop/tests/samples/single-mic/example1.wav",
        "threshold": 0.25,
        "speakers": [
            {
                "speakerId": 1,
                "speaker": {
                    "id": 1,
                    "fullName": "Nguyễn Văn A",
                    "voiceSamples": [
                        {
                            "id": 101,
                            # 192-dim dummy vector for testing
                            "embedding": [0.05] * 192
                        }
                    ]
                }
            }
        ]
    }

    channel.basic_publish(
        exchange='',
        routing_key=QUEUE_NAME_IDENTIFICATION,
        body=json.dumps(test_task),
        properties=pika.BasicProperties(
            delivery_mode=2,
            reply_to=RESULT_QUEUE_NAME_IDENTIFICATION
        )
    )

    print(f"\n[v] 1. ĐÃ BẮN TASK VÀO QUEUE '{QUEUE_NAME_IDENTIFICATION}':")
    print(json.dumps(test_task, indent=2, ensure_ascii=False))

    print(f"\n[*] 2. Đợi nhận kết quả từ '{RESULT_QUEUE_NAME_IDENTIFICATION}' (tối đa 20s)...")
    start_time = time.time()
    received = False
    while time.time() - start_time < 20:
        method_frame, header_frame, body = channel.basic_get(queue=RESULT_QUEUE_NAME_IDENTIFICATION, auto_ack=True)
        if method_frame:
            result = json.loads(body)
            print(f"\n[v] 3. NHẬN KẾT QUẢ THÀNH CÔNG TỪ '{RESULT_QUEUE_NAME_IDENTIFICATION}':")
            print(json.dumps(result, indent=2, ensure_ascii=False))
            received = True
            break
        time.sleep(1)

    if not received:
        print(f"[!] Hết thời gian chờ, chưa thấy message mới (hoặc Backend consumer đã tiêu thụ trước).")

    connection.close()

if __name__ == '__main__':
    send_test_identification()
