import os
import time
import torch
from typing import List, Dict, Any, Optional, Union
from dotenv import load_dotenv

load_dotenv()

# Model cấu hình từ .env
EMBEDDING_MODEL_NAME = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")
NORMALIZE_EMBEDDINGS = os.getenv("NORMALIZE_EMBEDDINGS", "True").lower() in ("true", "1", "yes")
DEVICE_CONFIG = os.getenv("DEVICE", "auto").lower()

_model_instance = None


def get_device() -> str:
    """Tự động phát hiện thiết bị phù hợp (cuda, mps trên Mac, hoặc cpu)."""
    if DEVICE_CONFIG != "auto":
        return DEVICE_CONFIG
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def load_embedding_model():
    """Nạp và cache mô hình SentenceTransformer singleton."""
    global _model_instance
    if _model_instance is None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:
            raise ImportError(
                "Chưa cài đặt thư viện 'sentence-transformers'. "
                "Vui lòng chạy: pip install sentence-transformers"
            ) from e

        device = get_device()
        print(f"[*] [Embedding Utils] Đang nạp mô hình: {EMBEDDING_MODEL_NAME} trên thiết bị: {device.upper()}...")
        _model_instance = SentenceTransformer(EMBEDDING_MODEL_NAME, device=device)
        print(f"[v] [Embedding Utils] Nạp mô hình {EMBEDDING_MODEL_NAME} thành công!")
    return _model_instance


def get_text_embedding(text: str) -> List[float]:
    """Sinh vector embedding cho một chuỗi văn bản đơn."""
    if not text or not str(text).strip():
        # Trả về rỗng hoặc vector 0 tùy ngữ cảnh, ở đây sinh từ chuỗi rỗng
        text = ""
    model = load_embedding_model()
    emb = model.encode(
        text,
        normalize_embeddings=NORMALIZE_EMBEDDINGS,
        convert_to_numpy=True
    )
    return emb.tolist()


def get_batch_embeddings(texts: List[str], batch_size: int = 32) -> List[List[float]]:
    """Sinh vector embedding cho một danh sách chuỗi văn bản (batching)."""
    if not texts:
        return []
    clean_texts = [t if (t and str(t).strip()) else "" for t in texts]
    model = load_embedding_model()
    embeddings = model.encode(
        clean_texts,
        batch_size=batch_size,
        normalize_embeddings=NORMALIZE_EMBEDDINGS,
        convert_to_numpy=True,
        show_progress_bar=False
    )
    return embeddings.tolist()


