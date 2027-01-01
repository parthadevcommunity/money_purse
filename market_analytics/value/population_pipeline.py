"""Run repeatable Value data population, normalization, and preview ranking steps.

Each stage is idempotent and may be invoked alone. ``all`` runs them in order.
Collected filings stay in review staging; the ranking is a provisional preview
and never writes accepted financials or production Value/Momentum rank tables.
"""

from __future__ import annotations

import argparse
import json
import signal
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from market_analytics.value.input_inventory import DATABASE, rebuild_inventory
from market_analytics.value.provisional_ranking import build_preview
from market_analytics.value.rendered_filing_ingest import import_all, reparse_staged_candidates

from market_analytics.yahoo_fundamentals import (
    DEFAULT_DELAY_SECONDS as YAHOO_DEFAULT_DELAY_SECONDS,
    DEFAULT_TIME_BUDGET_SECONDS,
    DEFAULT_WORKERS,
    refresh_file as refresh_yahoo_fundamentals,
)


class _BseTimeout(Exception):
    """Raised when the BSE fallback exceeds its hard time limit."""


def _bse_timeout_handler(signum, frame):
    raise _BseTimeout("BSE fallback exceeded its hard time limit")


def _log(message: str) -> None:
    """Write timestamped progress directly to the terminal as work happens."""
    print(f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}",
          flush=True)


def run_pipeline(*, database: Path = DATABASE, step: str = "all",
                 limit: int | None = None, history_limit: int = 10_000,
                 delay: float = 0.5, progress_every: int = 25,
                 yahoo_delay_seconds: float = YAHOO_DEFAULT_DELAY_SECONDS,
                 yahoo_cache_days: int = 30,
                 yahoo_workers: int = DEFAULT_WORKERS,
                 yahoo_time_budget_seconds: float = DEFAULT_TIME_BUDGET_SECONDS,
                 as_of: str | None = None) -> dict[str, Any]:
    """Run one stage or the complete staged-input pipeline in dependency order."""
    result: dict[str, Any] = {"step": step, "database": str(database)}
    steps = ("reparse", "populate", "bse", "yahoo", "normalize", "rank") if step == "all" else (step,)
    _log(f"Pipeline started: step={step}, database={database}")
    if "reparse" in steps:
        _log("Stage 1/6: rebuilding candidate metrics from all staged NSE filing rows")
        result["reparse"] = {"filings": reparse_staged_candidates(database)}
        _log(f"NSE candidate reparse complete: {result['reparse']['filings']} filings")
    if "populate" in steps:
        _log("Stage 2/6: loading and parsing NSE filings")
        result["populate"] = import_all(
            database=database, limit=limit, delay=delay,
            progress_every=progress_every, history_limit=history_limit,
        )
        _log(f"Population complete: {json.dumps(result['populate'], sort_keys=True)}")
    if "bse" in steps:
        _log("Stage 3/6: discovering and parsing BSE filings where no NSE filing parsed")
        # BSE's API can accept a connection and never respond, which bypasses
        # the per-request read timeout. Enforce a hard wall-clock limit so the
        # scheduled refresh always moves on to the remaining stages.
        BSE_HARD_TIMEOUT_SECONDS = 300
        previous_handler = signal.getsignal(signal.SIGALRM)
        signal.signal(signal.SIGALRM, _bse_timeout_handler)
        signal.alarm(BSE_HARD_TIMEOUT_SECONDS)
        try:
            from market_analytics.value.bse_filings import run as run_bse_fallback
            result["bse"] = run_bse_fallback(
                database, years=1, limit=limit, delay=min(delay, 0.15),
            )
        except _BseTimeout as error:
            result["bse"] = {"status": "TIMEOUT", "error": str(error)}
        except Exception as error:
            # BSE is a fallback source. An outage must leave Upstox available
            # and must not prevent the scheduled Momentum/Value publication.
            result["bse"] = {"status": "UNAVAILABLE", "error": f"{type(error).__name__}: {error}"}
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous_handler)
        _log(f"BSE fallback complete: {json.dumps(result['bse'], sort_keys=True)}")
    if "yahoo" in steps:
        _log("Stage 4/6: refreshing the paced, cached Yahoo fundamentals")
        result["yahoo"] = refresh_yahoo_fundamentals(
            database,
            max_age_days=yahoo_cache_days,
            delay_seconds=yahoo_delay_seconds,
            limit=limit,
            progress_every=progress_every,
            max_workers=yahoo_workers,
            time_budget_seconds=yahoo_time_budget_seconds,
        )
        _log(f"Yahoo fundamentals refresh complete: {json.dumps(result['yahoo'], sort_keys=True)}")
    if "normalize" in steps:
        _log("Stage 5/6: rebuilding inventory with Yahoo → NSE → BSE → Upstox precedence")
        with sqlite3.connect(database, timeout=60) as db:
            result["normalize"] = {"symbols": rebuild_inventory(db)}
        _log(f"Normalization complete: {result['normalize']['symbols']} symbols")
    if "rank" in steps:
        _log("Stage 6/6: building provisional ranking preview")
        with sqlite3.connect(database, timeout=60) as db:
            result["rank"] = build_preview(db, as_of)
        _log(f"Ranking preview complete: {json.dumps(result['rank'], sort_keys=True)}")
    if "validate" in steps:
        _log("Stage 7/7: validating Nifty 500 coverage")
        result["validate"] = validate_nifty500(database)
        _log(f"Validation complete: {json.dumps(result['validate'], sort_keys=True)}")
    _log("Pipeline finished")
    return result


