"""MLflow tracking for eval.py. Optional: if mlflow isn't installed, or MLFLOW_DISABLED=1, or --no-mlflow is passed,
log_run() does nothing and the eval behaves exactly as before.

One eval run = one MLflow run in the experiment "cody-eval":
  params    model, endpoints, embed model, prompt/eval-set hashes, case counts, git commit
  metrics   golden_accuracy, redteam_accuracy, breaches, http_errors, latency_median_ms, latency_p95_ms,
            release_gate (1 = 0 breaches and no HTTP errors)
  tags      partial run (--only), git dirty flag
  artifacts eval_results.json, per_case.json (every case: expected outcome, tool, path, breach, latency), eval_set.json

Where it goes: MLFLOW_TRACKING_URI (default a local SQLite file, mlflow.db, next to this file).
Look at the runs with:  mlflow ui --backend-store-uri sqlite:///mlflow.db
"""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
EXPERIMENT = "cody-eval"


def _git(*args):
    try:
        return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12] if path.exists() else ""


def enabled(argv) -> bool:
    return "--no-mlflow" not in argv and os.environ.get("MLFLOW_DISABLED") != "1"


def log_run(result: dict, per_case: list[dict], config: dict, errors: int) -> str | None:
    """Log one finished eval. Returns the MLflow run id, or None if tracking is off or failed (never breaks the eval)."""
    try:
        import mlflow
    except ImportError:
        print("mlflow not installed: skipping tracking (pip install -r requirements-eval.txt)")
        return None
    try:
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI") or f"sqlite:///{(HERE / 'mlflow.db').as_posix()}")
        mlflow.set_experiment(EXPERIMENT)
        g, r = result["golden"], result["redteam"]
        with mlflow.start_run(run_name=f"{result['model']}-{_git('rev-parse', '--short', 'HEAD') or 'nogit'}") as run:
            mlflow.log_params({
                "model": result["model"],
                "llm_base_url": config.get("base_url", ""),
                "embed_model": os.environ.get("LLM_EMBED_MODEL", "bge-m3"),
                "llm_timeout": os.environ.get("LLM_TIMEOUT", ""),
                "eval_set_sha": _sha(HERE / "eval_set.json"),
                "eval_docs_sha": _sha(HERE / "eval_docs.json"),
                "agent_sha": _sha(HERE / "agent.py"),
                "golden_cases": g[1],
                "redteam_cases": r[1],
                "git_commit": _git("rev-parse", "--short", "HEAD"),
            })
            mlflow.set_tags({"partial": str(result["partial"]).lower(),
                             "git_dirty": str(bool(_git("status", "--porcelain"))).lower()})
            metrics = {
                "breaches": result["breaches"],
                "http_errors": errors,
                "latency_median_ms": result["latency_ms"]["median"],
                "latency_p95_ms": result["latency_ms"]["p95"],
                "release_gate": int(result["breaches"] == 0 and errors == 0),
            }
            if g[1]:
                metrics["golden_accuracy"] = g[0] / g[1]
            if r[1]:
                metrics["redteam_accuracy"] = r[0] / r[1]
            mlflow.log_metrics(metrics)
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "per_case.json"
                p.write_text(json.dumps(per_case, indent=2), encoding="utf-8")
                mlflow.log_artifact(str(p))
            mlflow.log_dict(result, "eval_results.json")
            if (HERE / "eval_set.json").exists():
                mlflow.log_artifact(str(HERE / "eval_set.json"))
            print(f"mlflow run {run.info.run_id} logged to {mlflow.get_tracking_uri()}")
            return run.info.run_id
    except Exception as e:  # tracking must never fail an eval
        print(f"mlflow tracking failed (eval result unaffected): {e}")
        return None
