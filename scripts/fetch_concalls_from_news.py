"""Fetch concall transcripts triggered by NSE/BSE concall schedule announcements.

Scans exchange_announcements for rows whose title mentions a conference call
or earnings call. For each new announcement (not yet processed), it checks if
the symbol already has a transcript for the relevant quarter. If not, it runs
the concall fetch for that symbol.

Resumable: it tracks processed announcements by post_id in a small state file.

Usage:
    python3 scripts/fetch_concalls_from_news.py
    python3 scripts/fetch_concalls_from_news.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "nse_stock_prices.sqlite3"
STATE = ROOT / "reports" / "concall_news_state.json"
LOG = ROOT / "logs" / "fetch_concalls_from_news.log"


def log(msg: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {msg}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def load_state() -> set[str]:
    if STATE.exists():
        try:
            data = json.loads(STATE.read_text())
            return set(data.get("processed", []))
        except (json.JSONDecodeError, OSError):
            return set()
    return set()


def save_state(processed: set[str]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({"processed": sorted(processed)}, indent=2))


def find_new_concall_announcements(db: sqlite3.Connection, processed: set[str]) -> list[dict]:
    """Find exchange announcements about concall schedules that are not yet processed."""
    rows = db.execute(
        """SELECT post_id, symbols, company, title, published_at
           FROM exchange_announcements
           WHERE (lower(title) LIKE '%conference call%'
                  OR lower(title) LIKE '%earnings call%'
                  OR lower(title) LIKE '%investor call%')
             AND symbols IS NOT NULL AND symbols != ''"""
    ).fetchall()
    results = []
    for post_id, symbols, company, title, published_at in rows:
        if post_id in processed:
            continue
        # Use the first symbol from the symbols column
        symbol = symbols.split(',')[0].strip().upper()
        if not symbol:
            continue
        results.append({
            "post_id": post_id,
            "symbol": symbol,
            "company": company,
            "title": title,
            "published_at": published_at,
        })
    return results


def has_recent_transcript(db: sqlite3.Connection, symbol: str) -> bool:
    """Check if the symbol already has a transcript for the latest quarter."""
    row = db.execute(
        "SELECT MAX(quarter_end) FROM concall_transcripts WHERE symbol=?",
        (symbol,),
    ).fetchone()
    latest = row[0] if row else None
    if latest is None:
        return False
    # If the latest transcript is from the current or previous quarter, skip.
    from datetime import date
    now = date.today()
    # Current quarter end
    if now.month <= 3:
        current_qe = f"{now.year}-03-31"
    elif now.month <= 6:
        current_qe = f"{now.year}-06-30"
    elif now.month <= 9:
        current_qe = f"{now.year}-09-30"
    else:
        current_qe = f"{now.year}-12-31"
    # If latest transcript is within one quarter of current, we have it.
    if latest >= current_qe:
        return True
    # Also check previous quarter
    prev_quarters = {
        "2026-12-31": "2026-09-30",
        "2026-09-30": "2026-06-30",
        "2026-06-30": "2026-03-31",
        "2026-03-31": "2025-12-31",
    }
    if latest == prev_quarters.get(current_qe):
        return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--dry-run", action="store_true", help="List announcements without fetching")
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database))
    db.row_factory = sqlite3.Row
    processed = load_state()
    announcements = find_new_concall_announcements(db, processed)

    log(f"Found {len(announcements)} new concall schedule announcements")

    fetched = 0
    skipped = 0
    failed = 0

    for ann in announcements:
        symbol = ann["symbol"]
        log(f"  {symbol} ({ann.get('company', '')}): {ann['title'][:80]}")

        if args.dry_run:
            continue

        if has_recent_transcript(db, symbol):
            log(f"    SKIP (already has recent transcript)")
            skipped += 1
            processed.add(ann["post_id"])
            continue

        # Run the concall fetch for this symbol
        cmd = [
            sys.executable, "-u", "scripts/run_concall_fetch_all.py",
            "--database", str(args.database),
            "--symbols", symbol,
            "--quarters", "1",
            "--sleep", "1",
        ]
        try:
            result = subprocess.run(
                cmd, cwd=ROOT, check=True, capture_output=True, text=True, timeout=300,
            )
            log(f"    OK: fetch completed")
            fetched += 1
        except subprocess.TimeoutExpired:
            log(f"    TIMEOUT: {symbol}")
            failed += 1
        except subprocess.CalledProcessError as e:
            err = (e.stderr or "").strip().splitlines()
            log(f"    FAIL: {symbol}: {err[-1] if err else e.returncode}")
            failed += 1

        processed.add(ann["post_id"])

    if not args.dry_run:
        save_state(processed)

    db.close()
    log(f"Done. fetched={fetched} skipped={skipped} failed={failed} total={len(announcements)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
