#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="$(command -v python3)"
LABEL="com.parthadevcommunity.moneypurse.news-llm-tag-daemon"
AGENT_DIR="$HOME/Library/LaunchAgents"
AGENT_PATH="$AGENT_DIR/$LABEL.plist"
LOG_DIR="$ROOT/logs"

mkdir -p "$AGENT_DIR" "$LOG_DIR"
"$PYTHON" - "$ROOT" "$PYTHON" "$AGENT_PATH" "$LABEL" <<'PY'
import plistlib
import sys
from pathlib import Path

root, python, agent_path, label = sys.argv[1:]
root = Path(root)
env = {
    "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
    "PYTHONUNBUFFERED": "1",
}
plist = {
    "Label": label,
    "ProgramArguments": [python, "-u", str(Path(root) / "scripts" / "run_news_llm_tag_daemon.py")],
    "WorkingDirectory": str(root),
    "KeepAlive": True,
    "RunAtLoad": True,
    "StandardOutPath": str(Path(root) / "logs" / "news_llm_tag_daemon.log"),
    "StandardErrorPath": str(Path(root) / "logs" / "news_llm_tag_daemon_error.log"),
    "EnvironmentVariables": env,
}
with open(agent_path, "wb") as stream:
    plistlib.dump(plist, stream)
PY

launchctl bootout "gui/$(id -u)" "$AGENT_PATH" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$AGENT_PATH"
launchctl enable "gui/$(id -u)/$LABEL"
echo "Installed $LABEL to run the news LLM tag daemon continuously."
echo "Logs: $LOG_DIR/news_llm_tag_daemon.log"
"