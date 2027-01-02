#!/usr/bin/env python3
"""Run a named pipeline (all stages) with per-stage logging."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_analytics.pipelines import run_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pipeline", help="Pipeline key from config/pipelines.json")
    args = parser.parse_args()
    result = run_pipeline(args.pipeline)
    print(result.get("error") or "done", flush=True)
    return 1 if result.get("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
