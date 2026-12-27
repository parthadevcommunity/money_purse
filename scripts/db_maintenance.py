"""Storage maintenance for the local NSE database.

Three jobs, all safe to run while the app is closed:

    report     Show database size, the biggest tables and the row counts.
    compact    Write a defragmented copy with VACUUM INTO most recent
               file first, verify it, then show the size change.
    archive    Copy rows older than a cutoff date to a separate archive
               file. It only reports unless you add --apply.

Examples:
    python3 scripts/db_maintenance.py --report
    python3 scripts/db_maintenance.py --compact
    python3 scripts/db_maintenance.py --archive --before 2026-01-01 --apply
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "nse_stock_prices.sqlite3"
ARCHIVE = ROOT / "archive" / "nse_archive.sqlite3"

# table -> column that holds the row date
ARCHIVE_TABLES = {
    "momentum_rank_history": "snapshot_date",
    "rank_forward_outcomes": "snapshot_date",
    "daily_prices": "trade_date",
}


def _mb(size: int) -> str:
    return f"{size / 1048576:.1f} MB"


def _connect(path: Path = DATABASE) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=120)
    connection.row_factory = sqlite3.Row
    return connection


def report() -> None:
    if not DATABASE.exists():
        sys.exit(f"Missing database: {DATABASE}")
    size = DATABASE.stat().st_size
    wal = DATABASE.with_name(DATABASE.name + "-wal")
    print(f"Database: {DATABASE}  {_mb(size)}")
    if wal.exists():
        print(f"Write-ahead log: {_mb(wal.stat().st_size)}")
    db = _connect()
    try:
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        free = db.execute("PRAGMA freelist_count").fetchone()[0]
        print(f"Pages: {pages} x {page_size} bytes, free pages: {free}")
        print("\nBiggest tables (MB):")
        try:
            rows = db.execute(
                "SELECT name, SUM(pgsize)/1048576 AS mb FROM dbstat "
                "GROUP BY name ORDER BY mb DESC LIMIT 15"
            ).fetchall()
            for row in rows:
                print(f"  {row['name']:<45} {row['mb']:>7}")
        except sqlite3.OperationalError:
            print("  dbstat is not in this Python build; showing row counts instead")
            tables = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            counts = []
            for row in tables:
                count = db.execute(f'SELECT COUNT(*) FROM "{row["name"]}"').fetchone()[0]
                counts.append((count, row["name"]))
            for count, name in sorted(counts, reverse=True)[:15]:
                print(f"  {name:<45} {count:>9} rows")
        print("\nRow counts for archive candidates:")
        for table, column in ARCHIVE_TABLES.items():
            found = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not found:
                print(f"  {table:<28} missing")
                continue
            count, first, last = db.execute(
                f"SELECT COUNT(*), MIN({column}), MAX({column}) FROM {table}"
            ).fetchone()
            print(f"  {table:<28} {count:>9} rows  {first} .. {last}")
        empty = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        empty_tables = [
            row["name"] for row in empty if db.execute(f'SELECT 1 FROM "{row["name"]}" LIMIT 1').fetchone() is None
        ]
        print(f"\nEmpty tables ({len(empty_tables)}): {', '.join(empty_tables) or 'none'}")
    finally:
        db.close()


def compact() -> None:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = DATABASE.with_name(f"{DATABASE.stem}-compact-{stamp}.sqlite3")
    print(f"Writing {target.name} ...")
    db = _connect()
    try:
        db.execute("VACUUM INTO ?", (str(target),))
        source_tables = db.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
        ).fetchone()[0]
        source_rows = db.execute(
            "SELECT COUNT(*) FROM momentum_rank_history"
        ).fetchone()[0]
    finally:
        db.close()

    copy = sqlite3.connect(target)
    try:
        integrity = copy.execute("PRAGMA integrity_check").fetchone()[0]
        copy_tables = copy.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
        ).fetchone()[0]
        copy_rows = copy.execute("SELECT COUNT(*) FROM momentum_rank_history").fetchone()[0]
    finally:
        copy.close()

    before = DATABASE.stat().st_size
    after = target.stat().st_size
    saved = before - after
    print(f"Integrity: {integrity}")
    print(f"Tables: {source_tables} -> {copy_tables}")
    print(f"momentum_rank_history rows: {source_rows} -> {copy_rows}")
    print(f"Size: {_mb(before)} -> {_mb(after)} (saved {_mb(saved)})")
    if integrity != "ok" or copy_tables != source_tables or copy_rows != source_rows:
        print("Check failed. Keep the current database and delete the copy.")
        sys.exit(1)
    print(
        "Copy verified. To use it, stop the app, move the copy over "
        f"{DATABASE.name}, and delete the -wal and -shm files."
    )


def archive(before: str, apply: bool) -> None:
    db = _connect()
    try:
        print(f"Archive cutoff: rows with a date before {before}")
        planned = {}
        for table, column in ARCHIVE_TABLES.items():
            found = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not found:
                continue
            count = db.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {column} < ?", (before,)
            ).fetchone()[0]
            planned[table] = count
            print(f"  {table:<28} {count:>9} rows to move")
        total = sum(planned.values())
        if total == 0:
            print("Nothing to archive.")
            return
        if not apply:
            print(
                f"\nDry run only. {total} rows would move to {ARCHIVE}.\n"
                "Add --apply to copy and delete them."
            )
            return

        ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
        db.execute("ATTACH DATABASE ? AS arc", (str(ARCHIVE),))
        for table, column in ARCHIVE_TABLES.items():
            if not planned.get(table):
                continue
            schema = db.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()[0]
            db.execute(schema.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS arc.", 1))
            db.execute(
                f"INSERT OR REPLACE INTO arc.{table} SELECT * FROM {table} "
                f"WHERE {column} < ?",
                (before,),
            )
            copied = db.execute(f"SELECT COUNT(*) FROM arc.{table}").fetchone()[0]
            print(f"  {table:<28} archive now holds {copied} rows")
        db.commit()
        for table, column in ARCHIVE_TABLES.items():
            if not planned.get(table):
                continue
            db.execute(f"DELETE FROM {table} WHERE {column} < ?", (before,))
        db.commit()
        db.execute("DETACH DATABASE arc")
        db.execute("VACUUM")
        print(f"Done. Archive file: {ARCHIVE} ({_mb(ARCHIVE.stat().st_size)})")
        print(f"Database now {_mb(DATABASE.stat().st_size)}")
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="Show size and row counts")
    parser.add_argument("--compact", action="store_true", help="Write a VACUUM INTO copy")
    parser.add_argument("--archive", action="store_true", help="Move old rows out")
    parser.add_argument("--before", default="", help="Archive rows dated before this day")
    parser.add_argument("--apply", action="store_true", help="Really move rows")
    args = parser.parse_args()

    if args.report or not (args.compact or args.archive):
        report()
    if args.compact:
        compact()
    if args.archive:
        if not args.before:
            sys.exit("--archive needs --before YYYY-MM-DD")
        archive(args.before, args.apply)


if __name__ == "__main__":
    sys.exit(main())
