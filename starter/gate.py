from fractions import Fraction
import math

# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
from harness.contracts import TraceRow
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(base, list) or not isinstance(cand, list) or not isinstance(lock, dict):
        raise EvidenceError("Dữ liệu trace hoặc tệp lock không đúng cấu trúc")

    tasks = lock.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        raise EvidenceError("Tệp lock thiếu danh sách tác vụ hợp lệ")

    required_lock_keys = ("lock_hash", "base_hash", "cand_hash", "evaluator_hash", "budget_hash")
    for key in required_lock_keys:
        if not isinstance(lock.get(key), str) or not lock[key]:
            raise EvidenceError(f"Tệp lock thiếu mã băm: {key}")

    expected_ids = set(tasks.keys())
    parsed_branches: dict[str, dict[str, TraceRow]] = {}
    run_signature = None

    # Kiểm tra từng nhánh v0 (base) và v1 (cand)
    for version_label, rows, expected_cfg_hash in (
        ("v0", base, lock["base_hash"]),
        ("v1", cand, lock["cand_hash"]),
    ):
        branch_map: dict[str, TraceRow] = {}
        for row in rows:
            if not isinstance(row, dict):
                raise EvidenceError("Dòng trace phải là object JSON")
            try:
                trace = TraceRow.from_dict(row)
            except (TypeError, ValueError, KeyError) as exc:
                raise EvidenceError(f"Dòng trace sai hợp đồng: {exc}") from exc

            # Quy tắc 1: không trùng và phải nằm trong tập task_id của lock
            if trace.task_id in branch_map:
                raise EvidenceError(f"Trùng task_id {trace.task_id} ở nhánh {version_label}")
            if trace.task_id not in expected_ids:
                raise EvidenceError(f"Thừa task_id {trace.task_id} ngoài khóa ở nhánh {version_label}")

            # Quy tắc 2: đúng split val và đúng nhãn version
            if trace.split != "val" or trace.version != version_label:
                raise EvidenceError(f"Sai split hoặc version ở {trace.task_id}")

            # Quy tắc 3: khớp toàn bộ hash cấu hình, tác vụ, evaluator, budget, lock và metadata tác vụ
            task_meta = tasks[trace.task_id]
            if (
                trace.config_hash != expected_cfg_hash
                or trace.task_hash != task_meta.get("sha256")
                or trace.family != task_meta.get("family")
                or trace.protected is not task_meta.get("protected")
                or trace.evaluator_hash != lock["evaluator_hash"]
                or trace.budget_hash != lock["budget_hash"]
                or trace.lock_hash != lock["lock_hash"]
            ):
                raise EvidenceError(f"Sai lệch hash hoặc metadata tác vụ ở {trace.task_id}")

            # Quy tắc 4: usage.call_ids có 1..3 ID phân biệt, khác rỗng
            call_ids = trace.usage.get("call_ids")
            if (
                not isinstance(call_ids, list)
                or not (1 <= len(call_ids) <= 3)
                or any(not isinstance(cid, str) or not cid for cid in call_ids)
                or len(set(call_ids)) != len(call_ids)
            ):
                raise EvidenceError(f"usage.call_ids không hợp lệ ở {trace.task_id}")

            # Kiểm tra pair_order là số nguyên chuẩn (không phải bool)
            if type(trace.pair_order) is not int:
                raise EvidenceError(f"pair_order không phải số nguyên ở {trace.task_id}")

            # Quy tắc 5: cả hai nhánh dùng chung đúng một bộ (mode, model, seed, run_id)
            if not isinstance(trace.run_id, str) or not trace.run_id:
                raise EvidenceError(f"Thiếu run_id ở {trace.task_id}")
            sig = (trace.mode, trace.model, trace.seed, trace.run_id)
            if run_signature is None:
                run_signature = sig
            elif sig != run_signature:
                raise EvidenceError("Hai nhánh không cùng mode, model, seed hoặc run_id")

            branch_map[trace.task_id] = trace

        # Đảm bảo không thiếu tác vụ nào so với tập lock
        if set(branch_map.keys()) != expected_ids:
            raise EvidenceError(f"Nhánh {version_label} thiếu tác vụ so với khóa")
        parsed_branches[version_label] = branch_map

    # Quy tắc 6: kiểm tra thứ tự chạy xen kẽ pair_order theo thứ tự sắp xếp task_id
    base_map = parsed_branches["v0"]
    cand_map = parsed_branches["v1"]
    for i, task_id in enumerate(sorted(expected_ids)):
        expected_v0 = 2 * i if i % 2 == 0 else 2 * i + 1
        expected_v1 = 2 * i + 1 if i % 2 == 0 else 2 * i
        if base_map[task_id].pair_order != expected_v0 or cand_map[task_id].pair_order != expected_v1:
            raise EvidenceError(f"Sai thứ tự xen kẽ pair_order ở {task_id}")


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    base_by_id = {row["task_id"]: row for row in base}
    cand_by_id = {row["task_id"]: row for row in cand}

    n11 = b = c = n00 = c_protected = 0
    flips: list[dict] = []

    for task_id in sorted(base_by_id.keys()):
        before = bool(base_by_id[task_id]["passed"])
        after = bool(cand_by_id[task_id]["passed"])
        is_protected = task_id in protected

        if before and after:
            n11 += 1
        elif not before and after:
            b += 1
            flips.append(
                {
                    "task_id": task_id,
                    "family": base_by_id[task_id]["family"],
                    "direction": "b",
                    "protected": is_protected,
                }
            )
        elif before and not after:
            c += 1
            if is_protected:
                c_protected += 1
            flips.append(
                {
                    "task_id": task_id,
                    "family": base_by_id[task_id]["family"],
                    "direction": "c",
                    "protected": is_protected,
                }
            )
        else:
            n00 += 1

    return {
        "n11": n11,
        "b": b,
        "c": c,
        "n00": n00,
        "c_protected": c_protected,
        "flips": flips,
    }


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    if type(b) is not int or type(c) is not int or b < 0 or c < 0:
        raise ValueError("b và c phải là số nguyên không âm")

    m = b + c
    if m == 0:
        return 1.0

    # Tính chính xác bằng số hữu tỷ để tránh sai số làm tròn và tràn số float
    k = min(b, c)
    tail = sum(math.comb(m, i) for i in range(k + 1))
    return min(1.0, float(Fraction(2 * tail, 1 << m)))


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    reasons: list[str] = []

    net_gain = stats["b"] - stats["c"]
    if net_gain < prereg["min_net_gain"]:
        reasons.append(f"Tăng ròng b - c = {net_gain} thấp hơn ngưỡng tối thiểu {prereg['min_net_gain']}")

    if stats["c"] > prereg["max_broken"]:
        reasons.append(f"Số bài bị làm hỏng c = {stats['c']} vượt ngưỡng tối đa {prereg['max_broken']}")

    if stats["c_protected"] > prereg["max_protected_broken"]:
        reasons.append(
            f"Số bài protected bị làm hỏng c_protected = {stats['c_protected']} vượt ngưỡng tối đa {prereg['max_protected_broken']}"
        )

    if stats["critical"] > prereg["max_critical"]:
        reasons.append(f"Số lỗi nghiêm trọng critical = {stats['critical']} vượt ngưỡng tối đa {prereg['max_critical']}")

    if stats["token_increase_pct"] > prereg["max_token_increase_pct"]:
        reasons.append(
            f"Mức tăng token {stats['token_increase_pct']:.2f}% vượt ngưỡng tối đa {prereg['max_token_increase_pct']}%"
        )

    if prereg["require_significance"] and stats["p_value"] > prereg["alpha"]:
        reasons.append(f"Giá trị p = {stats['p_value']:.4f} vượt mức ý nghĩa alpha = {prereg['alpha']}")

    if reasons:
        return "REJECT", reasons
    return "ACCEPT", ["Đạt toàn bộ ngưỡng đã khóa"]