def validate_nifty500(database: Path) -> dict[str, Any]:
    """Check that all Nifty 500 symbols have value_financials data."""
    with sqlite3.connect(database, timeout=60) as db:
        nifty_syms = [r[0] for r in db.execute(
            "SELECT DISTINCT symbol FROM index_constituents WHERE index_name='NIFTY 500'").fetchall()]
        in_vf = set(r[0] for r in db.execute(
            "SELECT DISTINCT symbol FROM value_financials").fetchall())
        missing = [s for s in nifty_syms if s not in in_vf]
        no_income = db.execute(
            "SELECT COUNT(*) FROM value_financials WHERE ttm_net_income IS NULL").fetchone()[0]
        no_prev = db.execute(
            "SELECT COUNT(*) FROM value_financials WHERE previous_ttm_net_income IS NULL").fetchone()[0]
        total = db.execute("SELECT COUNT(*) FROM value_financials").fetchone()[0]
        result = {
            "nifty500_symbols": len(nifty_syms),
            "in_value_financials": len(nifty_syms) - len(missing),
            "missing_symbols": missing,
            "total_value_financials_rows": total,
            "rows_without_ttm_net_income": no_income,
            "rows_without_previous_ttm_net_income": no_prev,
        }
        _log(f"Validation: {len(nifty_syms)-len(missing)}/{len(nifty_syms)} Nifty 500 symbols in value_financials")
        if missing:
            _log(f"Missing symbols: {missing}")
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--step", choices=("populate", "reparse", "bse", "yahoo", "normalize", "rank", "validate", "all"),
                        default="all", help="Run one resumable step or the full pipeline")
    parser.add_argument("--limit", type=int,
                        help="Limit population to the first N official NSE symbols")
    parser.add_argument("--history-limit", type=int, default=10_000,
                        help="Maximum missing FY/prior-YTD filings staged per population run")
    parser.add_argument("--delay", type=float, default=0.5,
                        help="Pause between NSE filing downloads")
    parser.add_argument("--yahoo-delay-seconds", type=float,
                        default=YAHOO_DEFAULT_DELAY_SECONDS,
                        help="Shared minimum gap between Yahoo requests across workers")
    parser.add_argument("--yahoo-cache-days", type=int, default=30,
                        help="Reuse successful Yahoo fundamentals snapshots younger than this")
    parser.add_argument("--yahoo-workers", type=int, default=DEFAULT_WORKERS,
                        help="Fetch this many Yahoo symbols concurrently")
    parser.add_argument("--yahoo-time-budget-seconds", type=float,
                        default=DEFAULT_TIME_BUDGET_SECONDS,
                        help="Stop starting Yahoo fetches after this many seconds; the next run resumes")
    parser.add_argument("--progress-every", type=int, default=25)
    parser.add_argument("--as-of", help="Preview date; defaults to latest Momentum price date")
    args = parser.parse_args()
    result = run_pipeline(database=args.database, step=args.step, limit=args.limit,
                          history_limit=args.history_limit, delay=args.delay,
                          progress_every=args.progress_every,
                          yahoo_delay_seconds=args.yahoo_delay_seconds,
                          yahoo_cache_days=args.yahoo_cache_days,
                          yahoo_workers=args.yahoo_workers,
                          yahoo_time_budget_seconds=args.yahoo_time_budget_seconds,
                          as_of=args.as_of)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
