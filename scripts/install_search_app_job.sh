#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="$(command -v python3)"
LABEL="com.parthadevcommunity.moneypurse.nse-search"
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
plist = {
    "Label": label,
    "ProgramArguments": [python, str(Path(root) / "nse_search_app.py")],
    "WorkingDirectory": str(root),
    "RunAtLoad": True,
    "KeepAlive": True,
    "StandardOutPath": str(Path(root) / "logs" / "nse_search.log"),
    "StandardErrorPath": str(Path(root) / "logs" / "nse_search_error.log"),
    "EnvironmentVariables": {
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "PYTHONUNBUFFERED": "1",
    },
}
with open(agent_path, "wb") as stream:
    plistlib.dump(plist, stream)
PY

launchctl bootout "gui/$(id -u)" "$AGENT_PATH" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$AGENT_PATH"
launchctl enable "gui/$(id -u)/$LABEL"
echo "Installed $LABEL to run the NSE search app and restart it if it stops."
echo "Logs: $LOG_DIR"