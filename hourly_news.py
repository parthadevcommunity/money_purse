#!/usr/bin/env python3
"""Run all hourly news captures (Trendlyne and Twitter) in one job."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPTS = (
    ("trendlyne_news.py",),
    ("twitter_news.py",),
    ("telegram_news.py", "--channels-file", "telegram_channels.txt", "--months", "6"),
    ("exchange_news.py",),
    ("run_news_alerts.py", "--recent-days", "1"),
)


def main() -> int:
    results: dict[str, int] = {}
    for command in SCRIPTS:
        script_name = command[0]
        script_path = ROOT / script_name
        print(f"=== {script_name} ===", flush=True)
        try:
            completed = subprocess.run(
                [sys.executable, str(script_path), *command[1:]],
                cwd=ROOT,
            )
            results[script_name] = completed.returncode
        except Exception as error:  # noqa: BLE001 - keep other sources running
            print(f"{script_name} failed to start: {error}", flush=True)
            results[script_name] = 1
    print(json.dumps({"results": results}, indent=2, ensure_ascii=False))
    return 0 if all(code == 0 for code in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
