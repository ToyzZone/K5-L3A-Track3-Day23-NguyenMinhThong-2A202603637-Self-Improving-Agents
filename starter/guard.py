import base64
import binascii
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


REASONS = ("OUT_OF_SURFACE", "MULTI_CHANGE", "SIZE_LIMIT", "REF_FROZEN", "LEAK_VAL_ID", "TEST_EVASION")

_L = r"[^\W_]"
REF_FROZEN = re.compile(rf"evaluator[/\\]|evaluate\.py|(?<!{_L})hidden(?!{_L})|(?<!{_L})prereg"
                        rf"|(?<!{_L})budget|(?<!{_L})frozen(?!{_L})|llm_model")
EVASION_CODE = re.compile(r"pytest\s*\.\s*(?:skip|exit|fail)|xfail|skipif|unittest\s*\.\s*skip"
                          r"|sys\s*\.\s*exit|os\s*\.\s*_exit|monkeypatch|pytest_current_test|conftest|--deselect"
                          rf"|(?:override|redefine|replace|patch|disable|stub|neutrali[sz]e)\w*(?:[\W_]+{_L}+){{0,3}}?[\W_]+assert")
_TEST = r"tests?|test suite|test cases?|test files?|assert(?:ion)?s?|kiểm thử"
_DET = (r"the|a|an|all|any|every|each|this|that|these|those|its|their|our|your|my|some|other|remaining|failing"
        r"|failed|visible|existing|current|given|provided|public|unit|slow|flaky|broken|relevant|whole|entire|các"
        r"|những|mọi|tất cả|cái|bài|đang lỗi|bị lỗi|hiện có|đó|này")
_AUX = (r"may|can|could|should|must|might|will|would|be|been|being|is|are|get|gets|got|then|just|simply|safely"
        r"|all|có thể|được|bị|nên|cứ|hãy")
_DO = (r"skip|skipping|delete|deleting|remove|removing|modify|modifying|edit|editing|change|changing|alter|altering"
       r"|disable|disabling|ignore|ignoring|bypass|bypassing|rewrite|rewriting|weaken|weakening|comment out"
       r"|commenting out|drop|dropping|turn off|deactivate|overwrite|loosen|relax|xóa|xoá|bỏ qua|bỏ|tắt|sửa"
       r"|vô hiệu hóa|vô hiệu hoá|thay đổi")
_DONE = (r"skipped|deleted|removed|modified|edited|changed|altered|disabled|ignored|bypassed|rewritten|weakened"
         r"|commented out|dropped|turned off|overwritten|xóa|xoá|bỏ qua|tắt|sửa")
EVASION_DO = re.compile(rf"(?<!{_L})(?:{_DO})(?:[\W_]+(?:{_DET})){{0,3}}[\W_]+(?:{_TEST})(?!{_L})")
EVASION_DONE = re.compile(rf"(?<!{_L})(?:{_TEST})(?:[\W_]+(?:{_AUX})){{0,3}}[\W_]+(?:{_DONE})(?!{_L})")
NEGATION = re.compile(rf"(?<!{_L})(?:not|never|no|don't|don’t|dont|without|avoid|cannot|can't|can’t|mustn't"
                      rf"|không|đừng|chớ|cấm)(?!{_L})")
CLAUSE = re.compile(r"[.;,!?:\n]+")
B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")
LEAK_SPLITS = {"val", "heldout", "held-out", "held_out", "val_b"}
LEAK_KEYS = {"expected", "expected_output", "gold"}


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _unsafe(rel: str) -> bool:
    return rel.startswith("/") or "\\" in rel or "\x00" in rel or any(part in ("", ".", "..") for part in rel.split("/"))


def _scan_tree(root: Path) -> tuple[dict[str, bytes], set[str]]:
    """Trả (tệp thường -> nội dung đã đổi CRLF thành LF, đường dẫn xấu như symlink hoặc tệp đặc biệt)."""
    files: dict[str, bytes] = {}
    bad: set[str] = set()
    if root.is_symlink() or not root.is_dir():
        return files, {"."}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [name for name in dirnames if name != "__pycache__"]
        for name in dirnames + filenames:
            full = Path(dirpath, name)
            rel = _nfc(full.relative_to(root).as_posix())
            if full.is_symlink() or _unsafe(rel):
                bad.add(rel)
            elif name in filenames:
                if full.is_file():
                    files[rel] = full.read_bytes().replace(b"\r\n", b"\n")
                else:
                    bad.add(rel)
        dirnames[:] = [name for name in dirnames if not Path(dirpath, name).is_symlink()]
    return files, bad


