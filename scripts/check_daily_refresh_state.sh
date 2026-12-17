#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "Project: $ROOT"
echo

if [[ -f logs/daily_refresh_publish.lock ]]; then
  echo "Lock file:"
  cat logs/daily_refresh_publish.lock
  echo
  PID="$(awk '{print $1}' logs/daily_refresh_publish.lock)"
  if [[ -n "${PID:-}" ]] && kill -0 "$PID" 2>/dev/null; then
    echo "Status: running (PID $PID)"
    ps -p "$PID" -o pid=,etime=,stat=,command=
  else
    echo "Status: not running (lock left by PID ${PID:-unknown})"
  fi
else
  echo "Status: no lock file found"
fi

echo
echo "Latest log lines:"
if [[ -f logs/daily_refresh_publish.log ]]; then
  tail -n 20 logs/daily_refresh_publish.log
else
  echo "No log file found"
fi

echo
echo "Running refresh processes:"
pgrep -af daily_refresh_publish.py || true