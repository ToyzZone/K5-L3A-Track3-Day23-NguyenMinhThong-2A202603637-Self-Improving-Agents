"""S6: run val three times per version, each in a fresh workspace, then pass@3, pass^3 and drift alerts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stretch.common import eval_split, summary, workspace, write  # noqa: E402
from tools.drift_series import alerts, reliability  # noqa: E402

RUNS = 3
CONFIGS = {"v0": "versions/v0", "v1": "candidates/v1"}


def main():
    runs, matrices = [], {}
    for version, config in CONFIGS.items():
        outcomes = {}
        for attempt in range(1, RUNS + 1):
            ws = workspace(f"s6-{version}-{attempt}")
            rows = eval_split(ws, "val", ws / config, ws / f"results/s6-{version}-{attempt}.jsonl")
            runs.append({"version": version, "attempt": attempt, "split": "val", "fresh_workspace": True,
                         "cache_reused": False, **summary(rows)})
            for row in rows:
                outcomes.setdefault(row["task_id"], []).append(row["passed"])
        matrix = [outcomes[task_id] for task_id in sorted(outcomes)]
        matrices[version] = {**reliability(matrix), "k": RUNS, "n_tasks": len(matrix),
                             "tasks_flipping_between_runs": sum(len(set(row)) > 1 for row in matrix)}
    weekly = alerts()
    write("s6_reliability.json", {
        "conditions": "LLM_MODE=mock, seed 2311, temperature 0; mỗi lượt một workspace mới không có .cache/llm",
        "runs": runs, "reliability": matrices,
        "drift_series": weekly, "alert_weeks": [row["week"] for row in weekly if row["alert"]],
        "note": "Mock tất định nên pass@3 = pass^3; muốn thấy chênh lệch phải chạy live (STRETCH § S6).",
    })


if __name__ == "__main__":
    main()
