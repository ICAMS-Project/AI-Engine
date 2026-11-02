import os
import time
import requests
from dotenv import load_dotenv

from urllib.parse import urlparse

load_dotenv()

raw_backend_url = os.getenv("BACKEND_URL", "").rstrip("/")
parsed_url = urlparse(raw_backend_url)
# Lấy base server (http://host:port)
BACKEND_BASE = f"{parsed_url.scheme}://{parsed_url.netloc}" if (parsed_url and parsed_url.netloc) else raw_backend_url
PROGRESS_ENDPOINT_TEMPLATE = os.getenv("PROGRESS_ENDPOINT", None)
HTTP_METHOD = os.getenv("PROGRESS_HTTP_METHOD", "POST").upper()

class ProgressNotifier:
    """
    Module chuyên trách việc gửi thông báo tiến độ và upload file segment về Backend NestJS.
    """

    @staticmethod
    def notify(task_id: str, status: str, progress: int, stage: str, message: str, data: dict = None):
        """
        In tiến độ ra console và chỉ gửi HTTP nếu có biến PROGRESS_ENDPOINT trong .env.
        """
        # Luôn in log tiến độ ra console
        print(f"[*] [Task: {task_id}] [{progress}%] [{stage}] -> {message}")

        # Nếu không cấu hình endpoint nhận tiến độ riêng, không gọi HTTP để tránh lỗi 404
        if not PROGRESS_ENDPOINT_TEMPLATE:
            return True

        endpoint = PROGRESS_ENDPOINT_TEMPLATE.format(task_id=task_id)
        if not endpoint.startswith("/"):
            endpoint = "/" + endpoint
        target_url = f"{BACKEND_BASE}{endpoint}"

        payload = {
            "task_id": task_id,
            "status": status,
            "progress": max(0, min(100, progress)),
            "stage": stage,
            "message": message,
            "data": data,
            "updated_at": int(time.time())
        }

        try:
            headers = {"Content-Type": "application/json"}
            if HTTP_METHOD == "POST":
                res = requests.post(target_url, json=payload, headers=headers, timeout=10)
            else:
                res = requests.patch(target_url, json=payload, headers=headers, timeout=10)
            
            if res.status_code >= 400:
                print(f"[!] Backend trả về status {res.status_code} khi nhận tiến độ Task {task_id}: {res.text}")
            return True
        except requests.exceptions.RequestException as e:
            print(f"[!] Không thể gửi tiến độ về Backend ({target_url}): {e}")
            return False


    @staticmethod
    def upload_audio_segments(audio_upload_id: int, segments_list: list, batch_size: int = 25):
        """
        Gửi TOÀN BỘ các file segments đã cắt về BACKEND_URL trong .env (/audio-segments/upload-segments):
        - Nhận danh sách các segments: [{'file_path': str, 'start_time': float, 'end_time': float, 'confidence_score': float}]
        - Upload theo mảng files (multipart/form-data)
        - Tự động cập nhật startTime, endTime cho từng segment trên Backend
        """
        load_dotenv(override=True)
        current_backend_url = os.getenv("BACKEND_URL", "").rstrip("/")
        if not current_backend_url:
            print("[-] Không cấu hình BACKEND_URL, bỏ qua bước upload batch HTTP.")
            return True
        parsed = urlparse(current_backend_url)
        backend_base = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else current_backend_url

        possible_urls = []
        if "/audio-segments/upload-segments" in current_backend_url:
            possible_urls.append(current_backend_url)
        elif "/audio-segments/upload-segment" in current_backend_url:
            possible_urls.append(current_backend_url.replace("/upload-segment", "/upload-segments"))
            possible_urls.append(current_backend_url)
        else:
            possible_urls.append(f"{backend_base}/audio-segments/upload-segments")

        possible_urls.extend([
            f"{backend_base}/audio-segments/upload-segments",
            f"{backend_base}/api/audio-segments/upload-segments"
        ])
        unique_urls = list(dict.fromkeys(possible_urls))

        total_files = len(segments_list)
        if total_files == 0:
            print("[!] Không có segment nào để upload.")
            return True

        print(f"\n[-] [UPLOAD BATCH] Bắt đầu upload toàn bộ {total_files} file segments về BACKEND_URL...")

        # Chia theo batch để tránh tràn RAM hoặc vượt quá giới hạn request body
        for i in range(0, total_files, batch_size):
            batch = segments_list[i : i + batch_size]
            batch_num = (i // batch_size) + 1
            total_batches = (total_files + batch_size - 1) // batch_size
            print(f"[-] Đang upload Batch {batch_num}/{total_batches} ({len(batch)} files)...")

            uploaded_success = False
            for target_url in unique_urls:
                file_handles = []
                try:
                    files_payload = []
                    for item in batch:
                        f_handle = open(item["file_path"], "rb")
                        file_handles.append(f_handle)
                        files_payload.append(
                            ("files", (os.path.basename(item["file_path"]), f_handle, "audio/wav"))
                        )

                    data_payload = {
                        "audioUploadId": str(audio_upload_id)
                    }

                    res = requests.post(target_url, data=data_payload, files=files_payload, timeout=60)
                    if res.status_code in [200, 201]:
                        print(f"[v] Đã lưu thành công {len(batch)} segments vào Backend qua {target_url}!")
                        uploaded_success = True

                        # Cập nhật chính xác startTime và endTime cho các record vừa tạo
                        try:
                            resp_json = res.json()
                            created_data = resp_json.get("data", [])
                            for seg_record, seg_info in zip(created_data, batch):
                                seg_id = seg_record.get("id")
                                if seg_id:
                                    patch_url = f"{backend_base}/audio-segments/{seg_id}"
                                    patch_payload = {
                                        "startTime": str(seg_info["start_time"]),
                                        "endTime": str(seg_info["end_time"]),
                                        "confidenceScore": str(seg_info.get("confidence_score", 0.95))
                                    }
                                    requests.patch(patch_url, json=patch_payload, timeout=10)
                        except Exception as patch_err:
                            print(f"[!] Cảnh báo khi cập nhật mốc thời gian: {patch_err}")

                        break
                    elif res.status_code == 404:
                        continue
                    else:
                        print(f"[!] Backend trả về HTTP {res.status_code} khi upload segments: {res.text}")
                except Exception as e:
                    print(f"[!] Lỗi kết nối tới {target_url}: {e}")
                finally:
                    for fh in file_handles:
                        try:
                            fh.close()
                        except Exception:
                            pass

            if not uploaded_success:
                print(f"[x] Không thể upload Batch {batch_num} lên bất kỳ endpoint nào trong: {unique_urls}")

        return True

    @staticmethod
    def upload_audio_segment(audio_upload_id: int, start_time: float, end_time: float, segment_file_path: str, confidence_score: float = 0.95):
        """
        Upload 1 file segment âm thanh (backward compatibility)
        """
        return ProgressNotifier.upload_audio_segments(
            audio_upload_id=audio_upload_id,
            segments_list=[{
                "file_path": segment_file_path,
                "start_time": start_time,
                "end_time": end_time,
                "confidence_score": confidence_score
            }]
        )


