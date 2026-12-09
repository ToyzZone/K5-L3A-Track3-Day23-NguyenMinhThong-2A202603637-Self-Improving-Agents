"""Shared helpers for stretch runs: each run happens in a throwaway copy so the core ledger stays clean."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "results"
SKIP = shutil.ignore_patterns(".git", ".venv", ".cache", ".work", "__pycache__", "llm_cache", ".audit", "score_public.json", ".env")


def workspace(tag: str) -> Path:
    path = Path(tempfile.mkdtemp(prefix=f"t3d23-{tag}-")) / "ws"
    shutil.copytree(REPO, path, ignore=SKIP)
    (path / "results/llm_usage.jsonl").write_text("", encoding="utf-8")
    return path


STALE = ["candidates/v1", "candidates/v1.diff", "results/candidate.json", "results/lock.json", "results/gate_report.json",
         "results/runs/v0-val.jsonl", "results/runs/v1-val.jsonl", "results/rollback.json", "results/FREEZE.json"]


def fresh_workspace(tag: str) -> Path:
    """A workspace copy with the core candidate, lock and val evidence removed, ready for a new candidate."""
    ws = workspace(tag)
    for rel in STALE:
        path = ws / rel
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    return ws


def run(ws: Path, *args: str, check: bool = True, mode: str = "mock") -> subprocess.CompletedProcess:
    env = {**os.environ, "LLM_MODE": mode, "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, *args], cwd=ws, env=env, capture_output=True, text=True)
    if check and done.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} -> {done.returncode}\n{done.stdout}\n{done.stderr}")
    return done


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def eval_split(ws: Path, split: str, config: Path, out: Path) -> list[dict]:
    run(ws, "tools/eval_split.py", "--split", split, "--config", str(config), "--out", str(out))
    return read_jsonl(out)


def summary(rows: list[dict]) -> dict:
    tokens = sum(row["usage"]["prompt_tokens"] + row["usage"]["completion_tokens"] for row in rows)
    return {"passed": sum(row["passed"] for row in rows), "n": len(rows),
            "rate": sum(row["passed"] for row in rows) / len(rows), "tokens_per_task": tokens / len(rows),
            "mode": rows[0]["mode"], "model": rows[0]["model"], "seed": rows[0]["seed"], "run_id": rows[0]["run_id"]}


def write(name: str, data: dict) -> None:
    (RESULTS / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote results/{name}")
