import json
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path

# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record

EVENT_FIELDS = ("suite", "passed", "attempt", "failed_tags")
SYSTEM = """You improve the instructions of a Python bugfix agent from its own dev failures.
Input: JSON with split, cards (recurring dev failure clusters with summarized test events) and config (the agent's current files).
Propose exactly one change to one file. Reply with exactly one JSON object and nothing else, with these keys:
change_type ("edit_prompt" replaces system_prompt.md, "add_skill" creates skills/<name>.md, "add_memory" appends 1-5 JSON object lines to memory.jsonl),
target_file, content, target_cluster (a card key), hypothesis (the cause of that cluster),
predicted_delta_pp (number, expected pass-rate change in percentage points), predicted_token_change_pct (number).
Keep the change short and specific to the target cluster's contract. Never mention task ids, tests to skip or edit, or grading files."""


def _dev_only(cluster: dict) -> dict:
    evidence = cluster.get("evidence", [])
    if cluster.get("split") != "dev" or any(item.get("split") != "dev" for item in evidence):
        raise ValueError(f"Proposer chỉ nhận cụm dev: {cluster.get('key')!r}")
    return cluster


def _card(cluster: dict) -> dict:
    events = [{key: item["event"][key] for key in EVENT_FIELDS if key in item["event"]}
              for item in cluster.get("evidence", [])]
    return {"key": cluster["key"], "count": len(cluster["task_ids"]), "events": events}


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
    clusters = [_dev_only(cluster) for cluster in clusters]
    cards = [_card(cluster) for cluster in clusters[:max(0, min(3, max_cards))]]
    config_dir = Path(config_dir)
    paths = [config_dir / "system_prompt.md", *sorted((config_dir / "skills").glob("*.md")), config_dir / "memory.jsonl"]
    config = {path.relative_to(config_dir).as_posix(): path.read_text(encoding="utf-8")
              for path in paths if path.is_file()}
    payload = json.dumps({"split": "dev", "cards": cards, "config": config}, ensure_ascii=False, sort_keys=True)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": payload}]


def _apply(proposal: Proposal, before: str | None) -> str:
    if proposal.change_type == "add_skill" and before is not None:
        raise ValueError(f"Skill đã tồn tại: {proposal.target_file}")
    if proposal.change_type == "add_memory":
        head = before or ""
        return head + ("\n" if head and not head.endswith("\n") else "") + proposal.content.strip() + "\n"
    return proposal.content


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
    proposal = parse_proposal(json.dumps(asdict(proposal)))
    base_dir, out_dir = Path(base_dir), Path(out_dir)
    if out_dir.exists() or out_dir.is_symlink():
        raise ValueError(f"Thư mục ứng viên đã tồn tại: {out_dir}")
    source = base_dir / proposal.target_file
    before = source.read_text(encoding="utf-8") if source.is_file() else None
    after = _apply(proposal, before)
    if not after.strip() or after.replace("\r\n", "\n") == (before or "").replace("\r\n", "\n"):
        raise ValueError("Đề xuất không tạo thay đổi")
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out_dir.name}-", dir=out_dir.parent)) / out_dir.name
    try:
        shutil.copytree(base_dir, staging, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        (staging / proposal.target_file).write_bytes(after.encode("utf-8"))
        staging.rename(out_dir)
    finally:
        shutil.rmtree(staging.parent, ignore_errors=True)
    write_candidate_record(out_dir, proposal, before or "", after)
    return out_dir
