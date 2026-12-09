"""S4: let `claude -p` (no tools, dev-only input) propose the candidate, then run it through the core guard, lock, val and gate."""
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.contracts import read_json  # noqa: E402
from harness.proposals import parse_proposal  # noqa: E402
from starter.propose import build_reflection_prompt, make_candidate  # noqa: E402
from stretch.common import RESULTS, run, workspace  # noqa: E402

CLAUDE = ["claude", "-p", "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json"]
STALE = ["candidates/v1", "candidates/v1.diff", "results/candidate.json", "results/lock.json", "results/gate_report.json",
         "results/runs/v0-val.jsonl", "results/runs/v1-val.jsonl", "results/rollback.json", "results/FREEZE.json"]


def fresh_workspace() -> Path:
    ws = workspace("s4")
    for rel in STALE:
        path = ws / rel
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    return ws


def ask_claude(messages: list[dict]) -> tuple[str, dict]:
    with tempfile.TemporaryDirectory() as empty:
        done = subprocess.run([*CLAUDE, "--system-prompt", messages[0]["content"]], input=messages[-1]["content"],
                              cwd=empty, capture_output=True, text=True, timeout=600)
    if done.returncode != 0:
        raise RuntimeError(f"claude -p thoát {done.returncode}: {done.stderr[-500:]}")
    envelope = json.loads(done.stdout)
    text = envelope["result"]
    fenced = re.fullmatch(r"\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*", text, re.DOTALL)
    meta = {key: envelope.get(key) for key in ("model", "total_cost_usd", "num_turns", "duration_ms", "usage")}
    return (fenced[1] if fenced else text), meta


def main():
    ws = fresh_workspace()
    messages = build_reflection_prompt(read_json(ws / "results/failure_clusters.json"), ws / "versions/v0")
    raw, meta = ask_claude(messages)
    proposal = parse_proposal(raw)
    make_candidate(proposal, ws / "versions/v0", ws / "candidates/v1")
    lock = run(ws, "run.py", "lock", check=False)
    record = {"claude_cli": shlex.join(CLAUDE) + " --system-prompt <SYSTEM của starter/propose.py>",
              "claude_meta": meta, "input": json.loads(messages[-1]["content"]), "raw_proposal": raw,
              "diff": (ws / "candidates/v1.diff").read_text(encoding="utf-8"), "lock_exit": lock.returncode,
              "lock_output": (lock.stdout + lock.stderr).strip()[-400:]}
    if lock.returncode == 0:
        run(ws, "run.py", "val", "--version", "v1")
        gate = run(ws, "run.py", "gate", check=False)
        record.update(gate_exit=gate.returncode, gate_report=read_json(ws / "results/gate_report.json"))
    (RESULTS / "s4_claude_code.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"workspace {ws}\nlock {lock.returncode} gate {record.get('gate_exit')}")


if __name__ == "__main__":
    main()