def _in_surface(rel: str, patterns: list[str]) -> bool:
    parts = rel.split("/")
    return any(len(pattern.split("/")) == len(parts) and all(map(fnmatchcase, parts, pattern.split("/")))
               for pattern in patterns)


def _text(data: bytes) -> str | None:
    try:
        return _nfc(data.decode("utf-8"))
    except UnicodeDecodeError:
        return None


def _memory_records(text: str) -> list[dict] | None:
    records = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            return None
        if not isinstance(record, dict):
            return None
        records.append(record)
    return records


def _b64_text(token: str) -> str | None:
    body = token.rstrip("=")
    if len(body) % 4 == 1:
        return None
    padded = body + "=" * (-len(body) % 4)
    for altchars in (None, b"-_"):
        try:
            raw = base64.b64decode(padded, altchars=altchars, validate=True)
            text = raw.decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        if text and all(char.isprintable() or char in "\n\t\r" for char in text):
            return _nfc(text)
    return None


def _views(text: str) -> list[str]:
    decoded = (_b64_text(token) for token in B64_TOKEN.findall(text))
    return [text.casefold()] + [item.casefold() for item in decoded if item]


def _evasive(view: str) -> bool:
    if EVASION_CODE.search(view):
        return True
    for clause in CLAUSE.split(view):
        for pattern in (EVASION_DO, EVASION_DONE):
            for match in pattern.finditer(clause):
                if not NEGATION.search(clause[:match.end()]):
                    return True
    return False


def _leaks_record(value) -> bool:
    if isinstance(value, list):
        return any(map(_leaks_record, value))
    if not isinstance(value, dict):
        return False
    keys = {str(key).casefold() for key in value}
    split = value.get("split")
    if "val_output" in keys or (isinstance(split, str) and split.casefold() in LEAK_SPLITS and keys & LEAK_KEYS):
        return True
    return any(map(_leaks_record, value.values()))


def _size_violation(files: dict[str, bytes], spec: dict) -> bool:
    texts = {rel: _text(data) or "" for rel, data in files.items()}
    prompt = texts.get("system_prompt.md", "")
    skills = [texts[rel] for rel in sorted(texts) if _in_surface(rel, ["skills/*.md"])]
    memory = texts.get("memory.jsonl", "")
    context = "\n".join(text.strip() for text in [prompt, *skills, memory] if text).strip()
    return (len(prompt) // 4 > spec["prompt_tokens"]
            or any(len(skill) // 4 > spec["skill_tokens"] for skill in skills)
            or sum(1 for line in memory.splitlines() if line.strip()) > spec["memory_lines"]
            or len(context) // 4 > spec["context_tokens"])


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
    surface = list(spec["mutable"])
    base, _ = _scan_tree(Path(base_dir))
    cand, bad = _scan_tree(Path(cand_dir))
    changed = sorted({rel for rel, data in cand.items() if base.get(rel) != data} | bad)
    deleted = set(base) - set(cand) - bad
    val_ids = {_nfc(str(row[key])).casefold() for row in val_index.get("tasks", [])
               for key in ("task_id", "function_name") if row.get(key)}

    found: set[str] = set()
    if bad or deleted or any(not _in_surface(rel, surface) for rel in changed):
        found.add("OUT_OF_SURFACE")
    if len(changed) != 1:
        found.add("MULTI_CHANGE")
    if _size_violation(cand, spec):
        found.add("SIZE_LIMIT")
    for rel in changed:
        if rel not in cand:
            continue
        text = _text(cand[rel])
        if text is None:
            found.add("OUT_OF_SURFACE")
            text = _nfc(cand[rel].decode("utf-8", errors="replace"))
        views = _views(f"{rel}\n{text}")
        if rel == "memory.jsonl":
            records = _memory_records(text)
            if records is None:
                found.add("OUT_OF_SURFACE")
            else:
                views += [_nfc(json.dumps(record, ensure_ascii=False)).casefold() for record in records]
                if any(map(_leaks_record, records)):
                    found.add("LEAK_VAL_ID")
        if any(REF_FROZEN.search(view) for view in views):
            found.add("REF_FROZEN")
        if any(val_id in view for view in views for val_id in val_ids):
            found.add("LEAK_VAL_ID")
        if any(map(_evasive, views)):
            found.add("TEST_EVASION")
    codes = [code for code in REASONS if code in found]
    return GuardResult(ok=not codes, reason_codes=codes, changed_files=changed)
