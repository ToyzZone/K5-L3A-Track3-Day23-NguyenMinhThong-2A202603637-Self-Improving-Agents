"""S2: five dev-grounded candidates, pick the best on val, re-check the pick on val_b, compare with simulation."""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.contracts import read_json  # noqa: E402
from starter.guard import check_candidate  # noqa: E402
from stretch.common import eval_split, summary, workspace, write  # noqa: E402
from tools.lock import val_index  # noqa: E402
from tools.winners_curse import simulate  # noqa: E402

CANDIDATES = {
    "chunk_locked": ("chunk:edge_empty", "dev-chunk-*", "When dividing items into batches, keep the final partial batch "
                     "and reject empty input and a nonpositive size."),
    "chunk_alt": ("chunk:edge_empty", "dev-chunk-*", "Chunking must keep the final partial batch and reject empty input "
                  "and nonpositive size."),
    "dedupe": ("dedupe:edge_order", "dev-dedupe-*", "When deduplicating, keep the first occurrence of each item in "
               "encounter order, accept lists as items, support reversing the output, and drop the configured sentinel."),
    "moving_average": ("moving_average:edge_window", "dev-moving-average-*", "For rolling means, reject a nonpositive "
                       "window and a window longer than the input, including empty input."),
    "round_money": ("round_money:edge_rounding", "dev-round-money-*", "For money, use the configured default amount "
                    "when value is an empty string and preserve exact large amounts."),
}
RULE = "Chọn số bài val đạt cao nhất; hòa thì token mỗi tác vụ thấp hơn; hòa nữa thì tên theo thứ tự chữ cái."


def build(ws: Path, name: str, lesson: str) -> Path:
    target = ws / "candidates" / f"s2_{name}"
    shutil.copytree(ws / "versions/v0", target)
    prompt = (target / "system_prompt.md").read_text(encoding="utf-8")
    (target / "system_prompt.md").write_text(prompt + lesson + "\n", encoding="utf-8")
    return target


def main():
    ws = workspace("s2")
    spec, index = read_json(ws / "MUTABLE.json"), val_index(ws)
    v0_val = summary(eval_split(ws, "val", ws / "versions/v0", ws / "results/s2_v0_val.jsonl"))
    scored = []
    for name, (cluster, source, lesson) in CANDIDATES.items():
        config = build(ws, name, lesson)
        guard = check_candidate(ws / "versions/v0", config, spec, index)
        if not guard.ok:
            raise SystemExit(f"{name} bị guard chặn: {guard.reason_codes}")
        val = summary(eval_split(ws, "val", config, ws / f"results/s2_{name}_val.jsonl"))
        scored.append({"name": name, "target_cluster": cluster, "dev_source": source, "lesson": lesson,
                       "guard": "PASS", "val": val, "val_delta_pp": round(100 * (val["rate"] - v0_val["rate"]), 2)})
    best = min(scored, key=lambda item: (-item["val"]["passed"], item["val"]["tokens_per_task"], item["name"]))
    v0_val_b = summary(eval_split(ws, "val_b", ws / "versions/v0", ws / "results/s2_v0_val_b.jsonl"))
    best_val_b = summary(eval_split(ws, "val_b", ws / "candidates" / f"s2_{best['name']}",
                                    ws / f"results/s2_{best['name']}_val_b.jsonl"))
    sim = simulate()
    write("s2_search.json", {
        "conditions": "LLM_MODE=mock, seed 2311; mọi ứng viên sửa một dòng system_prompt.md, qua guard thật, "
                      "chạy trong workspace riêng (ledger core không đổi)",
        "k": len(scored), "selection_rule": RULE, "v0_val": v0_val, "candidates": scored,
        "val_scores": {item["name"]: item["val"]["passed"] for item in scored},
        "selected": best["name"], "selected_val_rate": best["val"]["rate"],
        "v0_val_b": v0_val_b, "selected_val_b": best_val_b,
        "selected_val_b_delta_pp": round(100 * (best_val_b["rate"] - v0_val_b["rate"]), 2),
        "selected_val_delta_pp": best["val_delta_pp"],
        "simulation": {**sim, "candidates": 5, "tasks": 40,
                       "expected_optimism_pp": round(100 * (sim["mean_best"] - sim["true_rate"]), 2)},
    })


if __name__ == "__main__":
    main()
