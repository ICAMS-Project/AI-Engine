import os
import json
import time
import uuid
import threading
import pika
from dotenv import load_dotenv
from llm_utils import process_meeting_json

load_dotenv()

# Cấu hình RabbitMQ từ .env
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "100.103.219.4")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", 5672))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "123@123AbcTH")
QUEUE_NAME = os.getenv("QUEUE_NAME", "processing-transcription")
RABBITMQ_QUEUE_LLM_RESULT = os.getenv("RABBITMQ_QUEUE_LLM_RESULT", "processing-transcription-result")


def process_message(ch, method, properties, body):
    task_id = "unknown"
    audio_upload_id = None
    task_result = {"success": False, "error": None, "payload": None}

    def run_worker():
        nonlocal task_id, audio_upload_id
        try:
            load_dotenv(override=True)
            raw_text = body.decode("utf-8")
            data = json.loads(raw_text)

            audio_upload_id = (
                data.get("audioUploadId") or
                data.get("audio_upload_id") or
                data.get("taskId") or
                data.get("correlationId") or
                (data.get("audioUpload", {}).get("id") if isinstance(data.get("audioUpload"), dict) else None) or
                data.get("id")
            )
            meeting_id = data.get("meetingId") or data.get("meeting_id")
            correlation_id = (
                (properties.correlation_id if properties and properties.correlation_id else None)
                or data.get("correlationId")
                or data.get("taskId")
                or audio_upload_id
            )
            task_id = str(data.get("taskId") or correlation_id or audio_upload_id or uuid.uuid4().hex[:12])

            print(f"\n{'='*55}")
            print(f"[*] [RabbitMQ LLM] Nhận Task Biên Bản Cuộc Họp ID: {task_id} (Meeting: {meeting_id})")
            print(f"{'='*55}")

            # Chạy quy trình phân tích LLM (đồng bộ backend HTTP nếu có cờ notifyBackendHttp)
            notify_http = data.get("notifyBackendHttp", False) or data.get("sync_to_backend", False)
            res = process_meeting_json(data, sync_to_backend=notify_http)

            meeting_minutes = res.get("meeting_minutes", {})
            key_decisions = res.get("key_decisions", [])
            action_items = res.get("action_items", [])

            # Chuẩn hóa danh sách key_decisions (chỉ giữ 1 định dạng snake_case, không trùng lặp camelCase)
            formatted_key_decisions = []
            for item in key_decisions:
                if not isinstance(item, dict):
                    continue
                transcript_ids = (
                    item.get("transcript_ids")
                    if item.get("transcript_ids") is not None
                    else item.get("transcriptIds", [])
                )
                if not isinstance(transcript_ids, list):
                    transcript_ids = [transcript_ids] if transcript_ids is not None else []
                formatted_key_decisions.append({
                    "description": item.get("description", ""),
                    "transcript_ids": transcript_ids,
                    "decided_by": item.get("decided_by") or item.get("decidedBy", ""),
                    "status": item.get("status", "approved"),
                    "created_at": item.get("created_at") or item.get("createdAt"),
                })

            # Chuẩn hóa danh sách action_items (kèm transcript_ids, chỉ giữ 1 định dạng snake_case)
            formatted_action_items = []
            for item in action_items:
                if not isinstance(item, dict):
                    continue
                transcript_ids = (
                    item.get("transcript_ids")
                    if item.get("transcript_ids") is not None
                    else item.get("transcriptIds", [])
                )
                if not isinstance(transcript_ids, list):
                    transcript_ids = [transcript_ids] if transcript_ids is not None else []
                formatted_action_items.append({
                    "description": item.get("description", ""),
                    "transcript_ids": transcript_ids,
                    "start_time": item.get("start_time") if item.get("start_time") is not None else item.get("startTime"),
                    "deadline": item.get("deadline"),
                    "status": item.get("status", "pending"),
                    "person_responsible": item.get("person_responsible") or item.get("personResponsible", ""),
                    "created_at": item.get("created_at") or item.get("createdAt"),
                })

            result_payload = {
                "status": "success",
                "success": True,
                "audio_upload_id": audio_upload_id,
                "meeting_id": meeting_id,
                "task_id": task_id,
                "correlation_id": correlation_id,
                "title": meeting_minutes.get("title", ""),
                "participants": meeting_minutes.get("participants", ""),
                "summary": meeting_minutes.get("summary", ""),
                "conclusions": meeting_minutes.get("conclusions", ""),
                "meeting_minutes": meeting_minutes,
                "key_decisions": formatted_key_decisions,
                "action_items": formatted_action_items,
                "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }

            # Kèm các trường bổ sung từ input nếu có (loại trừ transcript thô và các key camelCase đã được chuẩn hóa sang snake_case)
            excluded_passthrough = {
                "fullTranscriptText", "full_transcript_text", "transcript", "text",
                "transcripts", "segments", "transcriptItems", "transcript_items",
                "transcriptSegments", "transcript_segments",
                "audioUploadId", "meetingId", "taskId", "correlationId",
                "meetingMinutes", "keyDecisions", "actionItems", "completedAt",
                "notifyBackendHttp", "sync_to_backend",
                "llmResultQueue", "resultQueue", "result_queue",
            }
            for k, v in data.items():
                if k not in result_payload and k not in excluded_passthrough:
                    result_payload[k] = v

            task_result["success"] = True
            task_result["payload"] = result_payload

            print(f"[v] [RabbitMQ LLM] XỬ LÝ HOÀN TẤT TASK ID: {task_id}")
            print(f"[*] Tiêu đề: {meeting_minutes.get('title')}")
            print(f"[*] Số lượng Key Decisions: {len(formatted_key_decisions)}")
            print(f"[*] Số lượng Action Items: {len(formatted_action_items)}")

        except Exception as e:
            print(f"[x] [RabbitMQ LLM] LỖI XỬ LÝ TASK {task_id}: {e}")
            task_result["error"] = e

    worker_thread = threading.Thread(target=run_worker, name=f"LLMWorker-{task_id}")
    worker_thread.start()

    # Trong khi thread AI đang chạy, duy trì kết nối RabbitMQ và heartbeat
    while worker_thread.is_alive():
        try:
            ch.connection.sleep(1.0)
        except Exception as e:
            print(f"[!] [RabbitMQ LLM] Ngoại lệ khi duy trì heartbeat: {e}")
            break

    worker_thread.join()

    # Xác định queue trả kết quả
    try:
        data_body = json.loads(body) if isinstance(body, (str, bytes)) else {}
    except Exception:
        data_body = {}

    target_result_queue = (
        data_body.get("llmResultQueue")
        or data_body.get("resultQueue")
        or data_body.get("result_queue")
        or (properties.reply_to if properties and properties.reply_to else None)
        or os.getenv("RABBITMQ_QUEUE_LLM_RESULT", "processing-transcription-result")
    )

    try:
        if task_result["success"]:
            try:
                ch.queue_declare(queue=target_result_queue, durable=True)
            except Exception:
                pass

            ch.basic_publish(
                exchange="",
                routing_key=target_result_queue,
                body=json.dumps(task_result["payload"], ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    correlation_id=properties.correlation_id if properties and properties.correlation_id else None,
                    content_type="application/json"
                )
            )
            print(f"[v] [RabbitMQ LLM] Đã đẩy kết quả vào Queue '{target_result_queue}' cho Task ID: {task_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            err_payload = {
                "status": "failed",
                "success": False,
                "audio_upload_id": audio_upload_id,
                "task_id": task_id,
                "error": str(task_result["error"]),
                "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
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
            print(f"[!] [RabbitMQ LLM] Đã đẩy thông báo lỗi vào Queue '{target_result_queue}' cho Task ID: {task_id}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
    except Exception as ack_err:
        print(f"[x] [RabbitMQ LLM] Lỗi khi gửi ACK / Result: {ack_err}")
        try:
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception:
            pass


def main():
    while True:
        try:
            print(f"[*] [RabbitMQ LLM] Đang kết nối tới {RABBITMQ_HOST}:{RABBITMQ_PORT}...")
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
            channel.queue_declare(queue=RABBITMQ_QUEUE_LLM_RESULT, durable=True)

            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=QUEUE_NAME, on_message_callback=process_message)

            print(f"[*] [RabbitMQ LLM] SẴN SÀNG!")
            print(f"    - Lắng nghe task từ Queue: '{QUEUE_NAME}'")
            print(f"    - Trả kết quả về Queue:     '{RABBITMQ_QUEUE_LLM_RESULT}'")
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            print(f"[!] [RabbitMQ LLM] Mất kết nối ({e}). Thử lại sau 5 giây...")
            time.sleep(5)
        except Exception as e:
            print(f"[!] [RabbitMQ LLM] Lỗi ({e}). Thử lại sau 5 giây...")
            time.sleep(5)


def start_worker_thread():
    t = threading.Thread(target=main, daemon=True, name="LLMRabbitMQWorker")
    t.start()
    return t


if __name__ == "__main__":
    main()
