"""Rebuild the news search index, then retag untagged news rows.

Logs to logs/retag_news_all.log.
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "logs" / "retag_news_all.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def run(cmd: list[str]) -> int:
    log("RUN: " + " ".join(cmd))
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if result.stdout.strip():
        log("OUT: " + result.stdout.strip())
    if result.stderr.strip():
        log("ERR: " + result.stderr.strip())
    return result.returncode


def main() -> int:
    log("Start")
    rc = run([sys.executable, "-m", "market_analytics.tools.nse_search_index"])
    if rc != 0:
        log("Index rebuild failed")
        return rc
    rc = run([sys.executable, "-m", "market_analytics.tools.news_schema", "--retag"])
    if rc != 0:
        log("Retag failed")
        return rc
    log("Done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
