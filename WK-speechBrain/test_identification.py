import torch
from speech_utils import identify_speaker_from_embedding, compute_cosine_similarity

def test_speaker_matching():
    print("[*] Bắt đầu kiểm tra logic nhận diện Speaker...")
    
    # Tạo 3 vector giả lập cho 3 speakers (192 chiều)
    torch.manual_seed(42)
    vec_speaker_1 = torch.randn(192).tolist()
    vec_speaker_2 = torch.randn(192).tolist()
    vec_speaker_3 = torch.randn(192).tolist()
    
    # Đoạn audio cần nhận diện thực chất là của Speaker 2 nhưng có chút nhiễu nhẹ
    noise = (torch.randn(192) * 0.05).tolist()
    target_vec = [v + n for v, n in zip(vec_speaker_2, noise)]
    
    candidates = [
        ("Speaker_1", [vec_speaker_1]),
        ("Speaker_2", [vec_speaker_2]),
        ("Speaker_3", [vec_speaker_3]),
    ]
    
    result = identify_speaker_from_embedding(target_vec, candidates, threshold=0.25)
    print("\n[+] Kết quả nhận diện:")
    print(f"  - Người được chọn: {result['best_speaker_id']}")
    print(f"  - Độ tương đồng: {result['best_score']}")
    print(f"  - Khớp ngưỡng (> 0.25): {result['is_matched']}")
    print(f"  - Bảng xếp hạng: {result['ranking']}")
    
    assert result["best_speaker_id"] == "Speaker_2", f"Sai speaker: {result['best_speaker_id']}"
    assert result["best_score"] > 0.9, f"Điểm tương đồng quá thấp: {result['best_score']}"
    assert result["is_matched"] is True
    print("\n[v] TEST LOGIC NHẬN DIỆN SPEAKER THÀNH CÔNG RỰC RỠ!")

if __name__ == "__main__":
    test_speaker_matching()
