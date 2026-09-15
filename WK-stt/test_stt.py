import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

import json
import torch
import tempfile
import wave
import struct
import math
from stt_utils import load_whisper_model, transcribe_audio, send_transcript_to_backend

def test_whisper_pipeline():
    print("[*] Bắt đầu kiểm tra Pipeline Whisper Speech-To-Text...")
    
    # 1. Kiểm tra tải model
    model = load_whisper_model("tiny") # test nhanh với tiny
    print(f"[v] Tải model thành công: {type(model)}")

    # 2. Tạo một file WAV dummy (1 giây tần số 440Hz)
    temp_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    temp_wav.close()
    
    sample_rate = 16000
    duration = 1.0 # 1 second
    num_samples = int(sample_rate * duration)
    
    with wave.open(temp_wav.name, 'w') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        for i in range(num_samples):
            val = int(32767.0 * 0.1 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            data = struct.pack('<h', val)
            wf.writeframesraw(data)
            
    try:
        # 3. Chạy test phiên âm
        print(f"[-] Đang chạy transcribe audio thử nghiệm: {temp_wav.name}")
        result = transcribe_audio(temp_wav.name, language="vi")
        print(f"[v] Kết quả phiên âm hoàn tất:")
        print(f"  - Ngôn ngữ: {result.get('language')}")
        print(f"  - Text: \"{result.get('text')}\"")
        print(f"  - Số segments: {len(result.get('segments', []))}")
        print("\n[v] TEST PIPELINE SPEECH-TO-TEXT HOÀN THÀNH XUẤT SẮC!")
    finally:
        if os.path.exists(temp_wav.name):
            os.remove(temp_wav.name)

if __name__ == "__main__":
    test_whisper_pipeline()
