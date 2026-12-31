#!/usr/bin/env python3
"""Run the news alert builder and deliver unsent alerts."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    args = sys.argv[1:]
    cmd = [sys.executable, "-m", "market_analytics.tools.news_alerts",
           "--write", "--deliver", "--telegram", *args]
    raise SystemExit(subprocess.run(cmd, cwd=ROOT).returncode)
PY