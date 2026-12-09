"""S1: Reflexion-style memory with family retrieval and TTL, measured on dev (when written) and drift (after the contract moved).

The mock scores each task from a hash of (task_id, config_hash), so one run per condition mostly measures hash noise.
Each replicate adds the same neutral nonce record to every condition: it changes config_hash without adding any
concept text. Conditions are paired within a replicate, and pass rates are averaged over REPLICATES.
"""
import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stretch.common import RESULTS, run, workspace  # noqa: E402

REPLICATES = 20
MEMORY = [
    {"family": "chunk", "lesson": "Chunk: keep the final partial batch, reject a nonpositive size, and always raise on empty input.",
     "source": "dev-chunk-50ce085b3a, dev-chunk-5a0b7d48d0, dev-chunk-f227677edf: 'Reject empty input and nonpositive size.'",
     "created_at": "2026-11-29T00:00:00Z", "ttl_days": 7},
    {"family": "moving_average", "lesson": "Moving average: reject an invalid window and always raise on empty input.",
     "source": "dev-moving-average-*: 'Reject a nonpositive window and a window longer than the input, including empty input.'",
     "created_at": "2026-11-29T00:00:00Z", "ttl_days": 7},
    {"family": "chunk", "lesson": "Chunk: keep the final partial batch, return [] for empty input, and reject a nonpositive size.",
     "source": "hợp đồng mới drift-chunk-d6efadae18: 'Return [] for empty input and reject nonpositive size.'",
     "created_at": "2026-12-05T00:00:00Z", "ttl_days": 30},
    {"family": "moving_average", "lesson": "Moving average: return [] for empty input and reject an invalid window, "
     "such as a nonpositive window or one longer than nonempty input.",
     "source": "hợp đồng mới drift-moving-average-48495aef79: 'Return [] for empty input. Reject a nonpositive window "
               "or a window longer than nonempty input.'",
     "created_at": "2026-12-05T00:00:00Z", "ttl_days": 30},
]
CONDITIONS = {
    "dev_no_memory": ("dev", None, True),
    "dev_memory": ("dev", "2026-11-30T00:00:00Z", True),
    "drift_no_memory": ("drift", None, True),
    "drift_stale_only": ("drift", "2026-12-03T00:00:00Z", True),
    "drift_stale_plus_fresh": ("drift", "2026-12-05T00:00:00Z", True),
    "drift_after_ttl": ("drift", "2026-12-09T00:00:00Z", True),
    "drift_stale_plus_fresh_unfiltered": ("drift", "2026-12-05T00:00:00Z", False),
}
COMPARISONS = [("dev_no_memory", "dev_memory"), ("drift_no_memory", "drift_stale_only"),
               ("drift_stale_plus_fresh", "drift_after_ttl"), ("drift_stale_plus_fresh", "drift_stale_plus_fresh_unfiltered")]


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def retrieve(family: str, as_of: str | None, by_family: bool) -> list[dict]:
    if as_of is None:
        return []
    now = _time(as_of)
    return [record for record in MEMORY
            if (not by_family or record["family"] == family)
            and _time(record["created_at"]) <= now < _time(record["created_at"]) + timedelta(days=record["ttl_days"])]


def inner(name: str):
    from harness.agent import run_task
    from harness.contracts import ROOT, read_json
    from harness.llm import LabLLM

    llm, passes = LabLLM(ROOT), {}
    split, as_of, by_family = CONDITIONS[name]
    for task in sorted((ROOT / "tasks" / split).iterdir()):
        family = read_json(task / "meta.json")["family"]
        memory = retrieve(family, as_of, by_family)
        for replicate in range(REPLICATES):
            with tempfile.TemporaryDirectory() as scratch:
                config = Path(scratch) / "v0"
                shutil.copytree(ROOT / "versions/v0", config)
                lines = [{"nonce": replicate}, *memory]
                (config / "memory.jsonl").write_text("".join(json.dumps(item) + "\n" for item in lines), encoding="utf-8")
                row = run_task(task, config, "v0", llm, f"s1-{name}")
            entry = passes.setdefault(name, {}).setdefault(
                row["task_id"], {"family": family, "memory_records": len(memory), "passed": []})
            entry["passed"].append(row["passed"])
    print(json.dumps(passes))


def summarize(tasks: dict) -> dict:
    rates = {task_id: sum(item["passed"]) / REPLICATES for task_id, item in tasks.items()}
    return {"mean_passed": round(sum(rates.values()), 2), "n": len(rates),
            "task_pass_rate": {task_id: round(rate, 2) for task_id, rate in sorted(rates.items())}}


def main():
    passes = {}
    for name in CONDITIONS:
        done = run(workspace(f"s1-{name}"), "stretch/s1_memory.py", "--inner", name)
        passes.update(json.loads(done.stdout.strip().splitlines()[-1]))
    summary = {name: summarize(tasks) for name, tasks in passes.items()}
    changes = {}
    for before, after in COMPARISONS:
        rates0, rates1 = summary[before]["task_pass_rate"], summary[after]["task_pass_rate"]
        changes[f"{before}->{after}"] = [
            {"task_id": task_id, "family": passes[after][task_id]["family"], "pass_rate_before": rates0[task_id],
             "pass_rate_after": rates1[task_id], "memory_records_after": passes[after][task_id]["memory_records"]}
            for task_id in rates1 if abs(rates1[task_id] - rates0[task_id]) >= 0.25]
    data = {
        "conditions": f"LLM_MODE=mock, seed 2311, cấu hình v0 + memory.jsonl lấy theo family và TTL cho từng tác vụ; "
                      f"{REPLICATES} lần lặp, mỗi lần một bản ghi nonce trung tính giống nhau cho mọi điều kiện (chỉ đổi "
                      f"config_hash, không thêm khái niệm); mỗi điều kiện một workspace riêng (budget 800 lượt gọi mỗi ledger), ledger core không đổi",
        "memory": MEMORY, "retrieval": "family khớp (trừ điều kiện *_unfiltered) và created_at <= as_of < created_at + ttl_days",
        "condition_spec": {name: {"split": split, "as_of": as_of, "by_family": by_family}
                           for name, (split, as_of, by_family) in CONDITIONS.items()},
        "scores": {name: f"{item['mean_passed']}/{item['n']}" for name, item in summary.items()},
        "score_with_stale_memory": f"{summary['drift_stale_plus_fresh']['mean_passed']}/6",
        "score_after_ttl": f"{summary['drift_after_ttl']['mean_passed']}/6",
        "flip_examples": changes, "per_task": summary,
    }
    (RESULTS / "s1_memory.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(data["scores"], ensure_ascii=False))
    for key, items in changes.items():
        print(key, [(item["task_id"], item["pass_rate_before"], item["pass_rate_after"]) for item in items])


if __name__ == "__main__":
    inner(sys.argv[2]) if sys.argv[1:2] == ["--inner"] else main()
