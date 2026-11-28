import os
import json
import re
import datetime
import requests
from typing import Dict, Any, List, Optional, Tuple, Union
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
BACKEND_URL = os.getenv("BACKEND_URL", "").rstrip("/")


UUID_REGEX = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"

INLINE_ID_PATTERN = re.compile(
    rf"^\[(?:(?:ID|id|transcript_id|transcriptId)\s*[:=]\s*([^\]]+)|({UUID_REGEX}))\]\s*"
)


def _coerce_id_value(raw_id: Any) -> Any:
    """Giữ nguyên int nếu là số nguyên, ngược lại trả string (UUID/string) đã strip."""
    if isinstance(raw_id, bool):
        return str(raw_id)
    if isinstance(raw_id, int):
        return raw_id
    s = str(raw_id).strip()
    if re.fullmatch(r"-?\d+", s):
        try:
            return int(s)
        except ValueError:
            return s
    return s


def _normalize_id_token(token: Any) -> str:
    """Chuẩn hóa token ID từ LLM (ví dụ 'ID:T1', '#T1', '[T1]' -> 'T1', hoặc '[ID:<uuid>]' -> '<uuid>')."""
    s = str(token).strip()
    s = s.strip("[](){}\"' ")
    s = re.sub(r"^(?:ID|id|transcript_id|transcriptId|segment_id|segmentId|#)\s*[:=]?\s*", "", s)
    return s.strip()


def _format_time_val(val: Any) -> str:
    s = str(val).strip()
    return s if s.endswith("s") else f"{s}s"


