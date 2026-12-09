"""S3: GEPA rewrites system_prompt.md on dev through OpenRouter (task agent via the harness, reflection via dspy.LM), then the core lock, val and gate judge it."""
import json
import os
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dspy  # noqa: E402
import gepa  # noqa: E402
from gepa.core.adapter import EvaluationBatch  # noqa: E402
from gepa.strategies.instruction_proposal import InstructionProposalSignature  # noqa: E402

from harness.agent import run_task  # noqa: E402
from harness.contracts import read_json  # noqa: E402
from harness.llm import PRICES, LabLLM, env_file  # noqa: E402
from harness.proposals import Proposal  # noqa: E402
from starter.propose import make_candidate  # noqa: E402
from stretch.common import REPO, RESULTS, fresh_workspace, run, workspace  # noqa: E402

MAX_METRIC_CALLS = 60
MINIBATCH = 3
CHAR_CAP = 1000
MODE = "live"
TEMPLATE = InstructionProposalSignature.default_prompt_template.replace(
    "Provide the new instructions within ``` blocks.",
    f"Keep every requirement of the current instruction unless the feedback shows it is wrong. "
    f"The new instruction must be general guidance for any Python repair task, plain text, at most {CHAR_CAP} characters.\n\n"
    "Provide the new instructions within ``` blocks.")


def feedback(row: dict) -> str:
    tests = [event for event in row["events"] if event["type"] == "test_result"]
    if row["passed"]:
        return "Correct. The repair passed the visible example test and the full behaviour check."
    if not any(event["passed"] for event in tests if event["suite"] == "visible"):
        return f"Incorrect. No attempt passed the visible example test ({len(tests)} attempts)."
    tags = ", ".join(row["failed_tags"]) or "unlabelled"
    return f"Incorrect. The repair passed the visible example test but failed the full behaviour check on: {tags}."


class HarnessAdapter:
    """Scores a candidate prompt exactly as core does: one run_task per dev task, in the mode LabLLM reads."""

    propose_new_texts = None

    def __init__(self, ws: Path):
        self.ws, self.llm, self.run_id = ws, LabLLM(ws), f"s3-gepa-{uuid.uuid4().hex}"
        self.configs = {(ws / "versions/v0/system_prompt.md").read_text(encoding="utf-8"): ws / "versions/v0"}
        self.calls, self.log = 0, []

    def config(self, prompt: str) -> Path:
        if prompt not in self.configs:
            out = self.ws / ".work/s3" / f"c{len(self.configs)}" / "v1"
            proposal = Proposal("edit_prompt", "system_prompt.md", prompt, "gepa", "gepa", 0.0, 0.0)
            self.configs[prompt] = make_candidate(proposal, self.ws / "versions/v0", out)
        return self.configs[prompt]

    def evaluate(self, batch, candidate, capture_traces=False):
        prompt, rows = candidate["system_prompt"], []
        config = self.config(prompt)
        for task in batch:
            self.calls += 1
            row = run_task(Path(task), config, "s3", self.llm, self.run_id)
            tokens = row["usage"]["prompt_tokens"] + row["usage"]["completion_tokens"]
            self.log.append({"config": config.relative_to(self.ws).as_posix(), "task_id": row["task_id"], "passed": row["passed"], "tokens": tokens})
            rows.append({"task_id": row["task_id"], "issue": (Path(task) / "issue.md").read_text(encoding="utf-8").strip(),
                         "passed": row["passed"], "feedback": feedback(row)})
        return EvaluationBatch(outputs=rows, scores=[float(row["passed"]) for row in rows],
                               trajectories=rows if capture_traces else None)

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        records = [{"Inputs": {"issue": row["issue"]}, "Generated Outputs": "pass" if row["passed"] else "fail",
                    "Feedback": row["feedback"]} for row in eval_batch.trajectories]
        return {name: records for name in components_to_update}


