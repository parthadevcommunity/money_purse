#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

mkdir -p logs

PIDS="$(lsof -ti:8790 2>/dev/null || true)"
if [ -n "$PIDS" ]; then
  echo "Stopping existing web app on port 8790..."
  kill $PIDS 2>/dev/null || true
  sleep 2
fi

nohup python3 market_analytics/tools/nse_search_app.py --port 8790 \
  > logs/nse_search_app.log 2>&1 &

echo "Started web app on http://127.0.0.1:8790 (PID $!)"
echo "Log: logs/nse_search_app.log"
