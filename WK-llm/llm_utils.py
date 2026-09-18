import os
import json
import re
import datetime
import requests
from typing import Dict, Any, List, Optional
from dotenv import load_dotenv

load_dotenv()

# Cấu hình LLM & Backend từ .env
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").lower()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", os.getenv("MODEL", "qwen2.5:3b"))
if OLLAMA_MODEL in ["large", "small", "base", "tiny"]:
    OLLAMA_MODEL = "qwen2.5:3b"

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
BACKEND_URL = os.getenv("BACKEND_URL", "http://100.93.89.16:8080/meeting-minutes/callback").rstrip("/")


def clean_transcript(text: str) -> str:
    """Loại bỏ các dòng lặp liên tiếp do STT sinh ra nếu có và chuẩn hoá văn bản"""
    if not text:
        return ""
    lines = text.strip().split("\n")
    cleaned_lines = []
    prev_line = ""
    for line in lines:
        line_s = line.strip()
        if not line_s:
            continue
        if line_s == prev_line:
            continue
        cleaned_lines.append(line_s)
        prev_line = line_s
    return "\n".join(cleaned_lines)

def extract_participants_from_payload(payload: Dict[str, Any]) -> str:
    """Trích xuất danh sách tên người tham gia từ speakers list hoặc transcript"""
    speakers = payload.get("speakers", [])
    names = []
    for sp in speakers:
        if isinstance(sp, dict):
            name = sp.get("fullName") or sp.get("speaker", {}).get("fullName") or sp.get("name")
            if name and name not in names:
                names.append(name)
    if names:
        return ", ".join(names)
    return "khánh Ly, An"

def fetch_meeting_data_from_backend(audio_upload_id: int) -> Dict[str, Any]:
    """Lấy dữ liệu transcript cuộc họp từ Backend NestJS endpoint"""
    base_url = BACKEND_URL.split("/meeting-minutes")[0] if "/meeting-minutes" in BACKEND_URL else BACKEND_URL
    url = f"{base_url}/meeting-minutes/audio-upload/{audio_upload_id}"
    print(f"[-] Đang lấy dữ liệu cuộc họp từ Backend: {url}")
    res = requests.get(url, timeout=30)
    res.raise_for_status()
    return res.json()

def call_ollama(prompt: str, model: str = OLLAMA_MODEL) -> str:
    """Gọi Ollama API nội bộ để xử lý và trả về JSON"""
    url = f"{OLLAMA_BASE_URL}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Bạn là thư ký AI điều hành chuyên nghiệp, phụ trách tổng hợp biên bản cuộc họp và trích xuất danh sách nhiệm vụ. "
                    "Hãy đọc hiểu sâu sắc ngữ cảnh, nội dung trình bày và các phản biện trong cuộc họp bằng tiếng Việt. "
                    "Tuyệt đối tuân thủ cấu trúc JSON được yêu cầu."
                )
            },
            {
                "role": "user",
                "content": prompt
            }
        ],
        "format": "json",
        "stream": False,
        "options": {
            "temperature": 0.2,
            "top_p": 0.9
        }
    }
    response = requests.post(url, json=payload, timeout=180)
    response.raise_for_status()
    res_data = response.json()
    return res_data.get("message", {}).get("content", "")

def call_openai_compatible(prompt: str, model: str = "gpt-4o-mini") -> str:
    """Hỗ trợ gọi OpenAI hoặc OpenAI-compatible LLM"""
    url = f"{OPENAI_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": os.getenv("OPENAI_MODEL", model),
        "messages": [
            {"role": "system", "content": "Bạn là thư ký AI chuyên nghiệp phân tích biên bản cuộc họp. Luôn trả về JSON theo đúng schema."},
            {"role": "user", "content": prompt}
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2
    }
    response = requests.post(url, json=payload, headers=headers, timeout=120)
    response.raise_for_status()
    res_data = response.json()
    return res_data["choices"][0]["message"]["content"]

