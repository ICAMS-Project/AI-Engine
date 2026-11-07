import os
import sys
import json
import time
import uuid
import threading
import pika
from dotenv import load_dotenv
from embedding_utils import process_transcript_payload, load_embedding_model

load_dotenv()

# Cấu hình RabbitMQ từ .env
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "100.103.219.4")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", 5672))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "123@123AbcTH")

# Tên Queue theo yêu cầu
QUEUE_INPUT = os.getenv("RABBITMQ_QUEUE_TRA", "embedding-audio-tran")
QUEUE_OUTPUT = os.getenv("RABBITMQ_QUEUE_VOICE_RESULT", "embedding-audio-tran-result")


def process_message(ch, method, properties, body):
    """Callback xử lý message từ Queue RABBITMQ_QUEUE_TRA (embedding-audio-tran)"""
    task_id = "unknown"
    audio_upload_id = None
    start_time = time.time()
    task_result = {"success": False, "error": None, "payload": None}

    def run_worker():
        nonlocal task_id, audio_upload_id
        try:
            load_dotenv(override=True)
            raw_text = body.decode("utf-8")
            data = json.loads(raw_text)

            audio_upload_id = (
                data.get("audioUploadId")
                or data.get("audio_upload_id")
                or data.get("taskId")
                or data.get("correlationId")
                or (data.get("audioSegment", {}).get("audioUploadId") if isinstance(data.get("audioSegment"), dict) else None)
                or data.get("id")
            )
            meeting_id = data.get("meetingId") or data.get("meeting_id")
            correlation_id = (
                (properties.correlation_id if properties and properties.correlation_id else None)
                or data.get("correlationId")
                or data.get("taskId")
                or audio_upload_id
            )
            task_id = str(data.get("taskId") or correlation_id or audio_upload_id or uuid.uuid4().hex[:12])

            now_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())

            # -------------------------------------------------------------
            # 1. LOG LÚC NHẬN TASK
            # -------------------------------------------------------------
            print(f"\n{'='*70}", flush=True)
            print(f"📥 [RabbitMQ TranEmbedding] [{now_str}] NHẬN TASK MỚI TỪ QUEUE: '{QUEUE_INPUT}'", flush=True)
            print(f"    - Task ID:        {task_id}", flush=True)
            print(f"    - Correlation ID: {correlation_id}", flush=True)
            if audio_upload_id:
                print(f"    - Upload ID:      {audio_upload_id}", flush=True)
            if meeting_id:
                print(f"    - Meeting ID:     {meeting_id}", flush=True)

            # Nhận diện loại payload
            segments_list = data.get("segments") or data.get("results")
            texts_list = data.get("texts") or data.get("sentences")
            single_text = (
                data.get("text")
                or data.get("transcript")
                or data.get("transcriptText")
                or data.get("transcript_text")
                or ""
            )

            if isinstance(segments_list, list) and len(segments_list) > 0:
                print(f"    - Loại Task:      Batch Segments ({len(segments_list)} segments)", flush=True)
            elif isinstance(texts_list, list) and len(texts_list) > 0:
                print(f"    - Loại Task:      Danh sách text ({len(texts_list)} câu)", flush=True)
            else:
                txt_preview = (single_text[:70] + "...") if len(single_text) > 70 else (single_text or "[Empty]")
                print(f"    - Loại Task:      Single Segment / Text đơn", flush=True)
                print(f"    - Nội dung mẫu:   \"{txt_preview}\"", flush=True)

            print(f"[*] [RabbitMQ TranEmbedding] Đang tính toán vector embedding...", flush=True)

            # Tiến hành tạo embedding từ dữ liệu transcript
            result_payload = process_transcript_payload(data)

            # Đồng bộ correlationId và taskId
            result_payload["taskId"] = task_id
            result_payload["correlationId"] = correlation_id

            task_result["success"] = True
            task_result["payload"] = result_payload

            # -------------------------------------------------------------
            # 2. LOG LÀM XONG TASK
            # -------------------------------------------------------------
            elapsed = time.time() - start_time
            dim = result_payload.get("dimension")
            total_seg = result_payload.get("totalSegments")
            model_used = result_payload.get("model", "Unknown")

            print(f"\n⚙️  [RabbitMQ TranEmbedding] LÀM XONG TÍNH TOÁN EMBEDDING (Thời gian: {elapsed:.2f}s)", flush=True)
            print(f"    - Mô hình:        {model_used} (Vector dim: {dim})", flush=True)
            if total_seg:
                print(f"    - Tổng segments:  {total_seg} segments đã tạo vector thành công", flush=True)
            if "fullEmbedding" in result_payload:
                print(f"    - Full Text:      Đã tính fullEmbedding cho toàn bộ transcript ({dim} chiều)", flush=True)

        except Exception as e:
            print(f"\n❌ [RabbitMQ TranEmbedding] LỖI XỬ LÝ TASK {task_id}: {e}", flush=True)
            task_result["error"] = e

    worker_thread = threading.Thread(target=run_worker, name=f"TranEmbeddingWorker-{task_id}")
    worker_thread.start()

    # Duy trì kết nối RabbitMQ và heartbeat trong khi model đang tính toán
    while worker_thread.is_alive():
        try:
            ch.connection.sleep(0.5)
        except Exception as e:
            print(f"[!] [RabbitMQ TranEmbedding] Ngoại lệ khi duy trì heartbeat: {e}", flush=True)
            break

    worker_thread.join()

    # Xác định queue trả kết quả
    try:
        data_body = json.loads(body) if isinstance(body, (str, bytes)) else {}
    except Exception:
        data_body = {}

    target_result_queue = (
        data_body.get("resultQueue")
        or data_body.get("result_queue")
        or (properties.reply_to if properties and properties.reply_to else None)
        or QUEUE_OUTPUT
    )

    # -------------------------------------------------------------
    # 3. LOG LÚC TRẢ TASK VỀ VÀ ACK
    # -------------------------------------------------------------
    try:
        if task_result["success"]:
            try:
                ch.queue_declare(queue=target_result_queue, durable=True)
            except Exception:
                pass

            payload_bytes = json.dumps(task_result["payload"], ensure_ascii=False).encode("utf-8")
            payload_size_kb = len(payload_bytes) / 1024.0

            ch.basic_publish(
                exchange="",
                routing_key=target_result_queue,
                body=payload_bytes,
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            ch.basic_ack(delivery_tag=method.delivery_tag)

            total_elapsed = time.time() - start_time
            print(f"📤 [RabbitMQ TranEmbedding] ĐÃ TRẢ KẾT QUẢ VỀ QUEUE '{target_result_queue}'", flush=True)
            print(f"    - Task ID:        {task_id}", flush=True)
            print(f"    - Kích thước gửi: {payload_size_kb:.2f} KB", flush=True)
            print(f"    - Tổng thời gian: {total_elapsed:.2f}s", flush=True)
            print(f"    - Trạng thái:     [✓] THÀNH CÔNG (ACK message xong, sẵn sàng nhận task tiếp)", flush=True)
            print(f"{'='*70}\n", flush=True)

        else:
            err_payload = {
                "status": "failed",
                "success": False,
                "audioUploadId": audio_upload_id,
                "audio_upload_id": audio_upload_id,
                "taskId": task_id,
                "task_id": task_id,
                "error": str(task_result["error"]),
                "failedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
            try:
                ch.queue_declare(queue=target_result_queue, durable=True)
            except Exception:
                pass

            ch.basic_publish(
                exchange="",
                routing_key=target_result_queue,
                body=json.dumps(err_payload, ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            ch.basic_ack(delivery_tag=method.delivery_tag)
            print(f"📤 [RabbitMQ TranEmbedding] ĐÃ GỬI THÔNG BÁO LỖI VỀ QUEUE '{target_result_queue}' cho Task ID: {task_id}", flush=True)
            print(f"{'='*70}\n", flush=True)

    except Exception as ack_err:
        print(f"[x] [RabbitMQ TranEmbedding] Lỗi khi gửi ACK/Result: {ack_err}", flush=True)
        try:
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception:
            pass


def main():
    # Đảm bảo flush output tức thì ra terminal/pm2
    sys.stdout.reconfigure(line_buffering=True)

    # Khởi động trước model khi nạp worker
    try:
        load_embedding_model()
    except Exception as e:
        print(f"[!] Cảnh báo nạp trước model: {e}", flush=True)

    while True:
        try:
            print(f"[*] [RabbitMQ TranEmbedding] Đang kết nối tới {RABBITMQ_HOST}:{RABBITMQ_PORT}...", flush=True)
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

            channel.queue_declare(queue=QUEUE_INPUT, durable=True)
            channel.queue_declare(queue=QUEUE_OUTPUT, durable=True)

            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_INPUT, on_message_callback=process_message)

            print(f"[*] [RabbitMQ TranEmbedding] SẴN SÀNG LẮNG NGHE!", flush=True)
            print(f"    - Input Queue  (RABBITMQ_QUEUE_TRA):          '{QUEUE_INPUT}'", flush=True)
            print(f"    - Output Queue (RABBITMQ_QUEUE_VOICE_RESULT): '{QUEUE_OUTPUT}'", flush=True)
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] [RabbitMQ TranEmbedding] Mất kết nối ({e}). Thử lại sau 5 giây...", flush=True)
            time.sleep(5)
        except Exception as e:
            print(f"[!] [RabbitMQ TranEmbedding] Lỗi ({e}). Thử lại sau 5 giây...", flush=True)
            time.sleep(5)


def start_worker_thread():
    t = threading.Thread(target=main, daemon=True, name="TranEmbeddingRabbitMQWorker")
    t.start()
    return t


if __name__ == "__main__":
    main()
