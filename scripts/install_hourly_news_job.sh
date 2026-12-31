#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="$(command -v python3)"
LABEL="com.parthadevcommunity.moneypurse.hourly-news"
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
    "ProgramArguments": [python, str(Path(root) / "hourly_news.py")],
    "WorkingDirectory": str(root),
    "StartInterval": 3600,
    "StandardOutPath": str(Path(root) / "logs" / "hourly_news.log"),
    "StandardErrorPath": str(Path(root) / "logs" / "hourly_news_error.log"),
    "EnvironmentVariables": env,
}
with open(agent_path, "wb") as stream:
    plistlib.dump(plist, stream)

# Trendlyne market-hours job: every 15 minutes, Mon-Fri, 08:00 to 17:00 local
# time (IST on this machine). The system time zone sets the schedule time.
trendlyne_label = label.replace("hourly-news", "trendlyne-news")
trendlyne_path = agent_path.replace(label, trendlyne_label)
calendar = []
for weekday in range(1, 6):
    for hour in range(8, 17):
        for minute in (0, 15, 30, 45):
            calendar.append({
                "Weekday": weekday, "Hour": hour, "Minute": minute,
            })
trendlyne_plist = {
    "Label": trendlyne_label,
    "ProgramArguments": [python, str(Path(root) / "trendlyne_news.py")],
    "WorkingDirectory": str(root),
    "StartCalendarInterval": calendar,
    "StandardOutPath": str(Path(root) / "logs" / "trendlyne_news.log"),
    "StandardErrorPath": str(Path(root) / "logs" / "trendlyne_news_error.log"),
    "EnvironmentVariables": env,
}
with open(trendlyne_path, "wb") as stream:
    plistlib.dump(trendlyne_plist, stream)
PY

launchctl bootout "gui/$(id -u)" "$AGENT_PATH" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$AGENT_PATH"
launchctl enable "gui/$(id -u)/$LABEL"
echo "Installed $LABEL to run the hourly news parsers every hour while the laptop is on."

TRENDLYNE_LABEL="com.parthadevcommunity.moneypurse.trendlyne-news"
TRENDLYNE_PATH="$AGENT_DIR/$TRENDLYNE_LABEL.plist"
launchctl bootout "gui/$(id -u)" "$TRENDLYNE_PATH" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$TRENDLYNE_PATH"
launchctl enable "gui/$(id -u)/$TRENDLYNE_LABEL"
echo "Installed $TRENDLYNE_LABEL to run Trendlyne news every 15 minutes, Mon-Fri 08:00-17:00 local time."
echo "Logs: $LOG_DIR"
