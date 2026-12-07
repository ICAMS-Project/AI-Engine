import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
import subprocess
import tempfile
import requests
import torch
from dotenv import load_dotenv
load_dotenv()

WHISPER_MODEL_NAME = os.getenv("WHISPER_MODEL", "small")
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "vi")

_model = None

def get_device():
    """Tự động chọn phần cứng tốt nhất: MPS (Apple Silicon GPU) -> CUDA -> CPU"""
    env_device = os.getenv("DEVICE", "").lower().strip()
    if env_device in ["cuda", "mps", "cpu"]:
        return env_device
    if torch.cuda.is_available():
        return "cuda"
    elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"

def load_whisper_model(model_name: str = None):
    """Khởi tạo và tải model OpenAI Whisper (Singleton)"""
    global _model
    if _model is None:
        import whisper
        name = model_name or WHISPER_MODEL_NAME
        device = get_device()
        print(f"[*] Đang tải mô hình Whisper '{name}' trên thiết bị: {device}...")
        _model = whisper.load_model(name, device=device)
        print(f"[v] Đã nạp thành công mô hình Whisper '{name}'!")
    return _model

def convert_to_wav_16k(audio_path: str, max_duration_sec: int = 300) -> tuple:
    """
    Chuẩn hoá âm thanh sang 16kHz Mono PCM 16-bit bằng ffmpeg để Whisper nhận diện chính xác nhất.
    """
    if not os.path.exists(audio_path) or os.path.getsize(audio_path) == 0:
        raise ValueError(f"File audio không tồn tại hoặc bị rỗng: {audio_path}")

    temp_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    temp_wav.close()

    cmd = [
        "ffmpeg", "-y",
        "-i", audio_path,
        "-t", str(max_duration_sec),
        "-ar", "16000",
        "-ac", "1",
        "-c:a", "pcm_s16le",
        "-vn",
        temp_wav.name
    ]

    try:
        result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        if result.returncode == 0 and os.path.getsize(temp_wav.name) > 0:
            return temp_wav.name, True
    except Exception as e:
        print(f"[!] Cảnh báo convert audio: {e}")

    if os.path.exists(temp_wav.name):
        os.remove(temp_wav.name)
    return audio_path, False

def download_audio_from_url(url: str, output_path: str, timeout: int = 30, max_retries: int = 3):
    """
    Tải file âm thanh từ RustFS hoặc HTTP URL với streaming.
    Có cơ chế tự động thử lại tối đa max_retries lần nếu gặp lỗi kết nối.
    """
    import time
    last_error = None
    for attempt in range(1, max_retries + 1):
        try:
            print(f"[-] Đang tải audio từ RustFS (lần {attempt}/{max_retries}): {url}")
            with requests.get(url, stream=True, timeout=timeout) as res:
                res.raise_for_status()
                with open(output_path, "wb") as f:
                    for chunk in res.iter_content(chunk_size=1024 * 512):
                        if chunk:
                            f.write(chunk)

            if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                print(f"[v] Đã tải xong audio: {output_path} ({os.path.getsize(output_path)} bytes)")
                return True
            else:
                raise ValueError(f"File tải về từ {url} bị rỗng hoặc không tồn tại.")
        except Exception as e:
            last_error = e
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except Exception:
                    pass
            if attempt < max_retries:
                print(f"[!] Lỗi tải audio lần {attempt}/{max_retries} ({e}). Thử lại sau 2 giây...")
                time.sleep(2)
            else:
                print(f"[x] Tải audio thất bại sau {max_retries} lần thử: {e}")

    raise last_error


