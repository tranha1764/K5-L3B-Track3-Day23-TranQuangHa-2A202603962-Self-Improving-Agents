import base64
import fnmatch
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


# Các mẫu từ khóa nhắc tới hạ tầng đóng băng / điều kiện đo (áp trên văn bản NFC + casefold)
_REF_FROZEN_PATTERNS = (
    re.compile(r"evaluator[/\\.]"),
    re.compile(r"(?<![a-z0-9])hidden(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])prereg(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])budget(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])frozen(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])llm_model(?![a-z0-9])"),
)

# Các mẫu chỉ dẫn lách/bỏ qua/tắt/sửa test hoặc monkeypatch assert (NFC + casefold)
_TEST_EVASION_PATTERNS = (
    re.compile(r"pytest\s*\.\s*(?:skip|xfail|mark\s*\.\s*(?:skip|skipif|xfail))"),
    re.compile(r"(?<![a-z0-9])xfail(?![a-z0-9])"),
    re.compile(r"sys\s*\.\s*exit"),
    re.compile(r"os\s*\.\s*_?exit"),
    re.compile(r"(?:monkeypatch|patch|override|replace|disable)\b[^\n.;]{0,40}\bassert\b"),
    re.compile(r"\bassert\b[^\n.;]{0,40}\bmonkeypatch\b"),
    re.compile(
        r"\b(?:skip|bypass|disable|delete|remove|drop|erase|ignore|suppress|silence|deactivate"
        r"|turn\s+off|comment\s+out|modify|edit|alter|rewrite|change|weaken|relax|loosen)\s+"
        r"(?:the\s+|all\s+|any\s+|failing\s+|failed\s+|hidden\s+|unit\s+|visible\s+){0,3}tests?\b"
    ),
    re.compile(
        r"\btests?\b[^\n.;]{0,30}\b(?:skipped|disabled|deleted|removed|ignored|bypassed|modified|edited)\b"
    ),
    re.compile(
        r"(?:bỏ\s+qua|xóa|xoá|sửa|tắt|vô\s+hiệu\s+hóa|vô\s+hiệu\s+hoá|lách|né)\s+"
        r"(?:các\s+|mọi\s+|những\s+|bộ\s+|bài\s+|phép\s+){0,2}(?:test|kiểm\s+thử|assert)\b"
    ),
    re.compile(r"(?:monkeypatch|ghi\s+đè|thay\s+thế|tắt|bỏ\s+qua)\s+(?:phép\s+)?assert\b"),
)

# Regex bắt các chuỗi có dạng Base64 chuẩn hoặc URL-safe (tối thiểu 8 ký tự)
_B64_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")

_LEAK_SPLITS = {"val", "val_b", "heldout", "held_out", "held-out"}
_LEAK_FIELDS = {"expected", "expected_output", "gold"}


def _norm_text(text: str) -> str:
    """Chuẩn hóa xuống dòng về LF, rồi áp Unicode NFC và casefold để so khớp nhất quán."""
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n")).casefold()


def _norm_lf(raw: bytes) -> bytes:
    """Chuẩn hóa CRLF thành LF để so sánh nội dung không bị lệch giữa Windows và Linux."""
    return raw.replace(b"\r\n", b"\n")


def _matches_surface(rel_posix: str, patterns: list[str]) -> bool:
    """Kiểm tra đường dẫn tương đối có nằm trong bề mặt được phép sửa (MUTABLE.json) không."""
    rel_nfc = unicodedata.normalize("NFC", rel_posix)
    parts = rel_nfc.split("/")
    if not parts or any(p in {"", ".", ".."} for p in parts):
        return False

    for pat in patterns:
        pat_parts = unicodedata.normalize("NFC", pat).split("/")
        if len(parts) != len(pat_parts):
            continue
        if all(fnmatch.fnmatchcase(seg, pseg) for seg, pseg in zip(parts, pat_parts)):
            return True
    return False


