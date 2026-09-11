import os
import subprocess
import tempfile
import torch
import gc
from speechbrain.inference.speaker import SpeakerRecognition
# Model tự tải vào thư mục pretrained_models
model_dir = os.path.join(os.getcwd(), "pretrained_models")
encoder = SpeakerRecognition.from_hparams(
    source="speechbrain/spkrec-ecapa-voxceleb",
    savedir=os.path.join(model_dir, "spkrec-ecapa-voxceleb")
)
# Tối ưu: Đặt model sang chế độ eval (chỉ suy luận)
encoder.mods.eval()
def convert_to_wav_16k(audio_path, max_duration_sec=60):
    """
    Tự bảo vệ:
    1. Chuẩn hoá sang 16kHz Mono.
    2. Cắt tối đa max_duration_sec giây (-t 60) để chống tràn RAM.
    3. Giới hạn timeout 20s để chống treo CPU.
    """
    temp_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    temp_wav.close()
    cmd = [
        "ffmpeg", "-y",
        "-i", audio_path,
        "-t", str(max_duration_sec),  # BẢO VỆ: Cắt tối đa 60 giây
        "-ar", "16000",               # Sample rate chuẩn 16kHz
        "-ac", "1",                   # Mono (1 kênh)
        "-vn",                        # Bỏ video stream nếu có
        temp_wav.name
    ]
    try:
        # BẢO VỆ: Timeout tối đa 20 giây cho ffmpeg
        result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        if result.returncode == 0 and os.path.getsize(temp_wav.name) > 0:
            return temp_wav.name, True
    except subprocess.TimeoutExpired:
        print(f"[!] Cảnh báo: File {audio_path} xử lý ffmpeg quá 20s, đã bị hủy.")
    except Exception as e:
        print(f"[!] Lỗi khi convert audio: {e}")
    # Fallback dọn dẹp nếu lỗi
    if os.path.exists(temp_wav.name):
        os.remove(temp_wav.name)
    return audio_path, False
def get_embedding(audio_path):
    # Kiểm tra file rỗng
    if not os.path.exists(audio_path) or os.path.getsize(audio_path) == 0:
        raise ValueError("File âm thanh không tồn tại hoặc bị rỗng (0 bytes).")
    wav_path, is_temp = convert_to_wav_16k(audio_path)
    try:
        # BẢO VỆ: Tắt tính toán đạo hàm để chống rò rỉ RAM (Memory Leak)
        with torch.no_grad():
            signal = encoder.load_audio(wav_path)
            embedding = encoder.encode_batch(signal)
            result = embedding.squeeze().tolist()
            
            # Giải phóng tensor ngay lập tức
            del signal, embedding
            return result
    finally:
        # Dọn dẹp file wav tạm sau khi trích xuất xong
        if is_temp and os.path.exists(wav_path):
            os.remove(wav_path)
