#!/usr/bin/env python3
"""Load Nifty 500 concalls, parse them, delete PDFs, and build the RAG index.

The loader is resumable. It processes symbols from the latest Nifty 500
snapshot, fetches up to the latest N quarters from NSE, saves transcript text,
parses speaker turns and Q&A into SQLite, then deletes each successfully
extracted PDF to save disk space.

    python3 scripts/load_nifty500_concalls.py --limit 5 --build
    python3 scripts/load_nifty500_concalls.py
    python3 scripts/load_nifty500_concalls.py --symbols TCS INFY --build

Progress is written after each symbol to
``reports/nifty500_concalls_progress.json``. Re-run the same command to resume.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_analytics.tools.concall_parser import (  # noqa: E402
    _ensure_schema as ensure_parse_schema,
    _save_parse,
    parse_pdf,
)
from market_analytics.tools.concall_rag import build_index  # noqa: E402
from market_analytics.tools.concalls import (  # noqa: E402
    DEFAULT_DATABASE,
    RAW_DIR,
    last_quarter_ends,
    run_symbol,
)

DEFAULT_PROGRESS = ROOT / "reports" / "nifty500_concalls_progress.json"
NIFTY_INDEX = "NIFTY 500"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_progress(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    temp.replace(path)


def _nifty500_symbols(db: sqlite3.Connection, symbols: list[str] | None,
                      offset: int, limit: int | None) -> list[str]:
    snapshot = db.execute(
        "SELECT MAX(snapshot_date) FROM index_constituents WHERE index_name=?",
        (NIFTY_INDEX,),
    ).fetchone()[0]
    if not snapshot:
        raise RuntimeError("Nifty 500 snapshot not found. Run concall_rag nifty500 --apply first.")
    all_symbols = [
        str(row[0]).upper()
        for row in db.execute(
            "SELECT symbol FROM index_constituents WHERE index_name=? AND snapshot_date=? "
            "ORDER BY symbol",
            (NIFTY_INDEX, snapshot),
        )
    ]
    if symbols:
        wanted = {s.upper() for s in symbols}
        chosen = [s for s in all_symbols if s in wanted]
    else:
        chosen = all_symbols[offset:]
        if limit is not None:
            chosen = chosen[:limit]
    return chosen


def _parse_and_cleanup(db: sqlite3.Connection, symbol: str, delete_pdfs: bool) -> dict[str, Any]:
    rows = db.execute(
        "SELECT id, quarter_end, local_path FROM concall_transcripts "
        "WHERE symbol=? AND fetch_status='ok' AND local_path IS NOT NULL",
        (symbol,),
    ).fetchall()
    parsed = 0
    deleted = 0
    errors: list[str] = []
    keep_paths: set[Path] = set()
    for concall_id, quarter_end, local_path in rows:
        path = ROOT / local_path
        if not path.exists():
            errors.append(f"missing PDF for {quarter_end}: {local_path}")
            continue
        try:
            result = parse_pdf(path)
            _save_parse(db, int(concall_id), result)
            parsed += 1
        except Exception as error:  # noqa: BLE001 - keep the PDF for retry
            keep_paths.add(path.resolve())
            errors.append(f"parse {quarter_end}: {type(error).__name__}: {error}")
            continue
        if delete_pdfs:
            try:
                path.unlink()
                deleted += 1
                db.execute(
                    "UPDATE concall_transcripts SET local_path=NULL WHERE id=?",
                    (int(concall_id),),
                )
                db.commit()
            except OSError as error:
                errors.append(f"delete {quarter_end}: {type(error).__name__}: {error}")
    if delete_pdfs:
        symbol_dir = RAW_DIR / symbol.upper()
        if symbol_dir.exists():
            for candidate in symbol_dir.iterdir():
                if not candidate.is_file() or candidate.suffix.lower() != ".pdf":
                    continue
                if candidate.resolve() in keep_paths:
                    continue
                try:
                    candidate.unlink()
                    deleted += 1
                except OSError as error:
                    errors.append(
                        f"delete leftover {candidate.name}: {type(error).__name__}: {error}"
                    )
            try:
                symbol_dir.rmdir()
            except OSError:
                pass  # not empty because of kept files
    return {"parsed": parsed, "pdfs_deleted": deleted, "errors": errors}


def _fetch_with_retries(db: sqlite3.Connection, symbol: str, targets: list[Any],
                        retries: int) -> tuple[dict[str, Any] | None, str | None]:
    last_error: str | None = None
    for attempt in range(1, retries + 1):
        try:
            result = run_symbol(
                db, symbol, targets, apply=True, youtube_fallback=False
            )
            return result, None
        except Exception as error:  # noqa: BLE001 - record and retry
            last_error = f"{type(error).__name__}: {error}"
            try:
                db.rollback()
            except sqlite3.Error:
                pass
            print(f"  RETRY {symbol} {attempt}/{retries}: {last_error}", flush=True)
            if attempt < retries:
                time.sleep(min(60, 5 * attempt * attempt))
    return None, last_error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--symbols", nargs="+", help="Only these Nifty 500 symbols")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--quarters", type=int, default=8)
    parser.add_argument("--symbol-sleep", type=float, default=0.8)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--progress", type=Path, default=DEFAULT_PROGRESS)
    parser.add_argument("--force", action="store_true", help="Redo symbols marked done")
    parser.add_argument("--keep-pdfs", action="store_true", help="Do not delete PDFs")
    parser.add_argument("--build", dest="build", action="store_true", default=True,
                        help="Build the RAG index at the end (default)")
    parser.add_argument("--no-build", dest="build", action="store_false",
                        help="Skip RAG build at end")
    parser.add_argument("--build-force", action="store_true",
                        help="Re-embed chunks even if vectors exist")
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database), timeout=120)
    db.execute("PRAGMA busy_timeout=120000")
    ensure_parse_schema(db)

    targets = last_quarter_ends(args.quarters)
    symbols = _nifty500_symbols(db, args.symbols, args.offset, args.limit)
    if not symbols:
        print("No Nifty 500 symbols selected.", flush=True)
        return 1
    progress: dict[str, Any] = {
        "started_at": _now(),
        "updated_at": _now(),
        "target_quarters": [value.isoformat() for value in targets],
        "symbols": {},
    }
    if args.progress.exists() and not args.force:
        try:
            old = json.loads(args.progress.read_text())
            if isinstance(old.get("symbols"), dict):
                progress = old
                progress["updated_at"] = _now()
                progress["target_quarters"] = [value.isoformat() for value in targets]
        except (OSError, json.JSONDecodeError):
            pass

    print(
        f"Nifty 500 concalls: {len(symbols)} symbols, "
        f"quarters {targets[0].isoformat()} to {targets[-1].isoformat()}, "
        f"delete_pdfs={not args.keep_pdfs}",
        flush=True,
    )
    done_count = 0
    skipped = 0
    for index, symbol in enumerate(symbols, start=1):
        entry = progress["symbols"].get(symbol)
        if entry and entry.get("status") == "done" and not args.force:
            skipped += 1
            print(f"[{index}/{len(symbols)}] {symbol}: already done, skip", flush=True)
            continue
        started = time.time()
        print(f"[{index}/{len(symbols)}] {symbol}: fetching ...", flush=True)
        fetched, fetch_error = _fetch_with_retries(
            db, symbol, targets, max(1, args.retries)
        )
        cleanup = {"parsed": 0, "pdfs_deleted": 0, "errors": []}
        if fetched is not None:
            cleanup = _parse_and_cleanup(db, symbol, not args.keep_pdfs)
        errors = list(cleanup["errors"])
        if fetch_error:
            errors.insert(0, f"fetch: {fetch_error}")
        status = "error" if fetch_error else "done"
        entry = {
            "status": status,
            "candidates": (fetched or {}).get("candidates", 0),
            "transcripts_saved": (fetched or {}).get("saved", 0),
            "parsed": cleanup["parsed"],
            "pdfs_deleted": cleanup["pdfs_deleted"],
            "errors": errors,
            "seconds": round(time.time() - started, 1),
            "updated_at": _now(),
        }
        progress["symbols"][symbol] = entry
        progress["updated_at"] = _now()
        _write_progress(args.progress, progress)
        if status == "done":
            done_count += 1
        print(
            f"[{index}/{len(symbols)}] {symbol}: {status} "
            f"candidates={entry['candidates']} saved={entry['transcripts_saved']} "
            f"parsed={entry['parsed']} pdfs_deleted={entry['pdfs_deleted']} "
            f"errors={len(errors)} sec={entry['seconds']}",
            flush=True,
        )
        if errors:
            for message in errors[:3]:
                print(f"    {message}", flush=True)
        time.sleep(max(0.0, args.symbol_sleep))

    db.commit()
    counts = db.execute(
        "SELECT COUNT(*) FROM concall_transcripts WHERE fetch_status='ok'"
    ).fetchone()[0]
    chunks = db.execute("SELECT COUNT(*) FROM concall_chunks").fetchone()[0]
    print(
        f"Fetch/parse phase: done={done_count} skipped={skipped} "
        f"ok_transcripts={counts} chunks={chunks}",
        flush=True,
    )

    if args.build:
        print("Building RAG index for loaded transcripts ...", flush=True)
        result = build_index(
            database=args.database, apply=True, force=args.build_force
        )
        print("Build:", json.dumps(result, ensure_ascii=False), flush=True)
        progress["build"] = result
    progress["finished_at"] = _now()
    progress["updated_at"] = _now()
    _write_progress(args.progress, progress)
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