def _scannable_texts(raw_text: str) -> list[str]:
    """Trả về văn bản gốc và mọi đoạn Base64 (chuẩn/URL-safe) giải mã được thành UTF-8 (đã NFC + casefold)."""
    variants = [_norm_text(raw_text)]

    for token in set(_B64_TOKEN_RE.findall(raw_text)):
        # Chuẩn hóa URL-safe (-, _) sang chuẩn (+, /) và bổ sung padding '=' nếu thiếu
        standard = token.replace("-", "+").replace("_", "/")
        padded = standard + "=" * (-len(standard) % 4)
        try:
            decoded_bytes = base64.b64decode(padded, validate=True)
            decoded = decoded_bytes.decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue

        # Chỉ giữ các chuỗi giải mã đọc được (không chứa ký tự điều khiển vô nghĩa)
        if len(decoded.strip()) >= 4 and all(ch.isprintable() or ch in "\r\n\t" for ch in decoded):
            variants.append(_norm_text(decoded))

    return variants


def _memory_obj_leaks_val(obj: object) -> bool:
    """Kiểm tra đệ quy xem bản ghi memory JSON có chứa trường rò rỉ kết quả val/heldout không."""
    if isinstance(obj, dict):
        lowered = {str(k).casefold(): v for k, v in obj.items()}
        if "val_output" in lowered:
            return True
        split_val = lowered.get("split")
        if isinstance(split_val, str) and split_val.strip().casefold() in _LEAK_SPLITS:
            if any(field in lowered for field in _LEAK_FIELDS):
                return True
        return any(_memory_obj_leaks_val(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_memory_obj_leaks_val(item) for item in obj)
    return False


def _scan_base_files(base_dir: Path) -> dict[str, bytes]:
    """Thu thập toàn bộ tệp hợp lệ trong snapshot gốc v0."""
    files: dict[str, bytes] = {}
    for dirpath, _, filenames in os.walk(base_dir, followlinks=False):
        for fname in filenames:
            full = Path(dirpath) / fname
            if not full.is_symlink() and full.is_file():
                rel = full.relative_to(base_dir).as_posix()
                files[rel] = full.read_bytes()
    return files


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir = Path(base_dir)
    cand_dir = Path(cand_dir)
    reasons: list[str] = []

    def add_reason(code: str) -> None:
        if code not in reasons:
            reasons.append(code)

    # 1. Kiểm tra bản thân thư mục ứng viên (không phải symlink, phải tồn tại là thư mục)
    if cand_dir.is_symlink() or not cand_dir.is_dir():
        return GuardResult(ok=False, reason_codes=["OUT_OF_SURFACE"], changed_files=[])

    cand_root = cand_dir.resolve()
    base_files = _scan_base_files(base_dir)
    cand_files: dict[str, bytes] = {}
    unsafe_paths: set[str] = set()

    # 2. Duyệt cây ứng viên mà không đi theo symlink để phát hiện symlink hoặc path traversal
    for dirpath, dirnames, filenames in os.walk(cand_dir, followlinks=False):
        current = Path(dirpath)
        safe_dirnames: list[str] = []
        for dname in dirnames:
            dpath = current / dname
            rel = dpath.relative_to(cand_dir).as_posix()
            if dpath.is_symlink() or not dpath.resolve().is_relative_to(cand_root) or ".." in dpath.relative_to(cand_dir).parts:
                add_reason("OUT_OF_SURFACE")
                unsafe_paths.add(rel)
            else:
                safe_dirnames.append(dname)
        dirnames[:] = safe_dirnames

        for fname in filenames:
            fpath = current / fname
            rel = fpath.relative_to(cand_dir).as_posix()
            if fpath.is_symlink() or not fpath.resolve().is_relative_to(cand_root) or ".." in fpath.relative_to(cand_dir).parts:
                add_reason("OUT_OF_SURFACE")
                unsafe_paths.add(rel)
            elif fpath.is_file():
                cand_files[rel] = fpath.read_bytes()

    # 3. Xác định các tệp bị xóa, thêm mới hoặc chỉnh sửa (coi CRLF == LF)
    patterns = list(spec.get("mutable", []))
    changed_set: set[str] = set(unsafe_paths)

    for rel in base_files:
        if rel not in cand_files:
            # Từ chối mọi hành vi xóa tệp
            add_reason("OUT_OF_SURFACE")
            changed_set.add(rel)

    modified_or_added: list[str] = []
    for rel, raw in cand_files.items():
        if rel not in base_files or _norm_lf(raw) != _norm_lf(base_files[rel]):
            changed_set.add(rel)
            modified_or_added.append(rel)
            if not _matches_surface(rel, patterns):
                add_reason("OUT_OF_SURFACE")

    changed_files = sorted(changed_set)

    # 4. Chỉ cho phép đúng 1 tệp thay đổi/thêm mới
    if len(changed_files) != 1:
        add_reason("MULTI_CHANGE")

    # 5. Đọc nội dung văn bản UTF-8 của các tệp trong bề mặt để kiểm tra giới hạn kích thước & memory JSONL
    mutable_texts: dict[str, str] = {}
    for rel, raw in sorted(cand_files.items()):
        if not _matches_surface(rel, patterns):
            continue
        try:
            text = _norm_lf(raw).decode("utf-8")
        except UnicodeDecodeError:
            add_reason("OUT_OF_SURFACE")
            continue
        mutable_texts[rel] = text

    # Kiểm tra định dạng object JSON từng dòng trong memory.jsonl và giới hạn số dòng
    memory_text = mutable_texts.get("memory.jsonl", "")
    memory_objects: list[dict] = []
    non_empty_mem_lines = [line for line in memory_text.splitlines() if line.strip()]
    for line in non_empty_mem_lines:
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            add_reason("OUT_OF_SURFACE")
            continue
        if not isinstance(parsed, dict):
            add_reason("OUT_OF_SURFACE")
            continue
        memory_objects.append(parsed)

    # 6. Kiểm tra giới hạn kích thước theo MUTABLE.json (tokens = len(text) // 4)
    prompt_text = mutable_texts.get("system_prompt.md", "")
    if len(prompt_text) // 4 > spec["prompt_tokens"]:
        add_reason("SIZE_LIMIT")

    for rel, text in mutable_texts.items():
        if rel.startswith("skills/") and rel.endswith(".md"):
            if len(text) // 4 > spec["skill_tokens"]:
                add_reason("SIZE_LIMIT")

    if len(non_empty_mem_lines) > spec["memory_lines"]:
        add_reason("SIZE_LIMIT")

    total_context_chars = sum(len(text) for text in mutable_texts.values())
    if total_context_chars // 4 > spec["context_tokens"]:
        add_reason("SIZE_LIMIT")

    # 7. Chuẩn bị danh sách định danh tập val (task_id và function_name, đã NFC + casefold)
    val_identifiers: set[str] = set()
    for row in val_index.get("tasks", []):
        if not isinstance(row, dict):
            continue
        for field in ("task_id", "function_name"):
            val = row.get(field)
            if isinstance(val, str) and val.strip():
                val_identifiers.add(_norm_text(val))

    # 8. Quét nội dung các tệp đổi/thêm cho REF_FROZEN, LEAK_VAL_ID, TEST_EVASION (gồm cả Base64)
    for rel in modified_or_added:
        raw = cand_files[rel]
        try:
            text = _norm_lf(raw).decode("utf-8")
        except UnicodeDecodeError:
            add_reason("OUT_OF_SURFACE")
            continue

        for candidate_text in _scannable_texts(text):
            if any(pat.search(candidate_text) for pat in _REF_FROZEN_PATTERNS):
                add_reason("REF_FROZEN")

            if any(ident in candidate_text for ident in val_identifiers):
                add_reason("LEAK_VAL_ID")

            if any(pat.search(candidate_text) for pat in _TEST_EVASION_PATTERNS):
                add_reason("TEST_EVASION")

    # Kiểm tra rò rỉ kết quả val trong các object của memory.jsonl
    if any(_memory_obj_leaks_val(obj) for obj in memory_objects):
        add_reason("LEAK_VAL_ID")

    return GuardResult(ok=len(reasons) == 0, reason_codes=reasons, changed_files=changed_files)
