import os
import json
import time
import uuid
import pika
from dotenv import load_dotenv

load_dotenv()

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "100.103.219.4")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", 5672))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "123@123AbcTH")

QUEUE_INPUT = os.getenv("RABBITMQ_QUEUE_TRA", "embedding-audio-tran")
QUEUE_OUTPUT = os.getenv("RABBITMQ_QUEUE_VOICE_RESULT", "embedding-audio-tran-result")


def test_send_and_receive():
    print(f"[*] Đang kết nối tới RabbitMQ {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASSWORD)
    conn_params = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        port=RABBITMQ_PORT,
        credentials=credentials,
        heartbeat=30
    )

    connection = pika.BlockingConnection(conn_params)
    channel = connection.channel()

    channel.queue_declare(queue=QUEUE_INPUT, durable=True)
    channel.queue_declare(queue=QUEUE_OUTPUT, durable=True)

    test_correlation_id = str(uuid.uuid4())

    # Tạo message mẫu dạng batch meeting segments
    sample_payload = {
        "taskId": f"test-task-{uuid.uuid4().hex[:6]}",
        "correlationId": test_correlation_id,
        "audioUploadId": 999,
        "meetingId": 88,
        "segments": [
            {
                "id": "seg_01",
                "audioSegmentId": 1001,
                "text": "Chào cả lớp, hôm nay chúng ta bắt đầu học bài mô hình ngôn ngữ lớn.",
                "speaker": "SPEAKER_00",
                "startTime": 0.0,
                "endTime": 3.5
            },
            {
                "id": "seg_02",
                "audioSegmentId": 1002,
                "text": "Thưa thầy, chúng em sẽ thực hành trên thư viện Sentence-Transformers đúng không ạ?",
                "speaker": "SPEAKER_01",
                "startTime": 4.0,
                "endTime": 8.2
            }
        ],
        "fullTranscriptText": "Chào cả lớp, hôm nay chúng ta bắt đầu học bài mô hình ngôn ngữ lớn. Thưa thầy, chúng em sẽ thực hành trên thư viện Sentence-Transformers đúng không ạ?"
    }

    # Gửi message vào queue input
    channel.basic_publish(
        exchange="",
        routing_key=QUEUE_INPUT,
        body=json.dumps(sample_payload, ensure_ascii=False),
        properties=pika.BasicProperties(
            delivery_mode=2,
            correlation_id=test_correlation_id,
            content_type="application/json"
        )
    )

    print(f"[v] Đã gửi message mẫu vào queue '{QUEUE_INPUT}'!")
    print(f"    - Task ID: {sample_payload['taskId']}")
    print(f"    - Correlation ID: {test_correlation_id}")
    print(f"    - Số segments: {len(sample_payload['segments'])}")
    print(f"\n[*] Đang đợi kết quả từ queue '{QUEUE_OUTPUT}' (timeout 15 giây)...")

    # Đợi nhận kết quả từ queue output
    start_wait = time.time()
    received = False

    while time.time() - start_wait < 15:
        method_frame, header_frame, body = channel.basic_get(queue=QUEUE_OUTPUT, auto_ack=True)
        if method_frame:
            res_data = json.loads(body.decode("utf-8"))
            corr_id = (header_frame.correlation_id if header_frame else None) or res_data.get("correlationId")

            if corr_id == test_correlation_id:
                print(f"\n[v] NHẬN ĐƯỢC KẾT QUẢ CHO CORRELATION ID: {corr_id}")
                print(f"    - Status: {res_data.get('status')}")
                print(f"    - Model: {res_data.get('model')}")
                print(f"    - Dimension: {res_data.get('dimension')}")
                print(f"    - Total Segments processed: {res_data.get('totalSegments')}")

                if "segments" in res_data and len(res_data["segments"]) > 0:
                    first_seg = res_data["segments"][0]
                    emb = first_seg.get("embedding", [])
                    print(f"    - Segment 1 text: \"{first_seg.get('text')}\"")
                    print(f"    - Segment 1 embedding preview (5 dims): {emb[:5]}... (Tổng {len(emb)} dims)")

                if "fullEmbedding" in res_data:
                    full_emb = res_data.get("fullEmbedding", [])
                    print(f"    - Full transcript embedding preview: {full_emb[:5]}... (Tổng {len(full_emb)} dims)")

                received = True
                break
            else:
                # Không phải của lượt test này, requeue lại hoặc bỏ qua
                print(f"[!] Bỏ qua message khác có correlation_id: {corr_id}")
        time.sleep(0.5)

    if not received:
        print(f"[!] Hết 15 giây nhưng chưa nhận được phản hồi từ '{QUEUE_OUTPUT}'. Hãy kiểm tra xem worker đã chạy chưa.")

    connection.close()


if __name__ == "__main__":
    test_send_and_receive()