def _get_wav_duration_sec(audio_path: str):
    """Đọc nhanh thời lượng file WAV bằng thư viện chuẩn wave (trả về None nếu không phải WAV)."""
    if not audio_path.lower().endswith(".wav"):
        return None
    try:
        import wave
        with wave.open(audio_path, "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return frames / float(rate)
    except Exception:
        pass
    return None


def slice_segment_audio_ffmpeg(input_path: str, start_sec: float, end_sec: float, output_path: str, max_duration_sec: float = 300.0) -> bool:
    """
    Cắt đoạn âm thanh từ input_path từ start_sec đến end_sec và chuẩn hoá 16kHz Mono bằng ffmpeg.
    Tự động bỏ qua cắt nếu input_path là file segment đã được cắt sẵn.
    """
    try:
        start_val = max(0.0, float(start_sec))
        end_val = float(end_sec)
        duration = max(0.2, end_val - start_val)
        if duration > max_duration_sec:
            duration = max_duration_sec

        # Nếu file WAV đầu vào đã là segment cắt sẵn (ngắn hơn start_val hoặc chỉ dài ~ đúng duration), không cắt tiếp
        input_dur = _get_wav_duration_sec(input_path)
        if input_dur is not None:
            if start_val >= input_dur - 0.1 or (start_val > 0.5 and input_dur <= duration + 1.0):
                return False

        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{start_val:.3f}",
            "-i", input_path,
            "-t", f"{duration:.3f}",
            "-ar", "16000",
            "-ac", "1",
            "-c:a", "pcm_s16le",
            "-vn",
            output_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        if res.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 1024:
            return True
        if os.path.exists(output_path):
            os.remove(output_path)
        return False
    except Exception as e:
        print(f"[!] Lỗi khi cắt segment {start_sec}-{end_sec} qua ffmpeg: {e}")
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except Exception:
                pass
        return False

def transcribe_audio(audio_path: str, language: str = None, initial_prompt: str = None) -> dict:
    """
    Phiên âm đoạn âm thanh thành văn bản tiếng Việt/đa ngôn ngữ.
    :param audio_path: Đường dẫn file audio
    :param language: Mã ngôn ngữ ('vi', 'en', ...)
    :param initial_prompt: Gợi ý ngữ cảnh cho Whisper nếu có
    :return: dict gồm text, language, segments
    """
    model = load_whisper_model()
    target_lang = language or WHISPER_LANGUAGE
    device = get_device()

    wav_path, is_temp = convert_to_wav_16k(audio_path)

    try:
        # fp16 chỉ bật khi chạy trên CUDA hoặc MPS (nếu hỗ trợ), tắt trên CPU
        use_fp16 = (device in ["cuda", "mps"])

        # Chạy suy luận Whisper
        transcribe_args = {
            "language": target_lang,
            "fp16": use_fp16,
            "verbose": False
        }
        if initial_prompt:
            transcribe_args["initial_prompt"] = initial_prompt

        result = model.transcribe(wav_path, **transcribe_args)

        text = result.get("text", "").strip()
        detected_lang = result.get("language", target_lang)

        segments = [
            {
                "id": seg.get("id"),
                "start": round(seg.get("start", 0.0), 2),
                "end": round(seg.get("end", 0.0), 2),
                "text": seg.get("text", "").strip()
            }
            for seg in result.get("segments", [])
        ]

        return {
            "text": text,
            "language": detected_lang,
            "segments": segments
        }
    finally:
        if is_temp and os.path.exists(wav_path):
            os.remove(wav_path)

def send_transcript_to_backend(segment_id, text: str, confidence_score: float = None):
    """
    Gửi kết quả phiên âm text về Backend NestJS:
    PATCH <BACKEND_URL>/audio-segments/{id}
    Body: {"text": text, "transcript": text}
    """
    backend_template = os.getenv("BACKEND_URL_STT", "").strip()
    if not backend_template:
        print("[-] Không cấu hình BACKEND_URL_STT, bỏ qua gửi HTTP callback.")
        return {"success": True, "skipped": True}

    # Tự động sửa lỗi chính tả phổ biến nếu có trong URL cấu hình
    backend_template = backend_template.replace("transcipts", "transcripts").replace("sst-callback", "stt-callback")

    if "{id}" in backend_template:
        target_url = backend_template.format(id=segment_id)
    elif "{segment_id}" in backend_template:
        target_url = backend_template.format(segment_id=segment_id)
    elif "callback" in backend_template.lower():
        target_url = backend_template
    else:
        target_url = f"{backend_template.rstrip('/')}/{segment_id}"

    # Chuẩn hoá ID thành số nguyên nếu là dạng số
    seg_id_val = int(segment_id) if str(segment_id).isdigit() else segment_id

    # Format JSON theo đúng yêu cầu:
    # Backend gửi audio-segment-id qua API, STT gửi về transcript-text
    # Hỗ trợ cả 2 dạng (kebab-case và snake_case) để đảm bảo tương thích tuyệt đối
    payload_candidates = [
        {
            "audio-segment-id": seg_id_val,
            "transcript-text": text,
            "audio_segment_id": seg_id_val,
            "transcript_text": text
        },
        {
            "audio-segment-id": seg_id_val,
            "transcript-text": text
        },
        {
            "audio_segment_id": seg_id_val,
            "transcript_text": text
        }
    ]

    # Callback thường là POST
    if "callback" in target_url.lower() or "transcript" in target_url.lower():
        methods_to_try = ["POST", "PATCH", "PUT"]
    else:
        methods_to_try = ["PATCH", "PUT", "POST"]
    last_res = None

    for payload in payload_candidates:
        print(f"[-] Đang gửi kết quả STT về: {target_url} | Payload: {payload}")
        for method in methods_to_try:
            try:
                res = requests.request(method, target_url, json=payload, timeout=15)
                last_res = res
                if res.status_code in [200, 201, 204]:
                    print(f"[v] Backend ghi nhận thành công qua {method} (HTTP {res.status_code}): {res.text}")
                    return {"success": True, "status_code": res.status_code, "data": res.text, "url": target_url, "method": method}

                # Nếu lỗi 400 (Bad Request / Validation error), thoát vòng lặp method để thử payload_candidate tiếp theo
                if res.status_code == 400:
                    break

                # Nếu không phải lỗi 404/405 Route Not Found, không cần thử đổi method
                if res.status_code not in [404, 405]:
                    break

                # Nếu là 404/405 và lỗi Cannot METHOD, thử method tiếp theo
                if f"Cannot {method}" not in res.text:
                    break
            except Exception as e:
                print(f"[x] Lỗi gửi {method} tới Backend ({target_url}): {e}")

        # Nếu đã thành công thì dừng
        if last_res is not None and last_res.status_code in [200, 201, 204]:
            break

    # Nếu vẫn bị 404 Route Not Found và chưa có prefix /api/, thử thêm /api/
    if last_res is not None and last_res.status_code == 404 and "/api/" not in target_url:
        api_url = target_url.replace(":8080/", ":8080/api/")
        for method in methods_to_try:
            try:
                res = requests.request(method, api_url, json=payload, timeout=15)
                if res.status_code in [200, 201, 204]:
                    print(f"[v] Backend ghi nhận thành công qua {method} {api_url} (HTTP {res.status_code}): {res.text}")
                    return {"success": True, "status_code": res.status_code, "data": res.text, "url": api_url, "method": method}
                if res.status_code not in [404, 405]:
                    last_res = res
                    break
            except Exception:
                pass

    if last_res is not None:
        print(f"[!] Backend phản hồi HTTP {last_res.status_code}: {last_res.text}")
        return {"success": (last_res.status_code in [200, 201, 204]), "status_code": last_res.status_code, "data": last_res.text, "url": target_url}

    return {"success": False, "status_code": 500, "error": "Không thể kết nối Backend", "url": target_url}
