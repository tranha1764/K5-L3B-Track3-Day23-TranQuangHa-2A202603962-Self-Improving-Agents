import shutil
import tempfile
from pathlib import Path

from harness.contracts import atomic_text, file_hash, read_json, tree_hash, write_json
# Giữ nguyên tên smoke ở mức module: test thay hàm này bằng bản giả.
# Cho sẵn thêm: harness.registry_ops.snapshot(registry_dir, version) kiểm schema
# state, checksum memory và manifest <version>.sha256.json; harness.contracts có
# file_hash, tree_hash, write_json, atomic_text; tools.lock có verify.
from harness.registry_ops import ReleaseBlocked, smoke, smoke_label, snapshot
from tools import lock as candidate_lock


def release(version: str, gate_report: Path, lock: Path, approve: bool) -> dict:
    """Nhận phiên bản v1, đường dẫn biên bản gate, lock và phê duyệt tường minh.

    lock là <workspace>/results/lock.json, vì vậy workspace = lock.parent.parent
    và registry = workspace/"versions". Trình tự:

    1. Chặn khi approve khác True hoặc version khác "v1".
    2. tools.lock.verify(workspace, lock) xác minh ứng viên và PREREG còn khớp.
    3. Biên bản gate phải ACCEPT, exit_code 0, lock_hash bằng file_hash(lock),
       cand_hash và prereg_hash khớp lock.
    4. Chép candidates/<tên trong lock> sang thư mục tạm, ghi lại
       state.json.memory_sha256 = file_hash(memory.jsonl).
    5. smoke(thư mục tạm, workspace) trả {"passed": 3, "total": 3} mới đi tiếp.
    6. Tạo versions/v1 (đã có mà tree_hash khác thì chặn), ghi
       versions/v1.sha256.json = {"snapshot_hash": ...}, rồi atomic_text ACTIVE.

    Trả {"active": "v1", "smoke": "3/3", "snapshot_hash": ...}; smoke là chuỗi
    do smoke_label tạo. Mọi điều kiện không đạt ném ReleaseBlocked và giữ
    ACTIVE. Ví dụ smoke 2/3 chặn phát hành v1.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    # Bước 1: Yêu cầu phê duyệt tường minh và đúng phiên bản đích v1
    if approve is not True or version != "v1":
        raise ReleaseBlocked("Phát hành cần approve=True và version='v1'")

    gate_path = Path(gate_report)
    lock_path = Path(lock)
    workspace = lock_path.parent.parent
    registry_dir = workspace / "versions"

    # Bước 2: Xác minh ứng viên và PREREG vẫn còn khớp với khóa
    try:
        locked = candidate_lock.verify(workspace, lock_path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReleaseBlocked(f"Xác minh khóa thất bại: {exc}") from exc

    # Bước 3: Kiểm tra biên bản gate phải ACCEPT và khớp toàn bộ mã băm với lock
    try:
        report = read_json(gate_path)
        expected_lock_hash = file_hash(lock_path)
    except (OSError, ValueError) as exc:
        raise ReleaseBlocked(f"Không đọc được biên bản gate hoặc lock: {exc}") from exc

    if (
        not isinstance(report, dict)
        or report.get("decision") != "ACCEPT"
        or report.get("exit_code") != 0
        or report.get("lock_hash") != expected_lock_hash
        or report.get("cand_hash") != locked.get("cand_hash")
        or report.get("prereg_hash") != locked.get("prereg_hash")
    ):
        raise ReleaseBlocked("Biên bản gate không ACCEPT hoặc không khớp mã băm khóa")

    # Bước 4 & 5: Chép ứng viên sang thư mục tạm, cập nhật memory_sha256 và chạy smoke 3/3
    try:
        candidate_dir = candidate_lock.candidate_path(workspace, locked["candidate"])
    except (OSError, ValueError, KeyError) as exc:
        raise ReleaseBlocked(f"Đường dẫn ứng viên không hợp lệ: {exc}") from exc

    with tempfile.TemporaryDirectory(prefix="t3d23-release-") as folder:
        staged = Path(folder) / version
        try:
            shutil.copytree(candidate_dir, staged)
            state = read_json(staged / "state.json")
            if not isinstance(state, dict) or state.get("state_schema") != 1 or state.get("trace_schema") != 1:
                raise ReleaseBlocked("Schema state của ứng viên không tương thích")
            state["memory_sha256"] = file_hash(staged / "memory.jsonl")
            write_json(staged / "state.json", state)
            snap_hash = tree_hash(staged)
        except ReleaseBlocked:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ReleaseBlocked(f"Không thể chuẩn bị snapshot tạm: {exc}") from exc

        smoke_result = smoke(staged, workspace)
        if not isinstance(smoke_result, dict) or smoke_result.get("passed") != 3 or smoke_result.get("total") != 3:
            raise ReleaseBlocked(f"Smoke test chưa đạt 3/3: {smoke_label(smoke_result)}")

        # Bước 6: Ghi versions/v1, manifest sha256 và đổi con trỏ ACTIVE nguyên tử
        target_dir = registry_dir / version
        if target_dir.exists():
            if target_dir.is_symlink() or not target_dir.is_dir() or tree_hash(target_dir) != snap_hash:
                raise ReleaseBlocked("Snapshot đích đã tồn tại nhưng khác nội dung")
        else:
            shutil.copytree(staged, target_dir)

        write_json(registry_dir / f"{version}.sha256.json", {"snapshot_hash": snap_hash})
        snapshot(registry_dir, version)
        atomic_text(registry_dir / "ACTIVE", f"{version}\n")

    return {"active": version, "smoke": smoke_label(smoke_result), "snapshot_hash": snap_hash}


def rollback(to: str, registry_dir: Path) -> dict:
    """Nhận phiên bản đích và thư mục registry, trả biên bản khôi phục.

    snapshot(registry_dir, to) kiểm snapshot và state trước, sau đó
    smoke(đường dẫn snapshot) phải đạt, cuối cùng mới đổi ACTIVE nguyên tử bằng
    atomic_text. registry_dir có thể là bản nháp ngoài versions/, smoke mặc
    định lấy tác vụ từ workspace của lab. Trả active, smoke (chuỗi "3/3"),
    state_restored, state_sha256 (file_hash của state.json), memory_sha256
    (giá trị trong state). Nếu ACTIVE đã đúng đích, không ghi lại con trỏ và
    trả cùng biên bản. Snapshot thiếu, lỗi schema hoặc smoke trượt gây
    ReleaseBlocked. Ví dụ v1 về v0 cho active="v0", state_restored=True.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    reg_dir = Path(registry_dir)

    # Kiểm tra toàn vẹn snapshot, manifest, schema state và checksum memory
    snap_path, state = snapshot(reg_dir, to)

    # Chạy smoke trên snapshot đích trước khi cho phép đổi ACTIVE
    smoke_result = smoke(snap_path)
    if not isinstance(smoke_result, dict) or smoke_result.get("passed") != 3 or smoke_result.get("total") != 3:
        raise ReleaseBlocked(f"Smoke test rollback chưa đạt 3/3: {smoke_label(smoke_result)}")

    # Chỉ ghi lại ACTIVE nếu giá trị hiện tại khác phiên bản đích (giữ tính idempotent)
    active_path = reg_dir / "ACTIVE"
    current_active = active_path.read_text(encoding="utf-8").strip() if active_path.is_file() else ""
    if current_active != to:
        atomic_text(active_path, f"{to}\n")

    return {
        "active": to,
        "smoke": smoke_label(smoke_result),
        "state_restored": True,
        "state_sha256": file_hash(snap_path / "state.json"),
        "memory_sha256": state["memory_sha256"],
    }
