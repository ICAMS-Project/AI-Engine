import os
import subprocess
import torch
from dotenv import load_dotenv

load_dotenv()

HF_TOKEN = os.getenv("HF_TOKEN", "").strip('\'"')
MODEL_NAME = os.getenv("PYANNOTE_MODEL", "pyannote/speaker-diarization-3.1")
MIN_SEGMENT_DURATION = float(os.getenv("MIN_SEGMENT_DURATION", "1.0"))

if HF_TOKEN:
    os.environ["HF_TOKEN"] = HF_TOKEN
    os.environ["HUGGING_FACE_HUB_TOKEN"] = HF_TOKEN


_pipeline = None

def get_device():
    """Tự động chọn phần cứng tốt nhất (Ưu tiên GPU: CUDA -> MPS Apple Silicon -> CPU)"""
    env_device = os.getenv("DEVICE", "").lower().strip()
    if env_device in ["cuda", "mps", "cpu"]:
        return torch.device(env_device)
    if torch.cuda.is_available():
        return torch.device("cuda")
    elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def load_pipeline():
    """Khởi tạo và tải model pyannote (Singleton)"""
    global _pipeline
    if _pipeline is None:
        from pyannote.audio import Pipeline
        from pyannote.audio.pipelines import VoiceActivityDetection
        print(f"[*] Đang tải mô hình Speech Segmentation/VAD '{MODEL_NAME}' từ Hugging Face...")
        if not HF_TOKEN:
            raise ValueError("Chưa thiết lập biến môi trường HF_TOKEN trong file .env!")
        
        try:
            if "segmentation" in MODEL_NAME.lower():
                _pipeline = VoiceActivityDetection(segmentation=MODEL_NAME, token=HF_TOKEN)
                # min_duration_on: bỏ qua tạp âm ngắn dưới 0.1s
                # min_duration_off: khoảng lặng giữa 2 âm để phân tách câu mới (0.3s)
                _pipeline.instantiate({"min_duration_on": 0.1, "min_duration_off": 0.3})
            else:
                try:
                    _pipeline = Pipeline.from_pretrained(MODEL_NAME, token=HF_TOKEN)
                except TypeError:
                    _pipeline = Pipeline.from_pretrained(MODEL_NAME, use_auth_token=HF_TOKEN)
        except Exception as e:
            raise RuntimeError(
                f"Lỗi khi tải mô hình PyAnnote '{MODEL_NAME}': {e}. "
                "Vui lòng đảm bảo tài khoản Hugging Face của bạn đã bấm 'Accept conditions' tại "
                f"https://huggingface.co/{MODEL_NAME} và https://huggingface.co/pyannote/segmentation-3.0"
            ) from e


        device = get_device()
        print(f"[*] Đang nạp mô hình vào thiết bị: {device}")
        _pipeline.to(device)

    return _pipeline

def convert_video_to_wav(video_path: str, output_wav_path: str, timeout_sec: int = 300) -> bool:
    """
    Sử dụng ffmpeg để trích xuất âm thanh từ video sang chuẩn WAV (16kHz, Mono, 16-bit PCM).
    """
    if not os.path.exists(video_path) or os.path.getsize(video_path) == 0:
        raise ValueError(f"File video không tồn tại hoặc bị rỗng: {video_path}")

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-vn",                      # Bỏ hình ảnh video
        "-acodec", "pcm_s16le",     # Định dạng PCM 16-bit chuẩn
        "-ar", "16000",             # Sample rate 16kHz
        "-ac", "1",                 # Mono (1 kênh)
        output_wav_path
    ]

    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout_sec
        )
        if result.returncode != 0:
            err_msg = result.stderr.decode("utf-8", errors="ignore")
            raise RuntimeError(f"FFmpeg thất bại khi trích xuất audio: {err_msg}")
        
        if not os.path.exists(output_wav_path) or os.path.getsize(output_wav_path) == 0:
            raise RuntimeError("File WAV sau khi convert bị rỗng (0 bytes).")
            
        return True
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"Quá trình convert video sang wav vượt quá thời gian cho phép ({timeout_sec}s).")

def get_audio_duration_seconds(file_path: str) -> float:
    """Lấy thời lượng file audio tính bằng giây bằng ffprobe"""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        file_path
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True)
        return float(res.stdout.strip())
    except Exception:
        return 0.0

def slice_audio_segment(input_wav: str, start_sec: float, end_sec: float, output_segment_wav: str) -> bool:
    """
    Cắt một đoạn âm thanh chính xác từ start_sec đến end_sec bằng ffmpeg
    để chuẩn bị gửi lên Backend /audio-segments/upload-segment.
    """
    duration = max(0.1, round(end_sec - start_sec, 3))
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start_sec),
        "-i", input_wav,
        "-t", str(duration),
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        output_segment_wav
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        return res.returncode == 0 and os.path.exists(output_segment_wav) and os.path.getsize(output_segment_wav) > 0
    except Exception:
        return False


