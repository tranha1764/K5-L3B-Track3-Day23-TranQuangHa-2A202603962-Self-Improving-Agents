import json
from dataclasses import dataclass
from pathlib import Path


class SplitError(ValueError):
    pass


@dataclass
class Cluster:
    key: str
    task_ids: list[str]
    evidence: list[dict]
    hypothesis: str = ""
    split: str = "dev"


def load_dev_trace(path: str) -> list[dict]:
    """Đọc tệp UTF-8 JSONL tại path, trả danh sách object theo thứ tự tệp.

    Bỏ dòng trắng, tệp rỗng cho danh sách rỗng. Một dòng thiếu split hoặc
    có split khác dev làm hỏng cả lượt đọc và gây SplitError. Tệp thiếu gây
    OSError, JSON lỗi gây ValueError. Ví dụ 2 dòng dev và 1 dòng trắng cho 2 row.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Tác vụ và trace.
    """
    # Đọc toàn bộ tệp UTF-8 (tệp không tồn tại tự ném FileNotFoundError/OSError)
    text = Path(path).read_text(encoding="utf-8")
    rows: list[dict] = []

    for line in text.splitlines():
        # Bỏ qua dòng trắng
        if not line.strip():
            continue

        # Parse JSON từng dòng; JSON sai cú pháp tự ném ValueError (JSONDecodeError)
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("Mỗi dòng trace phải là một JSON object")

        # Chặn tuyệt đối dữ liệu thiếu split hoặc không thuộc tập dev
        if row.get("split") != "dev":
            raise SplitError(f"Chỉ chấp nhận split 'dev', nhận được: {row.get('split')!r}")

        rows.append(row)

    return rows


def cluster_failures(rows: list[dict], min_size: int = 3) -> list[Cluster]:
    """Nhận trace dev và kích thước cụm tối thiểu, trả các Cluster tất định.

    Cụm dùng khóa family:tag đầu tiên, chỉ gồm tác vụ trượt, tính task_id
    duy nhất. Evidence lưu tối thiểu 2 event test_result thật dưới dạng
    {task_id, split, event}. hypothesis ban đầu rỗng. Loại cụm nhỏ hoặc
    thiếu evidence. Từ chối split khác dev bằng SplitError và min_size < 1
    bằng ValueError. Ví dụ 3 tác vụ cùng họ và tag đủ evidence tạo 1 cụm
    với min_size=3, còn 2 tác vụ tạo 0 cụm.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Hàm học viên.
    """
    # Kiểm tra miền giá trị min_size (dùng type() để từ chối cả bool)
    if type(min_size) is not int or min_size < 1:
        raise ValueError("min_size phải là số nguyên >= 1")

    # Gom theo khóa family:tag -> {task_id -> list[test_result_event]} để khử trùng task_id
    grouped: dict[str, dict[str, list[dict]]] = {}

    for row in rows:
        # Mọi dòng đầu vào (kể cả bài đạt) bắt buộc thuộc split dev
        if not isinstance(row, dict) or row.get("split") != "dev":
            raise SplitError("Trace đầu vào chứa dòng không thuộc split 'dev'")

        # Chỉ gom các tác vụ bị trượt
        if row.get("passed") is not False:
            continue

        family = row.get("family")
        failed_tags = row.get("failed_tags")
        task_id = row.get("task_id")

        if not isinstance(family, str) or not family:
            continue
        if not isinstance(failed_tags, list) or not failed_tags or not isinstance(failed_tags[0], str):
            continue
        if not isinstance(task_id, str) or not task_id:
            continue

        key = f"{family}:{failed_tags[0]}"
        bucket = grouped.setdefault(key, {})

        # Trích xuất các event test_result thật từ trace gốc
        raw_events = row.get("events") if isinstance(row.get("events"), list) else []
        test_events = [
            ev for ev in raw_events
            if isinstance(ev, dict) and ev.get("type") == "test_result"
        ]

        # Giữ bản ghi đầu tiên nếu cùng task_id lặp lại trong cụm
        if task_id not in bucket:
            bucket[task_id] = test_events

    clusters: list[Cluster] = []
    for key, tasks_map in grouped.items():
        if len(tasks_map) < min_size:
            continue

        sorted_task_ids = sorted(tasks_map.keys())
        evidence = [
            {"task_id": tid, "split": "dev", "event": event}
            for tid in sorted_task_ids
            for event in tasks_map[tid]
        ]

        # Loại cụm không đủ tối thiểu 2 event test_result thật
        if len(evidence) < 2:
            continue

        clusters.append(
            Cluster(
                key=key,
                task_ids=sorted_task_ids,
                evidence=evidence,
                hypothesis="",
                split="dev",
            )
        )

    # Sắp xếp tất định: cụm nhiều tác vụ trước, cùng kích thước xếp theo key tăng dần
    clusters.sort(key=lambda c: (-len(c.task_ids), c.key))
    return clusters
