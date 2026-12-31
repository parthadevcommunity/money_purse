#!/usr/bin/env python3
"""Run one news poller daemon. Pass --source and --interval."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_analytics.tools.news_poller import main

if __name__ == "__main__":
    raise SystemExit(main())
PY