def load_audio_waveform(wav_path: str):
    """
    Nạp file WAV thành dictionary {'waveform': tensor (channels, time), 'sample_rate': int}.
    Khắc phục triệt để lỗi 'torchcodec is not available' trong Docker Linux / PyAnnote mới.
    """
    try:
        import torchaudio
        waveform, sr = torchaudio.load(wav_path)
        return {"waveform": waveform, "sample_rate": sr}
    except Exception:
        import wave
        import numpy as np
        with wave.open(wav_path, "rb") as wf:
            sr = wf.getframerate()
            num_channels = wf.getnchannels()
            num_frames = wf.getnframes()
            frames = wf.readframes(num_frames)
            sampwidth = wf.getsampwidth()
            dtype = np.int16 if sampwidth == 2 else (np.int32 if sampwidth == 4 else np.uint8)
            audio_np = np.frombuffer(frames, dtype=dtype).astype(np.float32)
            if sampwidth == 2:
                audio_np /= 32768.0
            audio_np = audio_np.reshape(-1, num_channels).T
            return {"waveform": torch.from_numpy(audio_np), "sample_rate": sr}

def run_diarization(wav_path: str, progress_callback=None, min_duration: float = None) -> dict:
    """
    Chạy suy luận PyAnnote để phân đoạn người nói và tách từng câu.
    :param wav_path: Đường dẫn file WAV 16kHz
    :param progress_callback: Hàm callback nhận (percentage: int, message: str)
    :param min_duration: Ngưỡng độ dài tối thiểu (giây), ngắn hơn sẽ bỏ qua
    :return: dict gồm thông tin tổng quan và danh sách các câu
    """
    if min_duration is None:
        min_duration = MIN_SEGMENT_DURATION
    pipeline = load_pipeline()
    total_duration = get_audio_duration_seconds(wav_path)

    if progress_callback:
        progress_callback(40, "Đang nạp dữ liệu âm thanh vào mô hình PyAnnote...")


    # Hook tiến độ từ PyAnnote để cập nhật từng bước AI
    class CustomProgressHook:
        def __init__(self, callback):
            self.callback = callback
            self.last_step = None
            self.last_ratio = 0.0

        def __call__(self, step_name, step_artifact, file=None, total=None, completed=None):
            if completed is not None and total is not None and total > 0:
                ratio = completed / total
                if step_name != self.last_step:
                    self.last_step = step_name
                    self.last_ratio = 0.0

                # Báo log mỗi khi tiến độ bước hiện tại tăng ít nhất 10% hoặc hoàn thành
                if (ratio - self.last_ratio >= 0.1) or (completed == total):
                    self.last_ratio = ratio
                    # Map tổng thể tiến trình:
                    # Khi chạy VAD/Segmentation thuần: segmentation từ 40% -> 88%
                    # Khi chạy Diarization đầy đủ: segmentation (40%->65%), embeddings (65%->88%)
                    if "segmentation" in step_name:
                        if "segmentation" in MODEL_NAME.lower():
                            overall_pct = int(40 + ratio * 48)
                        else:
                            overall_pct = int(40 + ratio * 25)
                    elif "embedding" in step_name:
                        overall_pct = int(65 + ratio * 23)
                    else:
                        overall_pct = int(88 + ratio * 2)

                    if self.callback:
                        self.callback(overall_pct, f"Đang phân tích AI bước: {step_name} ({completed}/{total})")

    hook = CustomProgressHook(progress_callback) if progress_callback else None


    # Tải âm thanh dạng waveform dictionary để tương thích 100% không cần torchcodec
    audio_input = load_audio_waveform(wav_path)

    # Tắt gradient để tiết kiệm RAM
    with torch.no_grad():
        if hook:
            diarization = pipeline(audio_input, hook=hook)
        else:
            diarization = pipeline(audio_input)


    if progress_callback:
        progress_callback(90, "Đang tổng hợp các phân đoạn câu...")

    # Trích xuất Annotation từ DiarizeOutput hoặc Annotation thuần
    if hasattr(diarization, "speaker_diarization"):
        annotation = diarization.speaker_diarization
    elif hasattr(diarization, "get_timeline") or hasattr(diarization, "itertracks"):
        annotation = diarization
    elif isinstance(diarization, tuple) and len(diarization) > 0 and (hasattr(diarization[0], "itertracks") or hasattr(diarization[0], "get_timeline")):
        annotation = diarization[0]
    else:
        raise ValueError(f"Không nhận diện được định dạng kết quả từ PyAnnote: {type(diarization)}")

    segments = []
    sentence_idx = 1
    dropped_count = 0

    # Tách các đoạn câu nói tự nhiên dựa trên khoảng lặng (Voice Activity Segmentation)
    timeline = annotation.get_timeline().support()
    for seg in timeline:
        start_sec = round(seg.start, 2)
        end_sec = round(seg.end, 2)
        duration_sec = round(seg.duration, 2)

        # Bỏ qua những tiếng động / tạp âm / đoạn nói quá ngắn (< min_duration, mặc định 1.0s)
        if duration_sec < min_duration:
            dropped_count += 1
            continue

        segments.append({
            "sentence_index": sentence_idx,
            "start": start_sec,
            "end": end_sec,
            "duration": duration_sec
        })
        sentence_idx += 1

    if dropped_count > 0:
        print(f"[*] [Diarize] Đã loại bỏ {dropped_count} segments quá ngắn (< {min_duration}s). Giữ lại {len(segments)} segments hợp lệ.")

    return {
        "total_sentences": len(segments),
        "total_audio_duration_seconds": round(total_duration, 2),
        "segments": segments
    }

