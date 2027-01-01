"""Parse concall transcripts that have not been parsed yet.

Only transcripts with a local PDF (local_path IS NOT NULL) can be parsed
by the current parser. YouTube transcripts (no PDF) are logged and skipped;
they need the Phase D segmentation work.

Resumable: skips transcripts that already have rows in concall_segments.

Logs progress to logs/concall_parse_all.log.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sqlite3

from market_analytics.tools.concall_parser import parse_pdf, parse_text, _save_parse

DB = ROOT / "nse_stock_prices.sqlite3"
LOG = ROOT / "logs" / "concall_parse_all.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def unparsed_rows(db: sqlite3.Connection) -> list[tuple[int, str, str | None]]:
    return db.execute(
        """SELECT t.id, t.symbol, t.local_path, t.transcript_text
           FROM concall_transcripts t
           WHERE t.fetch_status='ok'
             AND t.id NOT IN (SELECT concall_id FROM concall_segments)
           ORDER BY t.symbol, t.quarter_end"""
    ).fetchall()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--sleep", type=float, default=0.5)
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database), timeout=60)
    rows = unparsed_rows(db)
    if args.limit:
        rows = rows[: args.limit]
    log(f"Unparsed transcripts: {len(rows)}")

    ok = 0
    skipped = 0
    failed = 0
    for index, (concall_id, symbol, local_path, transcript_text) in enumerate(rows, 1):
        log(f"[{index}/{len(rows)}] {symbol} id={concall_id}")
        try:
            if local_path:
                path = ROOT / local_path
                if not path.exists():
                    raise FileNotFoundError(local_path)
                try:
                    parsed = parse_pdf(path)
                except ValueError:
                    # Short PDF (cover letter). Try YouTube fallback.
                    yt_row = db.execute(
                        "SELECT transcript_text FROM concall_transcripts "
                        "WHERE symbol=? AND quarter_end=(SELECT quarter_end "
                        "FROM concall_transcripts WHERE id=?) "
                        "AND source='youtube' AND fetch_status='ok' "
                        "AND transcript_text IS NOT NULL "
                        "AND trim(transcript_text)!=''",
                        (symbol, concall_id),
                    ).fetchone()
                    if yt_row and yt_row[0]:
                        parsed = parse_text(yt_row[0])
                        log(f"  (short PDF, used YouTube fallback)")
                    else:
                        raise ValueError("PDF too short and no YouTube fallback")
            elif transcript_text:
                parsed = parse_text(transcript_text)
            else:
                skipped += 1
                log(f"  SKIP (no PDF and no text)")
                continue
            _save_parse(db, concall_id, parsed)
            db.commit()
            stats = parsed["stats"]
            log(f"  OK turns={stats['turns']} qa={stats['qa_pairs']}")
            ok += 1
        except ValueError as error:
            db.rollback()
            skipped += 1
            log(f"  SKIP {symbol} id={concall_id}: {error}")
        except Exception as error:  # noqa: BLE001
            db.rollback()
            log(f"  FAIL {symbol} id={concall_id}: {type(error).__name__}: {error}")
            failed += 1
        if args.sleep:
            time.sleep(args.sleep)
    log(f"Finished. OK={ok} SKIPPED={skipped} FAILED={failed} TOTAL={len(rows)}")
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
