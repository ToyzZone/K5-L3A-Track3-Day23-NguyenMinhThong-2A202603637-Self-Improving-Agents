import json
from dataclasses import dataclass, field


class SplitError(ValueError):
    pass


@dataclass
class Cluster:
    key: str
    task_ids: list[str]
    evidence: list[dict]
    hypothesis: str = ""
    split: str = "dev"


def _require_dev(row) -> dict:
    if not isinstance(row, dict) or row.get("split") != "dev":
        raise SplitError(f"Dòng trace không thuộc split dev: {row!r:.120}")
    return row


def load_dev_trace(path: str) -> list[dict]:
    """Đọc tệp UTF-8 JSONL tại path, trả danh sách object theo thứ tự tệp.

    Bỏ dòng trắng, tệp rỗng cho danh sách rỗng. Một dòng thiếu split hoặc
    có split khác dev làm hỏng cả lượt đọc và gây SplitError. Tệp thiếu gây
    OSError, JSON lỗi gây ValueError. Ví dụ 2 dòng dev và 1 dòng trắng cho 2 row.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Tác vụ và trace.
    """
    with open(path, encoding="utf-8") as handle:
        return [_require_dev(json.loads(line)) for line in handle if line.strip()]


@dataclass
class _Bucket:
    task_ids: set[str] = field(default_factory=set)
    evidence: list[dict] = field(default_factory=list)


def _failed_events(row: dict) -> list[dict]:
    return [event for event in row.get("events", [])
            if isinstance(event, dict) and event.get("type") == "test_result" and event.get("passed") is False]


def _first_tag(row: dict, events: list[dict]) -> str | None:
    for tags in [row.get("failed_tags") or []] + [event.get("failed_tags") or [] for event in events]:
        if tags:
            return tags[0]
    return None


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
    if isinstance(min_size, bool) or not isinstance(min_size, int) or min_size < 1:
        raise ValueError("min_size phải là số nguyên >= 1")
    buckets: dict[str, _Bucket] = {}
    for row in map(_require_dev, rows):
        if row.get("passed") is not False:
            continue
        events = _failed_events(row)
        tag = _first_tag(row, events)
        if tag is None:
            continue
        bucket = buckets.setdefault(f"{row['family']}:{tag}", _Bucket())
        bucket.task_ids.add(row["task_id"])
        for event in events:
            item = {"task_id": row["task_id"], "split": "dev", "event": event}
            if item not in bucket.evidence:
                bucket.evidence.append(item)
    clusters = [Cluster(key, sorted(bucket.task_ids), bucket.evidence)
                for key, bucket in buckets.items()
                if len(bucket.task_ids) >= min_size and len(bucket.evidence) >= 2]
    return sorted(clusters, key=lambda cluster: (-len(cluster.task_ids), cluster.key))
