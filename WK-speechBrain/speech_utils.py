import os
import uuid
import subprocess
import tempfile
import torch
import gc
from dotenv import load_dotenv
from speechbrain.inference.speaker import SpeakerRecognition

load_dotenv()

SPEECHBRAIN_MODEL = os.getenv("SPEECHBRAIN_MODEL", "speechbrain/spkrec-ecapa-voxceleb").strip()

# Model tự tải vào thư mục pretrained_models
model_dir = os.path.join(os.getcwd(), "pretrained_models")
encoder = SpeakerRecognition.from_hparams(
    source=SPEECHBRAIN_MODEL,
    savedir=os.path.join(model_dir, os.path.basename(SPEECHBRAIN_MODEL))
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


def download_audio_from_url(url: str, output_path: str, timeout: int = 30, max_retries: int = 3):
    """
    Tải file âm thanh từ RustFS hoặc bất kỳ HTTP URL nào với streaming để tiết kiệm RAM.
    Có cơ chế tự động thử lại tối đa max_retries lần (mặc định 3 lần) nếu timeout hoặc rớt mạng.
    """
    import requests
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


def slice_segment_audio_ffmpeg(input_path: str, start_sec: float, end_sec: float, output_path: str, max_duration_sec: float = 60.0) -> bool:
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
            "-vn",
            output_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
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


def compute_cosine_similarity(vec1, vec2) -> float:
    """Tính độ tương đồng Cosine giữa 2 vector"""
    t1 = torch.tensor(vec1, dtype=torch.float32)
    t2 = torch.tensor(vec2, dtype=torch.float32)
    if t1.dim() == 1:
        t1 = t1.unsqueeze(0)
    if t2.dim() == 1:
        t2 = t2.unsqueeze(0)
    sim = torch.nn.functional.cosine_similarity(t1, t2, dim=-1)
    return float(sim.item())


def extract_speaker_candidates(raw_speakers) -> list:
    """
    Trích xuất danh sách candidate speakers/profiles và embedding vectors từ JSON Backend:
    Hỗ trợ:
    - profiles[]: profileId, userId, fullName/name, embedding
    - speakers[].speaker.voiceSamples[].embedding
    - speakers[].voiceSamples[].embedding
    - direct embedding list / dictionary {speaker_id: [vectors]}
    """
    candidates = []
    if isinstance(raw_speakers, list):
        for item in raw_speakers:
            if not isinstance(item, dict):
                continue

            spk_info = item.get("speaker") if isinstance(item.get("speaker"), dict) else {}
            spk_id = (
                item.get("profileId")
                or item.get("speakerId")
                or item.get("userId")
                or spk_info.get("id")
                or item.get("id")
            )
            profile_id = item.get("profileId") or spk_info.get("id") or item.get("id")
            user_id = item.get("userId") or spk_info.get("userId")
            spk_name = (
                item.get("fullName")
                or item.get("name")
                or spk_info.get("fullName")
                or spk_info.get("name")
                or f"Speaker_{spk_id}"
            )

            vectors = []

            # 1. Cấu trúc chuẩn từ NestJS: speaker.voiceSamples[].embedding
            voice_samples = spk_info.get("voiceSamples") or item.get("voiceSamples")
            if isinstance(voice_samples, list):
                for vs in voice_samples:
                    if isinstance(vs, dict) and vs.get("embedding"):
                        emb = vs.get("embedding")
                        if isinstance(emb, list) and len(emb) > 0:
                            vectors.append(emb)

            # 2. Dạng phẳng từ profiles[]: item['embedding'] hoặc item['vector']
            if not vectors:
                direct_emb = item.get("embedding") or item.get("vector") or item.get("embeddings")
                if direct_emb and isinstance(direct_emb, list):
                    if len(direct_emb) > 0 and isinstance(direct_emb[0], list):
                        vectors.extend(direct_emb)
                    else:
                        vectors.append(direct_emb)

            # 3. Dự phòng nếu chưa có vector nhưng có link audio mẫu giọng nói
            if not vectors:
                audio_url = (
                    item.get("url")
                    or item.get("fileUrl")
                    or item.get("voiceUrl")
                    or (item.get("storageObject", {}).get("url") if isinstance(item.get("storageObject"), dict) else None)
                )
                if audio_url:
                    try:
                        temp_pf = f"temp_profile_{spk_id}_{uuid.uuid4().hex[:6]}.wav"
                        download_audio_from_url(audio_url, temp_pf)
                        emb = get_embedding(temp_pf)
                        if emb and isinstance(emb, list):
                            vectors.append(emb)
                        if os.path.exists(temp_pf):
                            os.remove(temp_pf)
                    except Exception as e_emb:
                        print(f"[!] Không thể lấy embedding từ voice URL cho profile {spk_id}: {e_emb}")

            if spk_id is not None and vectors:
                candidates.append({
                    "speaker_id": spk_id,
                    "profile_id": profile_id,
                    "user_id": user_id,
                    "speaker_name": spk_name,
                    "full_name": spk_name,
                    "email": item.get("email"),
                    "vectors": vectors,
                    "candidate_obj": item
                })

    elif isinstance(raw_speakers, dict):
        for spk_id, emb in raw_speakers.items():
            if isinstance(emb, list) and len(emb) > 0:
                vectors = emb if isinstance(emb[0], list) else [emb]
                candidates.append({
                    "speaker_id": spk_id,
                    "profile_id": spk_id,
                    "user_id": None,
                    "speaker_name": f"Speaker_{spk_id}",
                    "full_name": f"Speaker_{spk_id}",
                    "email": None,
                    "vectors": vectors,
                    "candidate_obj": {}
                })

    return candidates


def identify_speaker_from_embedding(segment_embedding: list, speaker_candidates: list, threshold: float = 0.25) -> dict:
    """
    So sánh vector của đoạn audio với danh sách vector của các speaker bằng Cosine Similarity.
    :param segment_embedding: Vector 192 chiều của đoạn audio cần nhận diện
    :param speaker_candidates: Danh sách candidate (dạng dict hoặc tuple)
    :param threshold: Ngưỡng tương đồng cosine (mặc định 0.25 cho ECAPA-TDNN)
    :return: dict gồm best_speaker_id, best_speaker_name, best_profile_id, best_user_id, best_score, is_matched, ranking
    """
    if not speaker_candidates:
        raise ValueError("Danh sách vector speaker rỗng, không thể so sánh.")

    target_tensor = torch.tensor(segment_embedding, dtype=torch.float32).unsqueeze(0)  # Shape (1, 192)
    scored_speakers = []

    for item in speaker_candidates:
        if isinstance(item, dict):
            spk_id = item.get("speaker_id")
            spk_name = item.get("speaker_name") or f"Speaker_{spk_id}"
            profile_id = item.get("profile_id") or spk_id
            user_id = item.get("user_id")
            full_name = item.get("full_name") or spk_name
            vectors = item.get("vectors", [])
        elif isinstance(item, (list, tuple)):
            spk_id = item[0]
            spk_name = f"Speaker_{spk_id}"
            profile_id = spk_id
            user_id = None
            full_name = spk_name
            vectors = item[1]
        else:
            continue

        if not vectors:
            continue
        cand_tensor = torch.tensor(vectors, dtype=torch.float32)
        if cand_tensor.dim() == 1:
            cand_tensor = cand_tensor.unsqueeze(0)
        
        sims = torch.nn.functional.cosine_similarity(target_tensor, cand_tensor, dim=-1)
        max_sim = float(torch.max(sims).item())
        scored_speakers.append({
            "speaker_id": spk_id,
            "profile_id": profile_id,
            "user_id": user_id,
            "speaker_name": spk_name,
            "full_name": full_name,
            "candidate": item,
            "score": round(max_sim, 4)
        })

    if not scored_speakers:
        raise ValueError("Không tìm thấy vector speaker hợp lệ nào để so khớp.")

    # Sắp xếp theo thứ tự tương đồng giảm dần
    scored_speakers.sort(key=lambda x: x["score"], reverse=True)

    best = scored_speakers[0]
    best_score = best["score"]
    best_speaker_id = best["speaker_id"]
    best_speaker_name = best["speaker_name"]
    best_profile_id = best.get("profile_id")
    best_user_id = best.get("user_id")
    best_candidate = best.get("candidate", {})

    is_matched = bool(threshold is None or best_score >= threshold)

    return {
        "best_speaker_id": best_speaker_id,
        "best_speaker_name": best_speaker_name,
        "best_profile_id": best_profile_id,
        "best_user_id": best_user_id,
        "best_candidate": best_candidate,
        "best_score": best_score,
        "is_matched": is_matched,
        "ranking": scored_speakers
    }


def send_identification_result_to_backend(segment_id, speaker_id, confidence_score: float, is_matched: bool, full_name: str = None):
    """
    Gửi kết quả nhận diện speaker về Backend NestJS:
    PATCH <BACKEND_URL>/audio-segments/{id}
    Body: {"person": "<fullName của speaker>"}
    """
    import requests
    backend_template = os.getenv("BACKEND_URL_Identification", "").strip()
    if not backend_template:
        print("[-] Không cấu hình BACKEND_URL_Identification, bỏ qua gửi HTTP callback.")
        return {"success": True, "skipped": True}

    # Loại bỏ đuôi /speaker nếu còn sót lại từ cấu hình cũ
    if backend_template.endswith("/speaker"):
        backend_template = backend_template[:-8]

    if "{id}" in backend_template:
        target_url = backend_template.format(id=segment_id)
    elif "{segment_id}" in backend_template:
        target_url = backend_template.format(segment_id=segment_id)
    else:
        target_url = f"{backend_template.rstrip('/')}/{segment_id}"

    # Lấy person từ fullName của speaker theo đúng DTO AudioSegmentsController_update
    person_value = full_name if (is_matched and full_name) else (full_name or "Unknown")
    payload = {
        "person": person_value
    }

    print(f"[-] Đang gửi cập nhật person về: {target_url} | Payload: {payload}")

    # Danh sách các method cần thử (Trong NestJS nếu route là @Put hay @Post mà gọi PATCH thì NestJS trả 404 'Cannot PATCH')
    methods_to_try = ["PATCH", "PUT", "POST"]
    last_res = None

    for method in methods_to_try:
        try:
            res = requests.request(method, target_url, json=payload, timeout=15)
            last_res = res
            if res.status_code in [200, 201, 204]:
                print(f"[v] Backend ghi nhận thành công qua {method} (HTTP {res.status_code}): {res.text}")
                return {"success": True, "status_code": res.status_code, "data": res.text, "url": target_url, "method": method}
            
            # Nếu gặp 404 kèm "Cannot METHOD", tiếp tục thử method tiếp theo
            if res.status_code in [404, 405] and f"Cannot {method}" in res.text:
                continue
        except Exception as e:
            print(f"[x] Lỗi thử {method} tới Backend ({target_url}): {e}")

    # Nếu vẫn 404 và target_url chưa có /api/, thử thêm prefix /api/
    if "/api/" not in target_url:
        api_url = target_url.replace(":8080/", ":8080/api/")
        for method in methods_to_try:
            try:
                res = requests.request(method, api_url, json=payload, timeout=15)
                last_res = res
                if res.status_code in [200, 201, 204]:
                    print(f"[v] Backend ghi nhận thành công qua {method} {api_url} (HTTP {res.status_code}): {res.text}")
                    return {"success": True, "status_code": res.status_code, "data": res.text, "url": api_url, "method": method}
            except Exception:
                pass

    if last_res is not None:
        print(f"[!] Backend phản hồi lỗi HTTP {last_res.status_code}: {last_res.text}")
        return {"success": False, "status_code": last_res.status_code, "data": last_res.text, "url": target_url}

    return {"success": False, "status_code": 500, "error": "Không thể kết nối Backend", "url": target_url}

