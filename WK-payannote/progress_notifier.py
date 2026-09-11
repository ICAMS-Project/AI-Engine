import os
import time
import requests
from dotenv import load_dotenv

from urllib.parse import urlparse

load_dotenv()

raw_backend_url = os.getenv("BACKEND_URL", "http://100.93.89.16:8080").rstrip("/")
parsed_url = urlparse(raw_backend_url)
# Lấy base server (http://host:port)
BACKEND_BASE = f"{parsed_url.scheme}://{parsed_url.netloc}" if parsed_url.netloc else raw_backend_url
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
    def upload_audio_segment(audio_upload_id: int, start_time: float, end_time: float, segment_file_path: str, confidence_score: float = 0.95):
        """
        Upload 1 file segment âm thanh đã cắt lên Backend NestJS qua multipart/form-data:
        POST /audio-segments/upload-segment hoặc /api/audio-segments/upload-segment
        """
        possible_urls = []
        # Nếu người dùng điền thẳng endpoint vào BACKEND_URL trong .env
        if "/audio-segments/upload-segment" in raw_backend_url:
            possible_urls.append(raw_backend_url)
        
        possible_urls.extend([
            f"{BACKEND_BASE}/audio-segments/upload-segment",
            f"{BACKEND_BASE}/api/audio-segments/upload-segment"
        ])
        
        # Loại bỏ trùng lặp
        unique_urls = list(dict.fromkeys(possible_urls))
        
        data_fields = {
            "audioUploadId": str(audio_upload_id),
            "startTime": str(start_time),
            "endTime": str(end_time),
            "confidenceScore": str(confidence_score)
        }
        
        last_error = "Unknown error"
        for url in unique_urls:

            try:
                with open(segment_file_path, "rb") as f:
                    files = {
                        "file": (os.path.basename(segment_file_path), f, "audio/wav")
                    }
                    res = requests.post(url, data=data_fields, files=files, timeout=30)
                
                if res.status_code in [200, 201]:
                    print(f"[v] Đã lưu Segment ({start_time}s - {end_time}s) vào RustFS & DB qua {url}")
                    return True, res.text
                elif res.status_code == 404:
                    last_error = f"404 Not Found tại {url}"
                    continue  # Thử endpoint còn lại
                else:
                    print(f"[!] Backend trả về {res.status_code} khi upload segment: {res.text}")
                    return False, res.text
            except Exception as e:
                last_error = str(e)
                print(f"[!] Lỗi kết nối tới {url}: {e}")
                
        return False, last_error

