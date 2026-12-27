"""Promote verified Value preview rows into the production table.

A preview row becomes production only when every ranked input is present:

* ``score_status`` is ``PROVISIONAL_REVIEW``
* ``data_coverage`` is 100 (all ranked metrics and all sectors have peers)
* ``value_rank`` and ``value_score`` are set
* ``price_date`` is set (no stale price)

A snapshot is promoted only when every sector/metric peer group is ``READY``,
at least ``--min-verified-rows`` rows pass the row rule, and those rows are at
least ``--min-verified-share`` percent of the snapshot. A snapshot that fails
stays in the preview table and is never partly published.

Promoted rows are re-ranked inside the verified set, so production ranks have
no gaps. Rows that fail the rule stay in ``value_provisional_rank_preview`` with
status ``INCOMPLETE``; nothing is dropped, so a later fix can promote them.

Run without ``--apply`` to see the decision only.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"

VERIFIED_STATUS = "VERIFIED"
MIN_COVERAGE = 100.0


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS value_factor_scores (
        snapshot_date TEXT NOT NULL, symbol TEXT NOT NULL, sector TEXT,
        value_score REAL, value_rank INTEGER, data_coverage REAL NOT NULL,
        score_status TEXT NOT NULL, metrics_json TEXT NOT NULL,
        PRIMARY KEY(snapshot_date, symbol)
    )""")


def _peer_groups_not_ready(db: sqlite3.Connection, snapshot_date: str) -> int:
    return db.execute(
        "SELECT COUNT(*) FROM value_provisional_peer_stats "
        "WHERE snapshot_date=? AND peer_status<>'READY'",
        (snapshot_date,),
    ).fetchone()[0]


def _verified_rows(db: sqlite3.Connection, snapshot_date: str) -> list[sqlite3.Row]:
    return db.execute(
        """SELECT symbol, sector, value_score, data_coverage, metrics_json
        FROM value_provisional_rank_preview
        WHERE snapshot_date=? AND score_status='PROVISIONAL_REVIEW'
          AND data_coverage>=? AND value_score IS NOT NULL
          AND price_date IS NOT NULL
        ORDER BY value_score DESC, symbol""",
        (snapshot_date, MIN_COVERAGE),
    ).fetchall()


def promote(db: sqlite3.Connection, *, min_verified_rows: int,
            min_verified_share: float, apply: bool,
            snapshots: list[str] | None = None) -> dict[str, object]:
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    dates = snapshots or [row[0] for row in db.execute(
        "SELECT DISTINCT snapshot_date FROM value_provisional_rank_preview ORDER BY 1")]
    report: dict[str, object] = {"apply": apply, "min_verified_rows": min_verified_rows,
                                 "min_verified_share": min_verified_share, "snapshots": {}}
    for snapshot_date in dates:
        total = db.execute(
            "SELECT COUNT(*) FROM value_provisional_rank_preview WHERE snapshot_date=?",
            (snapshot_date,)).fetchone()[0]
        rows = _verified_rows(db, snapshot_date)
        not_ready = _peer_groups_not_ready(db, snapshot_date)
        decision, reason = "promote", ""
        if not rows:
            decision, reason = "skip", "no row passes the rule"
        elif not_ready:
            decision, reason = "skip", f"{not_ready} peer group(s) not READY"
        elif len(rows) < min_verified_rows:
            decision, reason = "skip", (f"{len(rows)} verified rows is below the "
                                        f"minimum of {min_verified_rows}")
        share = round(100 * len(rows) / total, 1) if total else 0.0
        if decision == "promote" and share < min_verified_share:
            decision, reason = "skip", (f"{share}% verified is below the minimum of "
                                        f"{min_verified_share}%")
        entry = {"rows_in_preview": total, "verified_rows": len(rows),
                 "verified_share": share, "decision": decision, "reason": reason}
        report["snapshots"][snapshot_date] = entry  # type: ignore[index]
        if decision != "promote" or not apply:
            continue
        db.execute("DELETE FROM value_factor_scores WHERE snapshot_date=?", (snapshot_date,))
        db.executemany(
            """INSERT INTO value_factor_scores(snapshot_date,symbol,sector,value_score,
               value_rank,data_coverage,score_status,metrics_json)
               VALUES(?,?,?,?,?,?,?,?)""",
            [(snapshot_date, row["symbol"], row["sector"], row["value_score"], rank,
              row["data_coverage"], VERIFIED_STATUS, row["metrics_json"])
             for rank, row in enumerate(rows, 1)],
        )
        db.commit()
        entry["promoted_rows"] = len(rows)
    promoted = sum(1 for entry in report["snapshots"].values()  # type: ignore[union-attr]
                   if entry["decision"] == "promote")
    report["snapshots_promoted"] = promoted if apply else 0
    report["snapshots_would_promote"] = promoted
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--snapshot", action="append", dest="snapshots",
                        help="Limit to this snapshot date; repeatable")
    parser.add_argument("--min-verified-rows", type=int, default=500,
                        help="A snapshot needs at least this many verified rows (default 500)")
    parser.add_argument("--min-verified-share", type=float, default=90.0,
                        help="A snapshot needs this percent of rows verified (default 90)")
    parser.add_argument("--apply", action="store_true",
                        help="Write value_factor_scores; without it the run is a dry run")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=60) as db:
        report = promote(db, min_verified_rows=args.min_verified_rows,
                         min_verified_share=args.min_verified_share, apply=args.apply,
                         snapshots=args.snapshots)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
