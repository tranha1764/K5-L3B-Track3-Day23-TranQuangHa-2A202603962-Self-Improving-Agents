import json
import shutil
from dataclasses import asdict
from pathlib import Path

from harness.contracts import atomic_text
# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record

# Chỉ giữ 4 trường tóm tắt hợp lệ cho mỗi event khi gửi vào proposer
_EVENT_FIELDS = ("suite", "passed", "attempt", "failed_tags")


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if type(max_cards) is not int or max_cards < 0:
        raise ValueError("max_cards phải là số nguyên không âm")

    # Kiểm tra toàn bộ danh sách cụm đầu vào để chặn rò rỉ dữ liệu ngoài tập dev
    for cluster in clusters:
        if not isinstance(cluster, dict) or cluster.get("split") != "dev":
            raise ValueError("Proposer chỉ được nhận cụm thuộc split dev")
        for item in cluster.get("evidence", []):
            if isinstance(item, dict) and item.get("split", "dev") != "dev":
                raise ValueError("Evidence trong cụm phải thuộc split dev")

    # Chỉ lấy tối đa min(3, max_cards) cụm đầu theo đúng thứ tự nhận vào
    selected = clusters[: min(3, max_cards)]
    cards: list[dict] = []
    for cluster in selected:
        redacted_events: list[dict] = []
        for item in cluster.get("evidence", []):
            if not isinstance(item, dict):
                continue
            raw_event = item.get("event")
            if not isinstance(raw_event, dict):
                continue
            # Chỉ giữ các trường tóm tắt an toàn, loại bỏ mọi khóa ẩn/ngoài danh sách
            redacted = {field: raw_event[field] for field in _EVENT_FIELDS if field in raw_event}
            if redacted:
                redacted_events.append(redacted)

        task_ids = cluster.get("task_ids", [])
        cards.append(
            {
                "key": cluster["key"],
                "count": len(task_ids) if isinstance(task_ids, list) else 0,
                "events": redacted_events,
            }
        )

    # Thu thập bề mặt cấu hình cho phép của snapshot v0
    config_root = Path(config_dir)
    config: dict[str, str] = {}
    prompt_path = config_root / "system_prompt.md"
    if prompt_path.is_file():
        config["system_prompt.md"] = prompt_path.read_text(encoding="utf-8")

    skills_dir = config_root / "skills"
    if skills_dir.is_dir():
        for skill_file in sorted(skills_dir.glob("*.md")):
            if skill_file.is_file():
                config[f"skills/{skill_file.name}"] = skill_file.read_text(encoding="utf-8")

    memory_path = config_root / "memory.jsonl"
    if memory_path.is_file():
        config["memory.jsonl"] = memory_path.read_text(encoding="utf-8")

    payload = {"split": "dev", "cards": cards, "config": config}
    return [
        {
            "role": "system",
            "content": (
                "Propose exactly one configuration improvement from dev failure cards. "
                "Return one strict JSON object with keys: change_type, target_file, content, "
                "target_cluster, hypothesis, predicted_delta_pp, predicted_token_change_pct."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, sort_keys=True),
        },
    ]


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if not isinstance(proposal, Proposal):
        raise ValueError("Đầu vào phải là đối tượng Proposal")

    # Tái xác thực toàn bộ schema Proposal (đường dẫn, số hữu hạn, 1-5 dòng memory JSON)
    validated = parse_proposal(json.dumps(asdict(proposal), ensure_ascii=False))

    base_path = Path(base_dir)
    out_path = Path(out_dir)

    # Từ chối ghi đè thư mục ứng viên đã tồn tại
    if out_path.exists():
        raise ValueError("Cần một thay đổi mới và thư mục ứng viên chưa tồn tại")

    target_rel = validated.target_file
    base_target = base_path / target_rel

    # Chuẩn bị nội dung trước/sau và kiểm tra thay đổi hợp lệ trước khi tạo thư mục
    if validated.change_type == "edit_prompt":
        before = base_target.read_text(encoding="utf-8")
        after = validated.content
        if not after.strip() or after.replace("\r\n", "\n") == before.replace("\r\n", "\n"):
            raise ValueError("Nội dung edit_prompt rỗng hoặc không đổi so với bản gốc")

    elif validated.change_type == "add_skill":
        if base_target.exists():
            raise ValueError(f"Skill đã tồn tại trong snapshot gốc: {target_rel}")
        before = ""
        after = validated.content
        if not after.strip():
            raise ValueError("Nội dung skill không được rỗng")

    elif validated.change_type == "add_memory":
        before = base_target.read_text(encoding="utf-8") if base_target.is_file() else ""
        new_lines = [line.strip() for line in validated.content.strip().splitlines() if line.strip()]
        if not (1 <= len(new_lines) <= 5):
            raise ValueError("Memory cần từ 1 đến 5 đối tượng JSON")
        prefix = before if (not before or before.endswith("\n")) else before + "\n"
        after = prefix + "\n".join(new_lines) + "\n"
        if after.replace("\r\n", "\n") == before.replace("\r\n", "\n"):
            raise ValueError("Thay đổi memory rỗng")

    else:
        raise ValueError(f"Loại thay đổi không hợp lệ: {validated.change_type}")

    # Sao chép snapshot gốc sang out_dir và chỉ cập nhật duy nhất target_file (giữ nguyên state.json)
    shutil.copytree(base_path, out_path)
    out_target = out_path / target_rel
    if not out_target.resolve().is_relative_to(out_path.resolve()):
        shutil.rmtree(out_path, ignore_errors=True)
        raise ValueError("Đường dẫn đích nằm ngoài snapshot ứng viên")

    atomic_text(out_target, after)

    # Ghi diff (candidates/v1.diff) và metadata (results/candidate.json)
    write_candidate_record(out_path, validated, before, after)
    return out_path