def ledger(ws: Path) -> dict:
    rows = [json.loads(line) for line in (ws / "results/llm_usage.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    return {"calls": len(rows), "cost_usd": sum(float(row["cost_usd"]) for row in rows), "modes": sorted({row["mode"] for row in rows})}


def tokens_per_task(log: list[dict], config: str, task_ids: set[str]) -> float:
    rows = [row for row in log if row["config"] == config and row["task_id"] in task_ids]
    seen = {row["task_id"]: row["tokens"] for row in rows}
    return sum(seen.values()) / len(seen)


def optimize(ws: Path, reflect) -> tuple[gepa.GEPAResult, HarnessAdapter, list[str], list[str]]:
    dev = sorted(str(path) for path in (ws / "tasks/dev").iterdir() if path.is_dir())
    train, val = dev[1::2], dev[0::2]
    adapter = HarnessAdapter(ws)
    seed = {"system_prompt": (ws / "versions/v0/system_prompt.md").read_text(encoding="utf-8")}
    # GEPA checks its budget between iterations, so leave room for one full iteration (two minibatches and a valset pass).
    budget = MAX_METRIC_CALLS - 2 * MINIBATCH - len(val)
    result = gepa.optimize(seed_candidate=seed, trainset=train, valset=val, adapter=adapter, reflection_lm=reflect,
                           reflection_prompt_template=TEMPLATE, reflection_minibatch_size=MINIBATCH,
                           max_metric_calls=budget, seed=0, raise_on_exception=True)
    assert adapter.calls <= MAX_METRIC_CALLS, f"{adapter.calls} metric calls"
    return result, adapter, train, val


def gate(prompt: str, hypothesis: str, predicted_delta_pp: float, predicted_token_change_pct: float) -> dict:
    ws = fresh_workspace("s3")
    cluster = read_json(ws / "results/failure_clusters.json")[0]["key"]
    proposal = Proposal("edit_prompt", "system_prompt.md", prompt, cluster, hypothesis,
                        round(predicted_delta_pp, 2), round(predicted_token_change_pct, 2))
    make_candidate(proposal, ws / "versions/v0", ws / "candidates/v1")
    lock = run(ws, "run.py", "lock", check=False, mode=MODE)
    record = {"gate_workspace": str(ws), "diff": (ws / "candidates/v1.diff").read_text(encoding="utf-8"),
              "candidate": read_json(ws / "results/candidate.json"), "lock_exit": lock.returncode,
              "lock_output": (lock.stdout + lock.stderr).strip()[-400:]}
    if lock.returncode == 0:
        run(ws, "run.py", "val", "--version", "v1", mode=MODE)
        verdict = run(ws, "run.py", "gate", check=False, mode=MODE)
        record.update(gate_exit=verdict.returncode, gate_report=read_json(ws / "results/gate_report.json"))
    record["gate_ledger"] = ledger(ws)
    return record


def judge(record: dict) -> dict:
    """Gate GEPA's best prompt; when GEPA keeps v0, gate the best new prompt on dev as a labelled control."""
    seed, *new = record["candidates"]
    if not new:
        return {"decision": "GEPA không đề xuất prompt mới nào, nên không có ứng viên để gate."}
    pick = max(new, key=lambda c: (c["dev_val_score"], -c["index"]))
    kept_v0 = record["best_index"] == 0
    hypothesis = ("Đối chứng: GEPA giữ v0 vì không prompt mới nào hơn v0 trên dev; đây là prompt mới tốt nhất trên dev, "
                  "gate dự kiến từ chối." if kept_v0 else
                  "GEPA viết lại system prompt từ phản hồi trên dev; nhắm cả ba cụm lỗi dev, cụm lớn nhất được ghi làm đích.")
    val_ids = set(record["dev_valset"])
    tokens = {c["config"]: tokens_per_task(record["metric_log"], c["config"], val_ids) for c in (seed, pick)}
    verdict = gate(pick["system_prompt"], hypothesis, 100 * (pick["dev_val_score"] - seed["dev_val_score"]),
                   100 * (tokens[pick["config"]] / tokens[seed["config"]] - 1))
    return {**verdict, "gated_index": pick["index"], "gated_role": "control" if kept_v0 else "best",
            "decision": verdict.get("gate_report", {}).get("decision", "Guard hoặc lock từ chối ứng viên")}


def usage_rows(lm: dspy.LM, model: str) -> list[dict]:
    rows = []
    for entry in lm.history:
        usage = entry.get("usage") or {}
        prompt, completion = usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0
        listed = entry.get("cost") is None and model in PRICES
        cost = prompt * float(PRICES[model][0]) + completion * float(PRICES[model][1]) if listed else entry.get("cost")
        rows.append({"ts": entry.get("timestamp"), "model": entry.get("model"), "response_model": entry.get("response_model"),
                     "prompt_tokens": prompt, "completion_tokens": completion, "cost_usd": cost,
                     "cost_source": "harness PRICES" if listed else "litellm"})
    return rows


def main():
    config = {**env_file(REPO / ".env.example"), **env_file(REPO / ".env")}
    if not config.get("OPENROUTER_API_KEY"):
        sys.exit("S3 cần OPENROUTER_API_KEY trong .env")
    for key in ("OPENROUTER_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "LLM_MODEL_BACKUP"):
        os.environ[key] = config[key]
    os.environ["LLM_MODE"] = MODE
    model = config["LLM_MODEL"]
    lm = dspy.LM("openrouter/" + model, cache=False, temperature=1.0, max_tokens=4000)
    def reflect(prompt):
        return (lm(messages=prompt) if isinstance(prompt, list) else lm(prompt))[0]

    result, adapter, train, val = optimize(workspace("s3-opt"), reflect)
    usage = usage_rows(lm, model)
    with (RESULTS / "s3_usage.jsonl").open("w", encoding="utf-8") as stream:
        stream.writelines(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in usage)
    scores = result.val_aggregate_scores
    record = {
        "reflection_lm": {"model": model, "via": "dspy.LM (litellm openrouter/)", "calls": len(usage),
                          "cost_usd": sum(row["cost_usd"] or 0 for row in usage)},
        "task_agent": {"mode": MODE, "model": model, "via": "harness LabLLM", "api_host": urlsplit(config["LLM_BASE_URL"]).hostname,
                       "ledger": ledger(adapter.ws)},
        "max_metric_calls": MAX_METRIC_CALLS, "metric_calls": adapter.calls, "gepa_total_metric_calls": result.total_metric_calls,
        "dev_trainset": [Path(path).name for path in train], "dev_valset": [Path(path).name for path in val],
        "reflection_template": TEMPLATE,
        "candidates": [{"index": i, "parents": result.parents[i], "dev_val_score": scores[i], "chars": len(c["system_prompt"]),
                        "config": adapter.configs[c["system_prompt"]].relative_to(adapter.ws).as_posix(),
                        "system_prompt": c["system_prompt"]} for i, c in enumerate(result.candidates)],
        "best_index": result.best_idx, "metric_log": adapter.log,
    }
    record.update(judge(record))
    (RESULTS / "s3_gepa.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"metric calls {adapter.calls}, reflection calls {len(usage)}, candidates {len(result.candidates)}, decision {record['decision']}")


if __name__ == "__main__":
    main()