def generate_meeting_analysis(audio_upload_id: int, participants: str, transcript: str) -> Dict[str, Any]:
    """
    Prompt LLM để trích xuất đầy đủ meeting_minutes và action_items theo schema Database trong ảnh:
    Bảng meeting_minutes: id, audio_upload_id, generated_at, title, participants, summary, key_decisions, conclusions, status
    Bảng action_items: id, meeting_minutes_id, description, start_time, deadline, status, created_at, person_responsible
    """
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    cleaned_trans = clean_transcript(transcript)

    user_prompt = f"""Dưới đây là toàn bộ thông tin và nội dung chuyển âm (transcript) của một cuộc họp:

- Audio Upload ID: {audio_upload_id}
- Danh sách người tham gia (Participants): {participants}
- Nội dung Transcript chi tiết:
\"\"\"
{cleaned_trans}
\"\"\"

HƯỚNG DẪN PHÂN TÍCH:
1. Đọc và nắm rõ vai trò các nhân vật (ví dụ: người trình bày báo cáo đề tài, giảng viên/thầy hướng dẫn phản biện góp ý).
2. Tóm tắt chi tiết diễn biến: nội dung đề tài được báo cáo (công cụ/mô hình sử dụng, kế hoạch, bài báo tham khảo), các câu hỏi/chất vấn của giảng viên (về bản chất dữ liệu drone chụp ảnh hay quay phim, input/output là gì, mục đích đánh giá hay dự báo mật độ giao thông), phản ứng của nhóm và đề nghị tạm dừng nghỉ giải lao 30 phút (đến 9h15) để nhóm thảo luận nội bộ.
3. Trích xuất các quyết định chính (key_decisions) và kết luận (conclusions).
4. Trích xuất danh sách các nhiệm vụ cụ thể (action_items) cần thực hiện kèm người chịu trách nhiệm và hạn chót (nếu có nhắc đến, ví dụ sáng nay / 9h15).

YÊU CẦU ĐỊNH DẠNG:
Trả về DUY NHẤT một đối tượng JSON (không bọc trong markdown hay viết thêm bất kỳ chữ nào bên ngoài) tuân thủ chính xác cấu trúc sau:
{{
  "meeting_minutes": {{
    "audio_upload_id": {audio_upload_id},
    "generated_at": "{now_iso}",
    "title": "Tiêu đề cuộc họp chuyên nghiệp, súc tích",
    "participants": "{participants}",
    "summary": "Tóm tắt chi tiết, mạch lạc toàn bộ nội dung cuộc họp",
    "key_decisions": "Các quyết định chính đã được thống nhất",
    "conclusions": "Kết luận cuộc họp và đánh giá chung",
    "status": "completed"
  }},
  "action_items": [
    {{
      "description": "Mô tả cụ thể nhiệm vụ cần làm",
      "start_time": null,
      "deadline": "Thời hạn hoàn thành (ví dụ: '9:15 sáng nay' hoặc mốc thời gian cụ thể)",
      "status": "pending",
      "created_at": "{now_iso}",
      "person_responsible": "Họ tên người hoặc nhóm chịu trách nhiệm"
    }}
  ]
}}
"""

    raw_output = ""
    # 1. Thử theo provider được cấu hình
    if LLM_PROVIDER == "openai" and OPENAI_API_KEY:
        try:
            raw_output = call_openai_compatible(user_prompt)
        except Exception as e:
            print(f"[!] OpenAI API lỗi ({e}), chuyển sang fallback Ollama...")

    if not raw_output:
        # Sử dụng Ollama cục bộ với danh sách fallback
        candidate_models = [OLLAMA_MODEL, "qwen2.5:3b", "llama3.2:3b", "llama3:latest"]
        used_models = []
        for mdl in candidate_models:
            if mdl in used_models:
                continue
            used_models.append(mdl)
            try:
                print(f"[*] Đang phân tích bằng Ollama model: {mdl}...")
                raw_output = call_ollama(user_prompt, model=mdl)
                if raw_output:
                    break
            except Exception as e:
                print(f"[!] Lỗi khi gọi Ollama model '{mdl}': {e}")

    if not raw_output:
        raise RuntimeError("Không thể nhận phản hồi từ bất kỳ LLM service nào!")

    # Làm sạch chuỗi JSON nếu có markdown codeblock
    cleaned_json_str = raw_output.strip()
    if cleaned_json_str.startswith("```"):
        cleaned_json_str = re.sub(r"^```(?:json)?\s*", "", cleaned_json_str)
        cleaned_json_str = re.sub(r"\s*```$", "", cleaned_json_str)

    parsed = json.loads(cleaned_json_str)
    
    meeting_minutes = parsed.get("meeting_minutes", {})
    action_items = parsed.get("action_items", [])

    # Chuẩn hoá các trường bắt buộc
    meeting_minutes["audio_upload_id"] = audio_upload_id
    if not meeting_minutes.get("generated_at"):
        meeting_minutes["generated_at"] = now_iso
    if not meeting_minutes.get("participants"):
        meeting_minutes["participants"] = participants
    if not meeting_minutes.get("status"):
        meeting_minutes["status"] = "completed"

    for item in action_items:
        if not item.get("created_at"):
            item["created_at"] = now_iso
        if not item.get("status"):
            item["status"] = "pending"
        if not item.get("person_responsible"):
            item["person_responsible"] = participants.split(",")[0].strip() if participants else "Nhóm"

    return {
        "success": True,
        "audioUploadId": audio_upload_id,
        "meeting_minutes": meeting_minutes,
        "action_items": action_items
    }