def extract_text_from_item(item: Any) -> str:
    """Trích xuất text từ các key phổ biến trong object."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return (
            item.get("text")
            or item.get("transcript")
            or item.get("transcriptText")
            or item.get("transcript_text")
            or item.get("content")
            or item.get("transcription")
            or ""
        )
    return ""


def process_transcript_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Xử lý message RabbitMQ chứa thông tin transcript và tạo embedding.
    Hỗ trợ 3 trường hợp:
    1. BATCH SEGMENTS: data chứa mảng `segments` hoặc `results`
    2. SINGLE SEGMENT / TEXT: data chứa `text`, `transcript`, hoặc `audioSegmentId`
    3. LIST OF TEXTS: data chứa mảng `texts`
    """
    model = load_embedding_model()
    dim = model.get_embedding_dimension() if hasattr(model, "get_embedding_dimension") else model.get_sentence_embedding_dimension()

    audio_upload_id = (
        data.get("audioUploadId")
        or data.get("audio_upload_id")
        or data.get("taskId")
        or data.get("correlationId")
        or (data.get("audioSegment", {}).get("audioUploadId") if isinstance(data.get("audioSegment"), dict) else None)
    )
    meeting_id = data.get("meetingId") or data.get("meeting_id")
    task_id = str(data.get("taskId") or data.get("correlationId") or audio_upload_id or "")
    correlation_id = data.get("correlationId") or task_id or audio_upload_id

    # Base payload giữ lại các thông tin chung
    base_response = {
        "status": "success",
        "success": True,
        "audioUploadId": audio_upload_id,
        "audio_upload_id": audio_upload_id,
        "meetingId": meeting_id,
        "meeting_id": meeting_id,
        "taskId": task_id,
        "task_id": task_id,
        "correlationId": correlation_id,
        "model": EMBEDDING_MODEL_NAME,
        "dimension": dim,
        "normalized": NORMALIZE_EMBEDDINGS,
        "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    }

    # =========================================================================
    # TRƯỜNG HỢP 1: BATCH SEGMENTS (Danh sách các phân đoạn transcript)
    # =========================================================================
    segments_list = data.get("segments") or data.get("results")
    if isinstance(segments_list, list) and len(segments_list) > 0:
        texts_to_encode = []
        for seg in segments_list:
            t = extract_text_from_item(seg)
            texts_to_encode.append(t)

        total_s = len(segments_list)
        print(f"[*] [Embedding Utils] Bắt đầu mã hóa batch {total_s} segments qua model {EMBEDDING_MODEL_NAME}...", flush=True)

        # Batch encode toàn bộ segments cùng một lúc để tối ưu GPU/CPU
        segment_embeddings = get_batch_embeddings(texts_to_encode)

        processed_segments = []
        for idx, seg in enumerate(segments_list):
            seg_dict = dict(seg) if isinstance(seg, dict) else {"text": str(seg)}
            seg_id = (
                seg_dict.get("id")
                or seg_dict.get("segmentId")
                or seg_dict.get("audioSegmentId")
                or f"seg_{idx}"
            )
            seg_text = texts_to_encode[idx]
            preview = (seg_text[:45] + "...") if len(seg_text) > 45 else seg_text
            spk = seg_dict.get("speaker") or seg_dict.get("person") or seg_dict.get("fullName") or ""
            spk_info = f" ({spk})" if spk else ""

            # Hiển thị toàn bộ từng segment ra terminal
            print(f"    ├── [{idx+1}/{total_s}] Seg '{seg_id}'{spk_info}: \"{preview}\" -> Vector {dim}-dim", flush=True)


            seg_dict["id"] = seg_id
            seg_dict["segmentId"] = seg_id
            seg_dict["audioSegmentId"] = seg_dict.get("audioSegmentId") or seg_id
            seg_dict["embedding"] = segment_embeddings[idx]
            seg_dict["dimension"] = dim
            processed_segments.append(seg_dict)

        base_response["totalSegments"] = len(processed_segments)
        base_response["total_segments"] = len(processed_segments)
        base_response["segments"] = processed_segments
        base_response["results"] = processed_segments

        # Nếu có full transcript (toàn bộ cuộc họp), tính luôn full embedding
        full_text = (
            data.get("fullTranscriptText")
            or data.get("full_transcript_text")
            or data.get("fullText")
            or data.get("full_text")
        )
        if not full_text:
            # Tạo full text từ nối các đoạn có nội dung
            valid_texts = [t for t in texts_to_encode if t.strip()]
            if valid_texts:
                full_text = " ".join(valid_texts)

        if full_text:
            print(f"[*] [Embedding Utils] Đang mã hóa Full Transcript (Tổng {len(full_text)} ký tự)...", flush=True)
            base_response["fullTranscriptText"] = full_text
            base_response["full_transcript_text"] = full_text
            base_response["fullEmbedding"] = get_text_embedding(full_text)
            base_response["embedding"] = base_response["fullEmbedding"]
            print(f"[v] [Embedding Utils] Hoàn tất mã hóa Full Transcript ({dim}-dim)", flush=True)

        # Copy các metadata khác từ request nếu chưa có
        for k, v in data.items():
            if k not in base_response and k not in ["segments", "results"]:
                base_response[k] = v

        return base_response

    # =========================================================================
    # TRƯỜNG HỢP 2: DANH SÁCH TEXT THUẦN (texts: ["câu 1", "câu 2"])
    # =========================================================================
    texts_list = data.get("texts") or data.get("sentences")
    if isinstance(texts_list, list) and len(texts_list) > 0:
        print(f"[*] [Embedding Utils] Đang mã hóa {len(texts_list)} câu text thuần...", flush=True)
        embeddings = get_batch_embeddings(texts_list)
        base_response["totalTexts"] = len(texts_list)
        base_response["texts"] = texts_list
        base_response["embeddings"] = embeddings
        print(f"[v] [Embedding Utils] Đã tạo xong {len(embeddings)} vectors ({dim}-dim)", flush=True)
        return base_response

    # =========================================================================
    # TRƯỜNG HỢP 3: SINGLE TEXT / SINGLE SEGMENT
    # =========================================================================
    text = extract_text_from_item(data)
    audio_segment_id = (
        data.get("audioSegmentId")
        or data.get("audio_segment_id")
        or data.get("segmentId")
        or data.get("segment_id")
        or data.get("id")
        or (data.get("audioSegment", {}).get("id") if isinstance(data.get("audioSegment"), dict) else None)
    )

    preview = (text[:60] + "...") if len(text) > 60 else text
    print(f"[*] [Embedding Utils] Đang mã hóa single text: \"{preview}\"", flush=True)
    embedding = get_text_embedding(text)
    print(f"[v] [Embedding Utils] Sinh thành công vector {dim}-dim", flush=True)

    base_response["audioSegmentId"] = audio_segment_id
    base_response["audio_segment_id"] = audio_segment_id
    base_response["segmentId"] = audio_segment_id
    base_response["segment_id"] = audio_segment_id
    base_response["text"] = text
    base_response["transcript"] = text
    base_response["transcriptText"] = text
    base_response["embedding"] = embedding


    # Copy metadata khác
    for k, v in data.items():
        if k not in base_response:
            base_response[k] = v

    return base_response
