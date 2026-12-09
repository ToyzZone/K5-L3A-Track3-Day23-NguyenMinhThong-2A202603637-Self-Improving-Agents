import shutil
import tempfile
from pathlib import Path

# Giữ nguyên tên smoke ở mức module: test thay hàm này bằng bản giả.
# Cho sẵn thêm: harness.registry_ops.snapshot(registry_dir, version) kiểm schema
# state, checksum memory và manifest <version>.sha256.json; harness.contracts có
# file_hash, tree_hash, write_json, atomic_text; tools.lock có verify.
from harness.contracts import atomic_text, file_hash, read_json, tree_hash, write_json
from harness.registry_ops import ReleaseBlocked, smoke, smoke_label, snapshot
from tools import lock as candidate_lock

SMOKE_PASS = {"passed": 3, "total": 3}


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ReleaseBlocked(reason)


def _smoke_ok(config: Path, *root: Path) -> dict:
    result = smoke(config, *root)
    _require(result == SMOKE_PASS, f"Smoke {smoke_label(result)} chưa đạt 3/3")
    return result


def _active(registry: Path) -> str | None:
    pointer = registry / "ACTIVE"
    return pointer.read_text(encoding="utf-8").strip() if pointer.is_file() else None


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
    _require(approve is True, "Release cần phê duyệt tường minh (--approve)")
    _require(version == "v1", "Chỉ phát hành được v1")
    lock, gate_report = Path(lock), Path(gate_report)
    workspace = lock.parent.parent
    registry = workspace / "versions"
    try:
        locked = candidate_lock.verify(workspace, lock)
        report = read_json(gate_report)
        lock_hash = file_hash(lock)
        candidate = candidate_lock.candidate_path(workspace, locked["candidate"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReleaseBlocked(f"Lock, ứng viên hoặc biên bản gate không hợp lệ: {exc}") from exc
    _require(isinstance(report, dict) and report.get("decision") == "ACCEPT" and report.get("exit_code") == 0,
             "Gate chưa ACCEPT")
    _require(report.get("lock_hash") == lock_hash, "Biên bản gate không thuộc lock hiện tại")
    _require(report.get("cand_hash") == locked["cand_hash"] and report.get("prereg_hash") == locked["prereg_hash"],
             "Biên bản gate lệch ứng viên hoặc PREREG đã khóa")

    with tempfile.TemporaryDirectory() as scratch:
        staged = Path(scratch) / version
        shutil.copytree(candidate, staged, ignore=shutil.ignore_patterns("__pycache__"))
        state = read_json(staged / "state.json")
        state["memory_sha256"] = file_hash(staged / "memory.jsonl")
        write_json(staged / "state.json", state)
        result = _smoke_ok(staged, workspace)
        snapshot_hash = tree_hash(staged)
        target = registry / version
        if target.exists() or target.is_symlink():
            _require(not target.is_symlink() and tree_hash(target) == snapshot_hash,
                     f"versions/{version} đã có với nội dung khác")
        else:
            partial = registry / f".{version}.partial"
            shutil.rmtree(partial, ignore_errors=True)
            shutil.copytree(staged, partial)
            partial.rename(target)
    write_json(registry / f"{version}.sha256.json", {"snapshot_hash": snapshot_hash})
    snapshot(registry, version)
    atomic_text(registry / "ACTIVE", f"{version}\n")
    return {"active": version, "smoke": smoke_label(result), "snapshot_hash": snapshot_hash}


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
    registry = Path(registry_dir)
    path, state = snapshot(registry, to)
    result = _smoke_ok(path)
    if _active(registry) != to:
        atomic_text(registry / "ACTIVE", f"{to}\n")
    return {"active": to, "smoke": smoke_label(result), "state_restored": _active(registry) == to,
            "state_sha256": file_hash(path / "state.json"), "memory_sha256": state["memory_sha256"]}
