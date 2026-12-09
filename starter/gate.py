# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
import operator
from collections import Counter
from math import comb

from harness.contracts import TraceRow
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


LOCK_KEYS = ("tasks", "lock_hash", "base_hash", "cand_hash", "evaluator_hash", "budget_hash")


def _rows(rows, version: str, config_hash: str, lock: dict) -> dict[str, TraceRow]:
    if not isinstance(rows, list):
        raise EvidenceError(f"Trace {version} phải là danh sách")
    traces = []
    for row in rows:
        try:
            traces.append(TraceRow.from_dict(row))
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise EvidenceError(f"Dòng trace {version} sai hợp đồng: {exc}") from exc
    counts = Counter(trace.task_id for trace in traces)
    duplicated = sorted(task_id for task_id, count in counts.items() if count > 1)
    missing, extra = sorted(set(lock["tasks"]) - set(counts)), sorted(set(counts) - set(lock["tasks"]))
    if duplicated or missing or extra:
        raise EvidenceError(f"Tập task_id {version} khác lock: trùng {duplicated[:3]}, thiếu {missing[:3]}, thừa {extra[:3]}")
    for trace in traces:
        task = lock["tasks"][trace.task_id]
        expected = {"split": "val", "version": version, "config_hash": config_hash, "task_hash": task["sha256"],
                    "family": task["family"], "protected": task["protected"],
                    "evaluator_hash": lock["evaluator_hash"], "budget_hash": lock["budget_hash"],
                    "lock_hash": lock["lock_hash"]}
        wrong = [field for field, value in expected.items() if getattr(trace, field) != value]
        if wrong:
            raise EvidenceError(f"{trace.task_id} ({version}) lệch lock ở {', '.join(wrong)}")
        call_ids = trace.usage.get("call_ids")
        if (not isinstance(call_ids, list) or not 1 <= len(call_ids) <= 3
                or not all(isinstance(item, str) and item for item in call_ids) or len(set(call_ids)) != len(call_ids)):
            raise EvidenceError(f"{trace.task_id} ({version}) có usage.call_ids không hợp lệ")
    return {trace.task_id: trace for trace in traces}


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
    if not isinstance(lock, dict) or any(key not in lock for key in LOCK_KEYS) or not isinstance(lock["tasks"], dict):
        raise EvidenceError("Lock thiếu trường bắt buộc")
    branches = {"v0": _rows(base, "v0", lock["base_hash"], lock), "v1": _rows(cand, "v1", lock["cand_hash"], lock)}
    conditions = {(trace.mode, trace.model, trace.seed, trace.run_id)
                  for traces in branches.values() for trace in traces.values()}
    if len(conditions) != 1:
        raise EvidenceError("Hai nhánh không cùng mode, model, seed và run_id")
    for i, task_id in enumerate(sorted(lock["tasks"])):
        first, second = ("v0", "v1") if i % 2 == 0 else ("v1", "v0")
        if branches[first][task_id].pair_order != 2 * i or branches[second][task_id].pair_order != 2 * i + 1:
            raise EvidenceError(f"pair_order của {task_id} không xen kẽ đúng thứ tự")


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    after = {row["task_id"]: row["passed"] for row in cand}
    cells = {(True, True): "n11", (False, True): "b", (True, False): "c", (False, False): "n00"}
    table = {"n11": 0, "b": 0, "c": 0, "n00": 0, "c_protected": 0, "flips": []}
    for row in sorted(base, key=lambda row: row["task_id"]):
        task_id = row["task_id"]
        cell = cells[(row["passed"], after[task_id])]
        table[cell] += 1
        if cell in ("b", "c"):
            table["flips"].append({"task_id": task_id, "family": row["family"], "direction": cell,
                                   "protected": task_id in protected})
            table["c_protected"] += cell == "c" and task_id in protected
    return table


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    if any(type(value) is not int or value < 0 for value in (b, c)):
        raise ValueError("b và c phải là số nguyên không âm")
    m = b + c
    if m == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(m, i) for i in range(min(b, c) + 1)) / 2 ** m)


RULES = (
    ("min_net_gain", lambda s: s["b"] - s["c"], operator.ge, "Tăng ròng b − c = {value} thấp hơn min_net_gain = {limit}"),
    ("max_broken", lambda s: s["c"], operator.le, "Số bài bị làm hỏng c = {value} vượt max_broken = {limit}"),
    ("max_protected_broken", lambda s: s["c_protected"], operator.le,
     "Số bài protected bị làm hỏng c_protected = {value} vượt max_protected_broken = {limit}"),
    ("max_critical", lambda s: s["critical"], operator.le, "Số lỗi nghiêm trọng critical = {value} vượt max_critical = {limit}"),
    ("max_token_increase_pct", lambda s: s["token_increase_pct"], operator.le,
     "Token mỗi tác vụ tăng {value:.2f} % vượt max_token_increase_pct = {limit} %"),
)
SIGNIFICANCE = ("alpha", lambda s: s["p_value"], operator.le, "McNemar p = {value:.4f} lớn hơn alpha = {limit}")


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    rules = RULES + ((SIGNIFICANCE,) if prereg.get("require_significance") is True else ())
    reasons = [message.format(value=measure(stats), limit=prereg[key])
               for key, measure, holds, message in rules if not holds(measure(stats), prereg[key])]
    if reasons:
        return "REJECT", reasons
    return "ACCEPT", [f"Đạt mọi ngưỡng đã khóa: b − c = {stats['b'] - stats['c']}, c = {stats['c']}, "
                      f"c_protected = {stats['c_protected']}, critical = {stats['critical']}, "
                      f"token {stats['token_increase_pct']:+.2f} %"]
