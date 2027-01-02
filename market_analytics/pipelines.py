"""Helper to run pipeline stages with per-stage logging.

Each stage's stdout/stderr is written to a dedicated log file (append mode)
and also forwarded to the process's stdout/stderr so existing log-mirroring
infrastructure (e.g. daily_refresh_publish.py) continues to capture output.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from market_analytics import PROJECT_ROOT
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

PIPELINES_PATH = Path(__file__).parent.parent / "config" / "pipelines.json"


def _load_pipeline_defs() -> dict:
    """Load pipeline definitions from config/pipelines.json."""
    try:
        with open(PIPELINES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _stage_log_path(pipeline_key: str, stage_name: str) -> Path:
    """Return the log file path for a pipeline stage."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = stage_name.replace(" ", "_").replace("/", "-")
    return LOG_DIR / f"pipeline-{pipeline_key}-{safe_name}.log"


def run_stage(
    pipeline_key: str,
    stage_name: str,
    cmd: list[str],
    check: bool = True,
    log: str | None = None,
) -> subprocess.CompletedProcess:
    """Run a single pipeline stage, tee-ing output to its log and stdout.

    Args:
        pipeline_key: the pipeline name (e.g. "growth").
        stage_name: the stage display name.
        cmd: command list as passed to subprocess.run.
        check: whether to raise CalledProcessError on non-zero exit.

    Returns:
        CompletedProcess with the stage's output.
    """
    if log is None:
        # Look up configured log path in pipelines.json.
        defs = _load_pipeline_defs()
        pipeline = defs.get(pipeline_key, {})
        for stage in pipeline.get("stages", []):
            if stage.get("name") == stage_name and stage.get("log"):
                log = stage["log"]
                break
    if log is None:
        log_path = _stage_log_path(pipeline_key, stage_name)
    else:
        log_path = PROJECT_ROOT / log
    log_path.parent.mkdir(parents=True, exist_ok=True)

    # Open log file in append mode; stream output as it arrives.
    with open(log_path, "a", encoding="utf-8", buffering=1) as log_f:
        proc = subprocess.Popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        collected = []
        try:
            for line in iter(proc.stdout.readline, ""):
                collected.append(line)
                try:
                    log_f.write(line)
                    log_f.flush()
                except OSError:
                    pass
                try:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                except OSError:
                    pass
        finally:
            proc.wait()
        output = "".join(collected)

    proc.stdout = None  # type: ignore[attr-defined]
    proc._output = output  # type: ignore[attr-defined]

    if check and proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, cmd)

    # Provide a CompletedProcess-like object for callers.
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout=output, stderr="")


def run_pipeline(pipeline_key: str, stages_key: str = "stages") -> dict:
    """Run a full pipeline, executing all stages in order.

    Args:
        pipeline_key: key in pipelines.json (e.g. "growth").
        stages_key: key within the pipeline dict listing stage dicts.

    Returns:
        dict with "pipeline", "stages", "results" mapping stage name to
        CompletedProcess, and "failed" boolean.
    """
    defs = _load_pipeline_defs()
    pipeline = defs.get(pipeline_key)
    if not pipeline:
        return {"error": f"Unknown pipeline: {pipeline_key}", "failed": True}

    stages = pipeline.get(stages_key, [])
    results = {}
    failed = False

    for stage in stages:
        name = stage["name"]
        cmd = stage["cmd"]
        try:
            proc = run_stage(pipeline_key, name, cmd, check=True)
            results[name] = {"ok": True, "returncode": proc.returncode}
        except subprocess.CalledProcessError as e:
            results[name] = {
                "ok": False,
                "returncode": e.returncode,
                "cmd": e.cmd,
            }
            failed = True
            # Continue running remaining stages unless we want to stop.
            # Here we continue for visibility.
        except Exception as e:
            results[name] = {"ok": False, "error": str(e)}
            failed = True

    return {
        "pipeline": pipeline_key,
        "stages": [s["name"] for s in stages],
        "results": results,
        "failed": failed,
    }


if __name__ == "__main__":
    # Simple CLI: python3 -m market_analytics.pipelines <pipeline_key>
    import sys
    if len(sys.argv) < 2:
        print("Usage: python3 -m market_analytics.pipelines <pipeline_key>")
        sys.exit(1)
    key = sys.argv[1]
    out = run_pipeline(key)
    print(json.dumps(out, indent=2))