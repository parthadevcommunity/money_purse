#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Prefer the Python that has 'requests' installed (framework build). Homebrew's
# python3 may be a different version without requests, which breaks macro_factor_data.
export PATH="/Library/Frameworks/Python.framework/Versions/3.12/bin:$PATH"

python3 macro_factor_data.py
python3 publish_rank_history.py
python3 build_stock_history.py --dataset value
python3 build_stock_history.py --dataset growth
python3 publish_value_ranks.py
python3 publish_growth_ranks.py
python3 publish_stock_trends.py
python3 -m market_analytics.publishing.publish_breakout_stocks
python3 -m market_analytics.publishing.publish_52w_high
git add docs

if git diff --cached --quiet -- docs; then
  echo "No rank changes to publish."
  exit 0
fi

git commit -m "Publish V2 rank snapshots" -- docs
git push origin HEAD:main