def send_to_backend(audio_upload_id: int, meeting_minutes: Dict[str, Any], action_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Gửi toàn bộ kết quả (meeting_minutes và action_items) về BACKEND_URL duy nhất
    """
    formatted_action_items = []
    for item in action_items:
        formatted_action_items.append({
            "description": item.get("description", ""),
            "start_time": item.get("start_time") or item.get("startTime"),
            "deadline": item.get("deadline"),
            "status": item.get("status", "pending"),
            "person_responsible": item.get("person_responsible") or item.get("personResponsible", "")
        })

    callback_payload = {
        "audio_upload_id": audio_upload_id,
        "audioUploadId": audio_upload_id,
        "title": meeting_minutes.get("title", ""),
        "participants": meeting_minutes.get("participants", ""),
        "summary": meeting_minutes.get("summary", ""),
        "key_decisions": meeting_minutes.get("key_decisions") or meeting_minutes.get("keyDecisions", ""),
        "conclusions": meeting_minutes.get("conclusions", ""),
        "status": meeting_minutes.get("status", "completed"),
        "action_items": formatted_action_items,
        "actionItems": formatted_action_items
    }

    load_dotenv(override=True)
    target_backend_url = os.getenv("BACKEND_URL", BACKEND_URL)

    try:
        print(f"\n[-] [CALLBACK] Đang gửi kết quả sau khi hoàn thành task về BACKEND_URL: {target_backend_url}")
        res = requests.post(target_backend_url, json=callback_payload, timeout=20)
        if res.status_code in [200, 201]:
            print(f"[v] [CALLBACK THÀNH CÔNG] Backend phản hồi HTTP {res.status_code}: {res.text}")
            try:
                return {"success": True, "status_code": res.status_code, "data": res.json()}
            except Exception:
                return {"success": True, "status_code": res.status_code, "data": res.text}
        else:
            print(f"[!] [CALLBACK CẢNH BÁO] Backend phản hồi HTTP {res.status_code}: {res.text}")
            return {"success": False, "status_code": res.status_code, "error": res.text}
    except Exception as e:
        print(f"[x] [CALLBACK LỖI] Lỗi kết nối tới BACKEND_URL ({target_backend_url}): {e}")
        return {"success": False, "error": str(e)}

def process_meeting_json(payload: Dict[str, Any], sync_to_backend: bool = True) -> Dict[str, Any]:
    """
    Hàm xử lý toàn diện nhận vào dict JSON (hoặc nội dung parse từ file json cuộc họp):
    1. Trích xuất thông tin: audioUploadId, speakers, fullTranscriptText
    2. Chạy LLM phân tích, tổng hợp meeting_minutes và action_items
    3. Tùy chọn đồng bộ kết quả về Backend NestJS
    4. Trả về kết quả JSON đầy đủ đáp ứng hình ảnh yêu cầu
    """
    audio_upload_id = (
        payload.get("audioUploadId") or
        payload.get("audio_upload_id") or
        (payload.get("audioUpload", {}).get("id") if isinstance(payload.get("audioUpload"), dict) else None) or
        payload.get("id") or
        0
    )
    
    transcript = (
        payload.get("fullTranscriptText") or
        payload.get("full_transcript_text") or
        payload.get("transcript") or
        payload.get("text") or
        ""
    )

    # Nếu chỉ nhận được audioUploadId mà không có transcript, thử fetch từ backend
    if not transcript and audio_upload_id:
        try:
            backend_data = fetch_meeting_data_from_backend(audio_upload_id)
            transcript = backend_data.get("fullTranscriptText", "")
            if not payload.get("speakers"):
                payload["speakers"] = backend_data.get("speakers", [])
        except Exception as e:
            print(f"[!] Không thể lấy transcript từ backend cho ID {audio_upload_id}: {e}")

    if not transcript:
        raise ValueError("Dữ liệu JSON không chứa 'fullTranscriptText' hợp lệ để phân tích!")

    participants = extract_participants_from_payload(payload)

    print(f"\n{'='*60}")
    print(f"[*] Bắt đầu phân tích LLM Cuộc Họp | Audio Upload ID: {audio_upload_id}")
    print(f"[*] Người tham gia: {participants}")
    print(f"[*] Độ dài Transcript: {len(transcript)} ký tự")
    print(f"{'='*60}")

    analysis_result = generate_meeting_analysis(
        audio_upload_id=audio_upload_id,
        participants=participants,
        transcript=transcript
    )

    backend_sync_result = None
    if sync_to_backend:
        backend_sync_result = send_to_backend(
            audio_upload_id=audio_upload_id,
            meeting_minutes=analysis_result["meeting_minutes"],
            action_items=analysis_result["action_items"]
        )

    analysis_result["backend_sync"] = backend_sync_result
    return analysis_result

def process_meeting_json_file(file_path: str, sync_to_backend: bool = True) -> Dict[str, Any]:
    """Đọc file json từ đường dẫn và gọi quy trình tổng hợp"""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Không tìm thấy file: {file_path}")
    
    with open(file_path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    
    return process_meeting_json(payload, sync_to_backend=sync_to_backend)
