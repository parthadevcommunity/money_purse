#!/usr/bin/env python3
"""Append a dated session entry to docs/conversation-log.md."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "docs" / "conversation-log.md"
IST = ZoneInfo("Asia/Kolkata")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goal", required=True, help="One-line goal")
    parser.add_argument("--changed", default="", help="Files and tables changed")
    parser.add_argument("--checked", default="", help="What was checked and the result")
    parser.add_argument("--open", dest="open_items", default="", help="Still open or blocked")
    parser.add_argument("--next", dest="next_step", default="", help="Next step")
    parser.add_argument("--date", help="Override date (YYYY-MM-DD)")
    args = parser.parse_args()

    now = datetime.now(IST)
    day = args.date or now.strftime("%Y-%m-%d")
    stamp = now.strftime("%H:%M IST")

    lines = [f"## {day} - {args.goal.strip()}", ""]
    lines.append(f"- Time: {stamp}")
    if args.changed:
        lines.append(f"- Changed: {args.changed.strip()}")
    if args.checked:
        lines.append(f"- Checked: {args.checked.strip()}")
    if args.open_items:
        lines.append(f"- Open: {args.open_items.strip()}")
    if args.next_step:
        lines.append(f"- Next: {args.next_step.strip()}")
    lines.append("")

    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        if LOG.stat().st_size and not LOG.read_text(encoding="utf-8").endswith("\n"):
            handle.write("\n")
        handle.write("\n".join(lines) + "\n")
    print(f"Appended entry to {LOG}")


if __name__ == "__main__":
    main()
