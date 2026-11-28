import os
import sys
import json
from llm_utils import process_meeting_json_file, process_meeting_json

def main():
    json_path = sys.argv[1] if len(sys.argv) > 1 else "sample_meeting.json"
    if not os.path.exists(json_path):
        print(f"[!] Không tìm thấy file: {json_path}")
        sys.exit(1)

    print(f"[*] Đang đọc dữ liệu từ file: {json_path}")
    result = process_meeting_json_file(json_path, sync_to_backend=False)

    minutes = result.get("meeting_minutes", {})
    decisions = result.get("key_decisions", [])
    actions = result.get("action_items", [])

    print("\n" + "="*70)
    print("                 BIÊN BẢN CUỘC HỌP (MEETING MINUTES)                 ")
    print("="*70)
    print(f"• Tiêu đề (Title):           {minutes.get('title')}")
    print(f"• Audio Upload ID:           {minutes.get('audio_upload_id')}")
    print(f"• Thời điểm tạo:             {minutes.get('generated_at')}")
    print(f"• Người tham gia:            {minutes.get('participants')}")
    print(f"• Trạng thái biên bản:       {minutes.get('status')}")
    print("-" * 70)
    print("• TÓM TẮT CUỘC HỌP (Summary):")
    print(f"  {minutes.get('summary')}")
    print("-" * 70)
    print("• KẾT LUẬN (Conclusions):")
    print(f"  {minutes.get('conclusions')}")
    print("="*70)
    print(f"          QUYẾT ĐỊNH CHÍNH (KEY DECISIONS: {len(decisions)})         ")
    print("="*70)

    for idx, dec in enumerate(decisions, 1):
        print(f"[{idx}] {dec.get('description')}")
        print(f"    - Transcript IDs liên quan: {dec.get('transcript_ids', [])}")
        print(f"    - Người quyết định:         {dec.get('decided_by') or 'Nhóm'}")
        print(f"    - Trạng thái:               {dec.get('status')}")
        print(f"    - Ngày tạo:                 {dec.get('created_at')}")
        print()

    print("="*70)
    print(f"          DANH SÁCH NHIỆM VỤ CẦN LÀM (ACTION ITEMS: {len(actions)})         ")
    print("="*70)

    for idx, act in enumerate(actions, 1):
        print(f"[{idx}] {act.get('description')}")
        print(f"    - Transcript IDs liên quan: {act.get('transcript_ids', [])}")
        print(f"    - Người chịu trách nhiệm: {act.get('person_responsible')}")
        print(f"    - Thời hạn (Deadline):    {act.get('deadline') or 'Chưa xác định'}")
        print(f"    - Bắt đầu (Start Time):   {act.get('start_time') or 'Ngay sau cuộc họp'}")
        print(f"    - Trạng thái:             {act.get('status')}")
        print(f"    - Ngày tạo:               {act.get('created_at')}")
        print()

    output_file = "output_meeting_summary.json"
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"[v] Đã lưu kết quả JSON đầy đủ vào: {output_file}\n")

if __name__ == "__main__":
    main()
