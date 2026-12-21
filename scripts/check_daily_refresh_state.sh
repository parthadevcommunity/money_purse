#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

KILL=false
if [[ "${1:-}" == "--kill" ]]; then
  KILL=true
fi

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
    if $KILL; then
      echo
      echo "Killing PID $PID and any child processes..."
      pkill -TERM -P "$PID" 2>/dev/null || true
      kill -TERM "$PID" 2>/dev/null || true
      for _ in $(seq 1 20); do
        kill -0 "$PID" 2>/dev/null || break
        sleep 0.5
      done
      if kill -0 "$PID" 2>/dev/null; then
        echo "Process did not stop; sending SIGKILL."
        pkill -KILL -P "$PID" 2>/dev/null || true
        kill -KILL "$PID" 2>/dev/null || true
      fi
      rm -f logs/daily_refresh_publish.lock
      echo "Lock removed."
    fi
  else
    echo "Status: not running (lock left by PID ${PID:-unknown})"
    if $KILL; then
      rm -f logs/daily_refresh_publish.lock
      echo "Stale lock removed."
    fi
  fi
else
  echo "Status: no lock file found"
fi

echo
LATEST_LOG="$(ls -t logs/daily_refresh_publish_*.log 2>/dev/null | head -n 1 || true)"
if [[ -n "${LATEST_LOG:-}" ]]; then
  echo "Latest log file: $LATEST_LOG"
  echo "Latest log lines:"
  tail -n 20 "$LATEST_LOG"
else
  # Fall back to the legacy single log name.
  if [[ -f logs/daily_refresh_publish.log ]]; then
    echo "Latest log file: logs/daily_refresh_publish.log"
    tail -n 20 logs/daily_refresh_publish.log
  else
    echo "No log file found"
  fi
fi

echo
echo "Running refresh processes:"
pgrep -af daily_refresh_publish.py || true