def extract_structured_transcript(payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """
    Trích xuất transcript và ánh xạ alias ngắn -> ID gốc (UUID/int/str), ví dụ:
      {"T1": "550e8400-e29b-41d4-a716-446655440000", "T2": "..."}
    Việc dùng alias ngắn [T1], [T2], ... trong prompt giúp:
    - Tiết kiệm ~90% token cho UUID dài 36 ký tự khi cuộc họp có nhiều câu.
    - Tránh LLM cục bộ (3B) gõ sai 1-2 ký tự UUID khi trả về nhiều transcript_ids.
    - Sau khi LLM trả về, toàn bộ [T1], [T2]... được ánh xạ ngược sang đúng UUID gốc.

    Hỗ trợ input:
    1. Mảng object `transcripts` / `segments` / `transcriptItems` / `transcript_items` / `transcriptSegments` / `transcript_segments`
    2. Chuỗi `fullTranscriptText` / `full_transcript_text` / `transcript` / `text` (có thể kèm `[ID:<uuid>]`, `[transcript_id:<uuid>]` hoặc `[<uuid>]` ở đầu mỗi dòng)
    """
    alias_to_real_id: Dict[str, Any] = {}
    real_key_to_alias: Dict[str, str] = {}

    def _register_id(raw_tid: Any) -> str:
        real_val = raw_tid.strip() if isinstance(raw_tid, str) else raw_tid
        real_key = str(real_val).strip().lower()
        if real_key in real_key_to_alias:
            return real_key_to_alias[real_key]
        alias = f"T{len(alias_to_real_id) + 1}"
        alias_to_real_id[alias] = real_val
        real_key_to_alias[real_key] = alias
        return alias

    structured_list = (
        payload.get("transcripts")
        or payload.get("segments")
        or payload.get("transcriptItems")
        or payload.get("transcript_items")
        or payload.get("transcriptSegments")
        or payload.get("transcript_segments")
    )

    if isinstance(structured_list, list) and len(structured_list) > 0:
        lines: List[str] = []
        for item in structured_list:
            if not isinstance(item, dict):
                continue

            text = (
                item.get("text")
                or item.get("content")
                or item.get("transcriptText")
                or item.get("transcript_text")
                or item.get("transcript")
                or ""
            )
            text = str(text).strip()
            if not text:
                continue

            raw_tid = None
            for id_key in ("transcriptId", "transcript_id", "id", "audioSegmentId", "audio_segment_id", "segmentId", "segment_id"):
                val = item.get(id_key)
                if val is not None and str(val).strip() != "":
                    raw_tid = val
                    break

            speaker_obj = item.get("speaker")
            if isinstance(speaker_obj, dict):
                speaker = speaker_obj.get("fullName") or speaker_obj.get("full_name") or speaker_obj.get("name") or "Không xác định"
            else:
                speaker = (
                    item.get("speakerName")
                    or item.get("speaker_name")
                    or item.get("fullName")
                    or item.get("full_name")
                    or (speaker_obj if isinstance(speaker_obj, str) else None)
                    or "Không xác định"
                )
            speaker = str(speaker).strip() or "Không xác định"

            start = item.get("startTime") if item.get("startTime") is not None else (
                item.get("start_time") if item.get("start_time") is not None else item.get("start")
            )
            end = item.get("endTime") if item.get("endTime") is not None else (
                item.get("end_time") if item.get("end_time") is not None else item.get("end")
            )

            parts: List[str] = []
            if raw_tid is not None:
                alias = _register_id(raw_tid)
                parts.append(f"[{alias}]")
            if start is not None and end is not None:
                parts.append(f"[{_format_time_val(start)} - {_format_time_val(end)}]")
            elif start is not None:
                parts.append(f"[{_format_time_val(start)}]")

            prefix = " ".join(parts)
            line = f"{prefix} {speaker}: {text}" if prefix else f"{speaker}: {text}"
            lines.append(line)

        if lines:
            return "\n".join(lines), alias_to_real_id

    # Fallback: đọc từ chuỗi fullTranscriptText / transcript / text
    raw_transcript = (
        payload.get("fullTranscriptText")
        or payload.get("full_transcript_text")
        or payload.get("transcript")
        or payload.get("text")
        or ""
    )
    if isinstance(raw_transcript, str) and raw_transcript.strip():
        rewritten_lines: List[str] = []
        for line in raw_transcript.splitlines():
            stripped = line.strip()
            m = INLINE_ID_PATTERN.match(stripped)
            if m:
                tid_str = (m.group(1) or m.group(2) or "").strip()
                if tid_str:
                    alias = _register_id(_coerce_id_value(tid_str))
                    rest = stripped[m.end():].lstrip()
                    rewritten_lines.append(f"[{alias}] {rest}" if rest else f"[{alias}]")
                    continue
            rewritten_lines.append(line)
        return "\n".join(rewritten_lines), alias_to_real_id

    return "", alias_to_real_id


def clean_transcript(text: str) -> str:
    """
    Loại bỏ các dòng lặp liên tiếp, lặp timestamp/nội dung do STT và Diarization sinh ra.
    Giữ nguyên tag [T1] / [ID:...] nếu có.
    Ưu tiên giữ lại dòng có tên người nói xác định thay vì 'Không xác định'.
    """
    if not text:
        return ""

    lines = text.strip().split("\n")
    cleaned_entries = []
    line_pattern = re.compile(
        r"^(?:\[(?:(T\d+)|(?:ID|id|transcript_id|transcriptId)\s*[:=]\s*([^\]]+))\]\s*)?"
        r"(?:\[([\d\.\s\-s]+)\])?\s*([^:\n\[\]]+):\s*(.*)$"
    )

    def _build_raw(tid: str, is_alias: bool, time_str: str, speaker: str, content: str) -> str:
        prefix_parts = []
        if tid:
            prefix_parts.append(f"[{tid}]" if is_alias else f"[ID:{tid}]")
        if time_str:
            prefix_parts.append(f"[{time_str}]")
        prefix = " ".join(prefix_parts)
        return f"{prefix} {speaker}: {content}" if prefix else f"{speaker}: {content}"

    for line in lines:
        line_s = line.strip()
        if not line_s:
            continue

        m = line_pattern.match(line_s)
        if m:
            alias_tag = (m.group(1) or "").strip()
            explicit_tid = (m.group(2) or "").strip()
            is_alias = bool(alias_tag)
            tid = alias_tag or explicit_tid
            time_str = (m.group(3) or "").strip()
            speaker = m.group(4).strip()
            content = m.group(5).strip()

            if cleaned_entries:
                prev = cleaned_entries[-1]
                # Nếu cùng mốc thời gian và cùng nội dung (và cùng tid nếu cả 2 đều có tid)
                same_id_or_missing = (not tid) or (not prev["tid"]) or (prev["tid"] == tid)
                if time_str and prev["time"] == time_str and prev["content"].lower() == content.lower() and same_id_or_missing:
                    chosen_tid = prev["tid"] or tid
                    chosen_is_alias = prev["is_alias"] if prev["tid"] else is_alias
                    if prev["speaker"].lower() in ["không xác định", "unknown", "khong xac dinh"] and speaker.lower() not in ["không xác định", "unknown", "khong xac dinh"]:
                        cleaned_entries[-1] = {
                            "tid": chosen_tid,
                            "is_alias": chosen_is_alias,
                            "time": time_str,
                            "speaker": speaker,
                            "content": content,
                            "raw": _build_raw(chosen_tid, chosen_is_alias, time_str, speaker, content),
                        }
                    elif not prev["tid"] and tid:
                        cleaned_entries[-1]["tid"] = tid
                        cleaned_entries[-1]["is_alias"] = is_alias
                        cleaned_entries[-1]["raw"] = _build_raw(tid, is_alias, time_str, prev["speaker"], content)
                    continue
                # Nếu không có time_str nhưng trùng speaker và content hoàn toàn
                elif not time_str and prev["speaker"] == speaker and prev["content"] == content and same_id_or_missing:
                    continue

            cleaned_entries.append({
                "tid": tid,
                "is_alias": is_alias,
                "time": time_str,
                "speaker": speaker,
                "content": content,
                "raw": _build_raw(tid, is_alias, time_str, speaker, content),
            })
        else:
            if not cleaned_entries or cleaned_entries[-1]["raw"] != line_s:
                cleaned_entries.append({"tid": "", "is_alias": False, "time": "", "speaker": "", "content": line_s, "raw": line_s})

    return "\n".join(e["raw"] for e in cleaned_entries)


def extract_participants_from_payload(payload: Dict[str, Any], transcript: str = "") -> str:
    """Trích xuất danh sách tên người tham gia từ speakers list, structured transcripts hoặc từ nội dung transcript"""
    speakers = payload.get("speakers", [])
    names = []
    ignored_names = {
        "không xác định", "khong xac dinh", "unknown", "speaker",
        "người nói", "nguoi noi", "host", "participant", "ai"
    }

    def _add_name(raw_name: Any):
        if not raw_name or not isinstance(raw_name, str):
            return
        clean_spk = raw_name.strip()
        if not clean_spk or len(clean_spk) > 40:
            return
        if clean_spk.lower() in ignored_names:
            return
        if clean_spk not in names:
            names.append(clean_spk)

    if isinstance(speakers, list):
        for sp in speakers:
            if isinstance(sp, dict):
                name = sp.get("fullName") or (sp.get("speaker", {}).get("fullName") if isinstance(sp.get("speaker"), dict) else None) or sp.get("name")
                _add_name(name)

    structured_list = (
        payload.get("transcripts")
        or payload.get("segments")
        or payload.get("transcriptItems")
        or payload.get("transcript_items")
    )
    if isinstance(structured_list, list):
        for item in structured_list:
            if isinstance(item, dict):
                spk_obj = item.get("speaker")
                if isinstance(spk_obj, dict):
                    _add_name(spk_obj.get("fullName") or spk_obj.get("name"))
                else:
                    _add_name(item.get("speakerName") or item.get("speaker_name") or item.get("fullName") or spk_obj)

    if not transcript:
        transcript = (
            payload.get("fullTranscriptText") or
            payload.get("full_transcript_text") or
            payload.get("transcript") or
            payload.get("text") or
            ""
        )

    if transcript:
        found_speakers = re.findall(
            r"^(?:\[(?:T\d+|(?:ID|id|transcript_id|transcriptId)\s*[:=]\s*[^\]]+)\]\s*)?(?:\[[\d\.\s\-s]+\]\s*)?([^:\n\[\]]+):",
            transcript,
            flags=re.MULTILINE,
        )
        for spk in found_speakers:
            _add_name(spk)

    if names:
        return ", ".join(names)
    return "Chưa xác định"

def fetch_meeting_data_from_backend(audio_upload_id: Union[str, int]) -> Dict[str, Any]:
    """Lấy dữ liệu transcript cuộc họp từ Backend NestJS endpoint (nếu cấu hình)"""
    load_dotenv(override=True)
    current_backend = os.getenv("BACKEND_URL", BACKEND_URL).strip()
    if not current_backend:
        return {}
    base_url = current_backend.split("/meeting-minutes")[0] if "/meeting-minutes" in current_backend else current_backend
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
            "top_p": 0.9,
            "num_ctx": int(os.getenv("OLLAMA_NUM_CTX", 8192)),
            "num_predict": int(os.getenv("OLLAMA_NUM_PREDICT", 4096))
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

def _extract_valid_transcript_ids(
    item: Dict[str, Any],
    valid_id_map: Optional[Dict[str, Any]] = None,
) -> List[Any]:
    """
    Trích xuất, ánh xạ ngược (từ alias [T1], [T2]... hoặc UUID gốc) và lọc danh sách transcript_ids hợp lệ.
    Hỗ trợ số lượng lớn ID, UUID không phân biệt hoa/thường, chuỗi phân tách dấu phẩy/chấm phẩy,
    và dạng khoảng (ví dụ 'T1-T10', 'T1..T10', '1-10', '<uuid1>..<uuid2>').
    Kết quả trả về đúng danh sách UUID/ID gốc, đã khử trùng lặp và giữ đúng thứ tự trong transcript.
    """
    raw_tids = None
    for key in ("transcript_ids", "transcriptIds", "transcript_id", "transcriptId", "segment_ids", "segmentIds"):
        if key in item and item[key] is not None:
            raw_tids = item[key]
            break

    if raw_tids is None:
        raw_tid_list = []
    elif isinstance(raw_tids, list):
        raw_tid_list = raw_tids
    elif isinstance(raw_tids, str):
        raw_tid_list = [part.strip() for part in re.split(r"[,;\n]+", raw_tids) if part.strip()]
    else:
        raw_tid_list = [raw_tids]

    if not valid_id_map:
        # Đầu vào không có transcript ID nào -> không nhận ID bịa đặt từ LLM
        return []

    ordered_values = list(valid_id_map.values())
    lookup_index: Dict[str, int] = {}
    for idx, (alias_key, real_val) in enumerate(valid_id_map.items()):
        alias_l = str(alias_key).strip().lower()
        real_l = str(real_val).strip().lower()
        lookup_index[alias_l] = idx
        lookup_index[real_l] = idx
        # Nếu alias dạng T1, T2... cho phép match cả số thuần '1', '2' khi LLM quên chữ 'T'
        if re.fullmatch(r"t\d+", alias_l):
            num_part = alias_l[1:]
            if num_part not in lookup_index:
                lookup_index[num_part] = idx

    matched_indices = set()

    def _resolve_single(tok: str) -> Optional[int]:
        return lookup_index.get(tok.lower())

    def _collect_token(raw_val: Any):
        if isinstance(raw_val, list):
            for sub in raw_val:
                _collect_token(sub)
            return

        if isinstance(raw_val, str) and ("," in raw_val or ";" in raw_val):
            for part in re.split(r"[,;\n]+", raw_val):
                if part.strip():
                    _collect_token(part)
            return

        tok = _normalize_id_token(raw_val)
        if not tok:
            return

        # 1. Khớp trực tiếp trước (đảm bảo UUID có dấu '-' không bao giờ bị tách nhầm)
        direct_idx = _resolve_single(tok)
        if direct_idx is not None:
            matched_indices.add(direct_idx)
            return

        # 2. Hỗ trợ mở rộng dạng khoảng khi LLM gộp nhiều ID liên tiếp:
        #    'T1-T15', 'T1..T15', 'T1 - T15', 'T1 đến T15', '<uuid1>..<uuid2>', '<uuid1> - <uuid2>'
        candidate_pairs = []
        for sep_pattern in (r"\.\.", r"\s*(?:–|—)\s*", r"\s+(?:to|đến)\s+", r"\s+-\s+"):
            parts = re.split(sep_pattern, tok, maxsplit=1, flags=re.IGNORECASE)
            if len(parts) == 2:
                candidate_pairs.append((parts[0], parts[1]))
                break
        if not candidate_pairs and "-" in tok:
            for m_dash in re.finditer(r"-", tok):
                pos = m_dash.start()
                candidate_pairs.append((tok[:pos], tok[pos + 1:]))

        for raw_start, raw_end in candidate_pairs:
            i1 = _resolve_single(_normalize_id_token(raw_start))
            i2 = _resolve_single(_normalize_id_token(raw_end))
            if i1 is not None and i2 is not None and i1 <= i2:
                for idx in range(i1, i2 + 1):
                    matched_indices.add(idx)
                break

    for tid in raw_tid_list:
        _collect_token(tid)

    return [ordered_values[idx] for idx in sorted(matched_indices)]


def normalize_key_decisions(
    raw_decisions: Any,
    valid_id_map: Optional[Dict[str, Any]] = None,
    participants: str = "",
    now_iso: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Chuẩn hóa danh sách key_decisions thành mảng các object dạng bảng giống action_items:
    Mỗi phần tử tối thiểu có: description, transcript_ids (+ decided_by, status, created_at).
    """
    if not now_iso:
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    if not raw_decisions:
        return []

    if isinstance(raw_decisions, str):
        text = raw_decisions.strip()
        items = [{"description": text, "transcript_ids": []}] if text else []
    elif isinstance(raw_decisions, dict):
        items = [raw_decisions]
    elif isinstance(raw_decisions, list):
        items = raw_decisions
    else:
        return []

    normalized: List[Dict[str, Any]] = []
    default_decider = participants.split(",")[0].strip() if participants and participants != "Chưa xác định" else "Nhóm"

    for item in items:
        if isinstance(item, str):
            desc = item.strip()
            if not desc:
                continue
            normalized.append({
                "description": desc,
                "transcript_ids": [],
                "decided_by": default_decider,
                "status": "approved",
                "created_at": now_iso,
            })
            continue

        if not isinstance(item, dict):
            continue

        desc = (
            item.get("description")
            or item.get("decision")
            or item.get("title")
            or item.get("content")
            or ""
        )
        desc = str(desc).strip()
        if not desc:
            continue

        clean_tids = _extract_valid_transcript_ids(item, valid_id_map)

        decided_by = (
            item.get("decided_by")
            or item.get("decidedBy")
            or item.get("person_responsible")
            or item.get("personResponsible")
            or default_decider
        )
        status = item.get("status") or "approved"
        created_at = item.get("created_at") or item.get("createdAt") or now_iso

        normalized.append({
            "description": desc,
            "transcript_ids": clean_tids,
            "decided_by": str(decided_by).strip() if decided_by else default_decider,
            "status": str(status).strip() if status else "approved",
            "created_at": created_at,
        })

    return normalized


def normalize_action_items(
    raw_items: Any,
    valid_id_map: Optional[Dict[str, Any]] = None,
    participants: str = "",
    now_iso: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Chuẩn hóa danh sách action_items thành mảng các object dạng bảng:
    Mỗi phần tử gồm: description, transcript_ids, start_time, deadline, status, person_responsible, created_at.
    """
    if not now_iso:
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    if not raw_items:
        return []

    if isinstance(raw_items, str):
        text = raw_items.strip()
        items = [{"description": text, "transcript_ids": []}] if text else []
    elif isinstance(raw_items, dict):
        items = [raw_items]
    elif isinstance(raw_items, list):
        items = raw_items
    else:
        return []

    normalized: List[Dict[str, Any]] = []
    default_owner = participants.split(",")[0].strip() if participants and participants != "Chưa xác định" else "Nhóm"

    for item in items:
        if isinstance(item, str):
            desc = item.strip()
            if not desc:
                continue
            normalized.append({
                "description": desc,
                "transcript_ids": [],
                "start_time": None,
                "deadline": "Chưa xác định",
                "status": "pending",
                "person_responsible": default_owner,
                "created_at": now_iso,
            })
            continue

        if not isinstance(item, dict):
            continue

        desc = (
            item.get("description")
            or item.get("task")
            or item.get("title")
            or item.get("content")
            or ""
        )
        desc = str(desc).strip()
        if not desc:
            continue

        clean_tids = _extract_valid_transcript_ids(item, valid_id_map)
        start_time = item.get("start_time") if item.get("start_time") is not None else item.get("startTime")
        deadline = item.get("deadline")
        status = item.get("status") or "pending"
        person_responsible = (
            item.get("person_responsible")
            or item.get("personResponsible")
            or default_owner
        )
        created_at = item.get("created_at") or item.get("createdAt") or now_iso

        normalized.append({
            "description": desc,
            "transcript_ids": clean_tids,
            "start_time": start_time,
            "deadline": deadline,
            "status": str(status).strip() if status else "pending",
            "person_responsible": str(person_responsible).strip() if person_responsible else default_owner,
            "created_at": created_at,
        })

    return normalized


def generate_meeting_analysis(
    audio_upload_id: Union[str, int, None],
    participants: str,
    transcript: str,
    valid_id_map: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Prompt LLM để trích xuất đầy đủ meeting_minutes, key_decisions và action_items theo schema Database:
    Bảng meeting_minutes: id, audio_upload_id, generated_at, title, participants, summary, conclusions, status
    Bảng key_decisions:   id, meeting_minutes_id, description, transcript_ids, decided_by, status, created_at
    Bảng action_items:    id, meeting_minutes_id, description, transcript_ids, start_time, deadline, status, created_at, person_responsible
    """
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    cleaned_trans = clean_transcript(transcript)

    has_ids = bool(valid_id_map)
    sample_ids_json = json.dumps(list(valid_id_map.keys())[:4], ensure_ascii=False) if has_ids else "[]"
    audio_upload_id_json = json.dumps(audio_upload_id, ensure_ascii=False)
    transcript_id_guideline = (
        "   - Danh sách mã transcript liên quan (transcript_ids): liệt kê ĐẦY ĐỦ TẤT CẢ các mã [T1], [T2], ... (ghi dạng \"T1\", \"T2\", ...) xuất hiện ở đầu dòng trong toàn bộ transcript có liên quan đến mục này (từ lúc đề xuất, thảo luận, làm rõ, phản biện cho đến lúc chốt/giao việc — một mục có thể có RẤT NHIỀU mã, không giới hạn số lượng). CHỈ chọn các mã thực sự có trong transcript, TUYỆT ĐỐI KHÔNG tự bịa mã và KHÔNG rút gọn bằng dấu '...'."
        if has_ids
        else "   - Danh sách mã transcript liên quan (transcript_ids): trả về mảng rỗng [] vì transcript đầu vào không kèm mã ID."
    )

    user_prompt = f"""Dưới đây là toàn bộ thông tin và nội dung chuyển âm (transcript) của một cuộc họp:

- Audio Upload ID: {audio_upload_id}
- Danh sách người tham gia (Participants): {participants}
- Nội dung Transcript chi tiết:
\"\"\"
{cleaned_trans}
\"\"\"

HƯỚNG DẪN PHÂN TÍCH:
1. Đọc kỹ toàn bộ transcript để nắm rõ chủ đề thực tế của cuộc họp và vai trò của từng người tham gia ({participants}).
2. Tóm tắt chi tiết, trung thực và khách quan toàn bộ diễn biến cuộc họp theo đúng nội dung transcript (những gì người tham gia đã trình bày, trao đổi, thảo luận, thắc mắc và giải đáp) và đưa ra kết luận chung (conclusions).
3. Trích xuất danh sách các quyết định chính (key_decisions) dưới dạng MẢNG CÁC OBJECT (mỗi quyết định là 1 phần tử riêng biệt trong mảng):
   - Mô tả quyết định (description): nêu rõ quyết định cụ thể đã được thống nhất hoặc đưa ra trong cuộc họp.
{transcript_id_guideline}
   - Người quyết định (decided_by): lấy đúng tên người tham gia hoặc nhóm từ danh sách ({participants}).
4. Trích xuất danh sách các nhiệm vụ/công việc cần làm (action_items) dựa trên ĐÚNG nội dung thảo luận trong cuộc họp:
   - Mô tả công việc (description): cụ thể, rõ ràng theo đúng những gì được yêu cầu trong cuộc họp.
{transcript_id_guideline}
   - Ghi rõ ai chịu trách nhiệm (person_responsible: lấy đúng tên người tham gia phù hợp trong danh sách: {participants}).
   - Hạn chót (deadline): chỉ ghi nếu trong cuộc họp có đề cập rõ mốc thời gian (nếu không có thì ghi rõ 'Chưa xác định', TUYỆT ĐỐI KHÔNG TỰ BỊA ĐẶT thời gian hay hạn chót nếu không có trong transcript).

YÊU CẦU ĐỊNH DẠNG:
Trả về DUY NHẤT một đối tượng JSON (không bọc trong markdown hay viết thêm bất kỳ chữ nào bên ngoài) tuân thủ chính xác cấu trúc sau:
{{
  "meeting_minutes": {{
    "audio_upload_id": {audio_upload_id_json},
    "generated_at": "{now_iso}",
    "title": "Tiêu đề cuộc họp chuyên nghiệp, súc tích, phản ánh đúng chủ đề thảo luận",
    "participants": "{participants}",
    "summary": "Tóm tắt chi tiết, mạch lạc toàn bộ nội dung cuộc họp",
    "conclusions": "Kết luận cuộc họp và đánh giá chung",
    "status": "completed"
  }},
  "key_decisions": [
    {{
      "description": "Mô tả cụ thể quyết định chính đã được thống nhất",
      "transcript_ids": {sample_ids_json},
      "decided_by": "Họ tên người hoặc nhóm đưa ra quyết định",
      "status": "approved",
      "created_at": "{now_iso}"
    }}
  ],
  "action_items": [
    {{
      "description": "Mô tả cụ thể nhiệm vụ cần làm",
      "transcript_ids": {sample_ids_json},
      "start_time": null,
      "deadline": "Thời hạn hoàn thành nếu có nhắc đến trong họp, hoặc 'Chưa xác định'",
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

    meeting_minutes = parsed.get("meeting_minutes") or parsed.get("meetingMinutes") or {}
    if not isinstance(meeting_minutes, dict):
        meeting_minutes = {}

    # Tách key_decisions thành mảng object riêng giống action_items (hỗ trợ fallback nếu LLM đặt bên trong meeting_minutes)
    raw_key_decisions = (
        parsed.get("key_decisions")
        if parsed.get("key_decisions") is not None
        else parsed.get("keyDecisions")
    )
    if raw_key_decisions is None:
        raw_key_decisions = meeting_minutes.get("key_decisions") or meeting_minutes.get("keyDecisions")

    # Loại bỏ key_decisions khỏi meeting_minutes để tách bảng độc lập giống action_items
    meeting_minutes.pop("key_decisions", None)
    meeting_minutes.pop("keyDecisions", None)

    key_decisions = normalize_key_decisions(
        raw_key_decisions,
        valid_id_map=valid_id_map,
        participants=participants,
        now_iso=now_iso,
    )

    raw_action_items = (
        parsed.get("action_items")
        if parsed.get("action_items") is not None
        else parsed.get("actionItems")
    )
    action_items = normalize_action_items(
        raw_action_items,
        valid_id_map=valid_id_map,
        participants=participants,
        now_iso=now_iso,
    )

    # Chuẩn hoá các trường bắt buộc của meeting_minutes (chỉ giữ snake_case)
    meeting_minutes["audio_upload_id"] = audio_upload_id
    meeting_minutes.pop("audioUploadId", None)
    if not meeting_minutes.get("generated_at"):
        meeting_minutes["generated_at"] = meeting_minutes.pop("generatedAt", None) or now_iso
    else:
        meeting_minutes.pop("generatedAt", None)
    if not meeting_minutes.get("participants"):
        meeting_minutes["participants"] = participants
    if not meeting_minutes.get("status"):
        meeting_minutes["status"] = "completed"

    return {
        "success": True,
        "audio_upload_id": audio_upload_id,
        "meeting_minutes": meeting_minutes,
        "key_decisions": key_decisions,
        "action_items": action_items
    }


def send_to_backend(
    audio_upload_id: Union[str, int, None],
    meeting_minutes: Dict[str, Any],
    action_items: List[Dict[str, Any]],
    key_decisions: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Gửi toàn bộ kết quả (meeting_minutes, key_decisions và action_items) về BACKEND_URL duy nhất
    """
    formatted_action_items = []
    for item in action_items:
        tids = item.get("transcript_ids") if item.get("transcript_ids") is not None else item.get("transcriptIds", [])
        if not isinstance(tids, list):
            tids = [tids] if tids is not None else []
        formatted_action_items.append({
            "description": item.get("description", ""),
            "transcript_ids": tids,
            "start_time": item.get("start_time") if item.get("start_time") is not None else item.get("startTime"),
            "deadline": item.get("deadline"),
            "status": item.get("status", "pending"),
            "person_responsible": item.get("person_responsible") or item.get("personResponsible", ""),
            "created_at": item.get("created_at") or item.get("createdAt"),
        })

    formatted_key_decisions = []
    for item in (key_decisions or []):
        tids = item.get("transcript_ids") if item.get("transcript_ids") is not None else item.get("transcriptIds", [])
        if not isinstance(tids, list):
            tids = [tids] if tids is not None else []
        formatted_key_decisions.append({
            "description": item.get("description", ""),
            "transcript_ids": tids,
            "decided_by": item.get("decided_by") or item.get("decidedBy", ""),
            "status": item.get("status", "approved"),
            "created_at": item.get("created_at") or item.get("createdAt"),
        })

    callback_payload = {
        "audio_upload_id": audio_upload_id,
        "title": meeting_minutes.get("title", ""),
        "participants": meeting_minutes.get("participants", ""),
        "summary": meeting_minutes.get("summary", ""),
        "conclusions": meeting_minutes.get("conclusions", ""),
        "status": meeting_minutes.get("status", "completed"),
        "key_decisions": formatted_key_decisions,
        "action_items": formatted_action_items,
    }

    load_dotenv(override=True)
    target_backend_url = os.getenv("BACKEND_URL", BACKEND_URL).strip()
    if not target_backend_url:
        print("[-] Không cấu hình BACKEND_URL, bỏ qua bước gọi HTTP callback.")
        return {"success": True, "skipped": True}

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
    1. Trích xuất thông tin: audioUploadId, speakers, transcripts/segments hoặc fullTranscriptText
    2. Chạy LLM phân tích, tổng hợp meeting_minutes, key_decisions và action_items
    3. Tùy chọn đồng bộ kết quả về Backend NestJS
    4. Trả về kết quả JSON đầy đủ
    """
    audio_upload_id = (
        payload.get("audioUploadId") or
        payload.get("audio_upload_id") or
        (payload.get("audioUpload", {}).get("id") if isinstance(payload.get("audioUpload"), dict) else None) or
        payload.get("id") or
        0
    )

    transcript, valid_id_map = extract_structured_transcript(payload)

    # Nếu chỉ nhận được audioUploadId mà không có transcript, thử fetch từ backend
    if not transcript and audio_upload_id:
        try:
            backend_data = fetch_meeting_data_from_backend(audio_upload_id)
            if isinstance(backend_data, dict):
                transcript, valid_id_map = extract_structured_transcript(backend_data)
                if not payload.get("speakers") and backend_data.get("speakers"):
                    payload["speakers"] = backend_data.get("speakers", [])
        except Exception as e:
            print(f"[!] Không thể lấy transcript từ backend cho ID {audio_upload_id}: {e}")

    if not transcript:
        raise ValueError("Dữ liệu JSON không chứa 'fullTranscriptText' hoặc 'transcripts'/'segments' hợp lệ để phân tích!")

    participants = extract_participants_from_payload(payload, transcript=transcript)

    print(f"\n{'='*65}")
    print(f"[*] [LLM] NHẬN ĐƯỢC YÊU CẦU PHÂN TÍCH CUỘC HỌP | Audio Upload ID: {audio_upload_id}")
    print(f"[*] Người tham gia: {participants}")
    print(f"[*] Số transcript IDs nhận diện được: {len(valid_id_map)}")
    print(f"[*] Độ dài Transcript: {len(transcript)} ký tự")
    print(f"{'-'*65}")
    print(f"[📜] NỘI DUNG TRANSCRIPT NHẬN ĐƯỢC:\n")
    print(transcript.strip())
    print(f"\n{'='*65}\n")

    analysis_result = generate_meeting_analysis(
        audio_upload_id=audio_upload_id,
        participants=participants,
        transcript=transcript,
        valid_id_map=valid_id_map,
    )

    meeting_min = analysis_result.get("meeting_minutes", {})
    key_decisions_list = analysis_result.get("key_decisions", [])
    action_items_list = analysis_result.get("action_items", [])

    print(f"\n{'-'*65}")
    print(f"[📝] KẾT QUẢ TỔNG HỢP CUỘC HỌP (Audio Upload ID: {audio_upload_id}):")
    print(f"[*] Tiêu đề: {meeting_min.get('title')}")
    print(f"[*] Tóm tắt (Summary):\n    {meeting_min.get('summary')}")
    print(f"[*] Quyết định chính ({len(key_decisions_list)} Key Decisions):")
    for idx, dec in enumerate(key_decisions_list, 1):
        tids = dec.get("transcript_ids", [])
        decider = dec.get("decided_by") or "Nhóm"
        print(f"    {idx}. [{dec.get('status', 'approved')}] {dec.get('description')} (Người QĐ: {decider} | Transcript IDs: {tids})")
    print(f"[*] Kết luận (Conclusions):\n    {meeting_min.get('conclusions')}")
    print(f"[*] Danh sách nhiệm vụ ({len(action_items_list)} Action Items):")
    for idx, act in enumerate(action_items_list, 1):
        deadline = act.get('deadline') or 'Không rõ'
        responsible = act.get('person_responsible') or 'Chưa phân công'
        tids = act.get('transcript_ids', [])
        print(f"    {idx}. [{act.get('status', 'pending')}] {act.get('description')} (Hạn: {deadline} | Người làm: {responsible} | Transcript IDs: {tids})")
    print(f"{'-'*65}\n")

    backend_sync_result = None
    if sync_to_backend:
        backend_sync_result = send_to_backend(
            audio_upload_id=audio_upload_id,
            meeting_minutes=analysis_result["meeting_minutes"],
            action_items=analysis_result["action_items"],
            key_decisions=analysis_result["key_decisions"],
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
