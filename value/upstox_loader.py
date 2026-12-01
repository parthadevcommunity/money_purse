#!/usr/bin/env python3
"""Refresh Upstox fundamentals into dated, change-only SQLite history.

Each refresh fetches current Upstox fundamentals, compares a canonical hash to
the latest stored version, and inserts a dated version only when the response
has changed. It does not alter NSE filing data or Momentum tables.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sqlite3
import threading
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "nse_stock_prices.sqlite3"
UPSTOX_BASE = "https://api.upstox.com/v2/fundamentals"
NSE_EQUITY_MASTER = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
INDIA_TZ = ZoneInfo("Asia/Kolkata")
HEADERS = {"User-Agent": "MoneyPurseValueLoader/1.0", "Accept": "application/json"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS upstox_fundamentals_history (
    snapshot_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    isin TEXT NOT NULL,
    company TEXT,
    sector TEXT,
    changed_at TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    pe REAL, pb REAL, ev_ebitda REAL, roe REAL, roce REAL,
    earnings_growth REAL,
    fcf_yield REAL, ocf_ev_yield REAL, debt_equity REAL,
    latest_net_income REAL, previous_net_income REAL,
    latest_operating_cash_flow REAL,
    latest_capex REAL,
    market_price REAL,
    market_price_timestamp TEXT,
    market_price_source TEXT,
    quote_raw_json TEXT,
    instrument_key TEXT,
    shares_outstanding REAL,
    shares_source TEXT,
    shares_as_of_date TEXT,
    market_cap REAL,
    total_debt REAL,
    total_equity REAL,
    cash_and_equivalents REAL,
    fcf_yield_reason TEXT,
    ocf_ev_yield_reason TEXT,
    debt_equity_reason TEXT,
    period_end TEXT,
    raw_payload_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_date, symbol)
);
CREATE INDEX IF NOT EXISTS idx_upstox_history_symbol_date
    ON upstox_fundamentals_history(symbol, snapshot_date DESC);
CREATE TABLE IF NOT EXISTS upstox_refresh_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    symbols_seen INTEGER NOT NULL,
    inserted_versions INTEGER NOT NULL,
    unchanged_symbols INTEGER NOT NULL,
    failed_symbols INTEGER NOT NULL,
    updated_rows INTEGER NOT NULL DEFAULT 0,
    errors_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS upstox_symbol_refresh_status (
    snapshot_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    status TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    error_message TEXT,
    PRIMARY KEY(snapshot_date,symbol)
);
"""


def load_local_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and not os.environ.get(key, "").strip():
            os.environ[key] = value.strip().strip("\"'")


def _clean_header(value: str) -> str:
    return "".join(char for char in value.strip().lower() if char.isalnum())


def get_nse_universe(db: sqlite3.Connection, session: requests.Session) -> list[dict[str, str]]:
    """Read NSE's official listing/ISIN directory in memory; persist no CSV."""
    response = session.get(NSE_EQUITY_MASTER, timeout=30)
    response.raise_for_status()
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
    known = {row[0] for row in db.execute("SELECT DISTINCT symbol FROM daily_prices")}
    sectors = {row[0]: row[1] for row in db.execute(
        "SELECT symbol,sector FROM stock_classifications WHERE sector IS NOT NULL"
    )}
    result = []
    for raw in reader:
        row = {_clean_header(key): (value or "").strip() for key, value in raw.items() if key}
        symbol = row.get("symbol", "").upper()
        isin = row.get("isinnumber", "").upper()
        if symbol and isin and (not known or symbol in known):
            result.append({
                "symbol": symbol,
                "isin": isin,
                "company": row.get("nameofcompany", ""),
                "sector": sectors.get(symbol, ""),
            })
    if not result:
        raise RuntimeError("NSE equity directory returned no symbols matching the local database")
    return result


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(str(value).replace(",", "").replace("%", "").strip())
        return number if number == number and abs(number) != float("inf") else None
    except (ValueError, TypeError):
        return None


def _canonicalize(value: Any) -> Any:
    """Make response hashes insensitive to list ordering in API payloads."""
    if isinstance(value, dict):
        return {key: _canonicalize(item) for key, item in value.items()}
    if isinstance(value, list):
        normalized = [_canonicalize(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(
            item, sort_keys=True, separators=(",", ":"), allow_nan=False
        ))
    return value


def ensure_history_schema(db: sqlite3.Connection) -> None:
    """Migrate early multi-version history to one row per stock and date."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(upstox_fundamentals_history)")}
    if "version" in columns:
        db.execute("DROP INDEX IF EXISTS idx_upstox_history_symbol_date")
        db.execute("ALTER TABLE upstox_fundamentals_history RENAME TO upstox_fundamentals_history_legacy")
        db.execute("""
            CREATE TABLE upstox_fundamentals_history (
                snapshot_date TEXT NOT NULL,symbol TEXT NOT NULL,isin TEXT NOT NULL,
                company TEXT,sector TEXT,changed_at TEXT NOT NULL,payload_hash TEXT NOT NULL,
                pe REAL,pb REAL,ev_ebitda REAL,roe REAL,roce REAL,earnings_growth REAL,
                fcf_yield REAL,ocf_ev_yield REAL,debt_equity REAL,
                latest_net_income REAL,previous_net_income REAL,latest_operating_cash_flow REAL,
                period_end TEXT,raw_payload_json TEXT NOT NULL,
                PRIMARY KEY(snapshot_date,symbol)
            )
        """)
        columns_sql = (
            "snapshot_date,symbol,isin,company,sector,changed_at,payload_hash,pe,pb,ev_ebitda,"
            "roe,roce,earnings_growth,fcf_yield,ocf_ev_yield,debt_equity,latest_net_income,"
            "previous_net_income,latest_operating_cash_flow,period_end,raw_payload_json"
        )
        db.execute(f"""
            INSERT INTO upstox_fundamentals_history({columns_sql})
            SELECT {columns_sql} FROM upstox_fundamentals_history_legacy h
            WHERE h.version=(SELECT MAX(x.version) FROM upstox_fundamentals_history_legacy x
                             WHERE x.snapshot_date=h.snapshot_date AND x.symbol=h.symbol)
        """)
        db.execute("DROP TABLE upstox_fundamentals_history_legacy")
    db.execute("DROP INDEX IF EXISTS idx_upstox_history_symbol_date")
    db.execute("CREATE INDEX idx_upstox_history_symbol_date "
               "ON upstox_fundamentals_history(symbol,snapshot_date DESC)")
    # Additive migration: retain all existing raw payloads and history rows.
    additions = {
        "latest_capex": "REAL", "market_price": "REAL",
        "market_price_timestamp": "TEXT", "market_price_source": "TEXT",
        "quote_raw_json": "TEXT", "instrument_key": "TEXT",
        "shares_outstanding": "REAL", "shares_source": "TEXT",
        "shares_as_of_date": "TEXT", "market_cap": "REAL",
        "total_debt": "REAL", "total_equity": "REAL",
        "cash_and_equivalents": "REAL", "fcf_yield_reason": "TEXT",
        "ocf_ev_yield_reason": "TEXT", "debt_equity_reason": "TEXT",
    }
    history_columns = {row[1] for row in db.execute("PRAGMA table_info(upstox_fundamentals_history)")}
    for name, sql_type in additions.items():
        if name not in history_columns:
            db.execute(f"ALTER TABLE upstox_fundamentals_history ADD COLUMN {name} {sql_type}")
    run_columns = {row[1] for row in db.execute("PRAGMA table_info(upstox_refresh_runs)")}
    if "updated_rows" not in run_columns:
        db.execute("ALTER TABLE upstox_refresh_runs ADD COLUMN updated_rows INTEGER NOT NULL DEFAULT 0")
    previous_hash: dict[str, str] = {}
    history = db.execute(
        "SELECT snapshot_date,symbol,raw_payload_json FROM upstox_fundamentals_history "
        "ORDER BY symbol,snapshot_date"
    ).fetchall()
    for snapshot_date, symbol, raw_json in history:
        canonical = json.dumps(_canonicalize(json.loads(raw_json)), sort_keys=True,
                               separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if previous_hash.get(symbol) == digest:
            db.execute("DELETE FROM upstox_fundamentals_history WHERE snapshot_date=? AND symbol=?",
                       (snapshot_date, symbol))
            continue
        db.execute("UPDATE upstox_fundamentals_history SET payload_hash=? WHERE snapshot_date=? AND symbol=?",
                   (digest, snapshot_date, symbol))
        previous_hash[symbol] = digest
    align_history_to_trading_dates(db)
    db.commit()


def align_history_to_trading_dates(db: sqlite3.Connection) -> None:
    """Map non-trading calendar dates to the latest preceding price date."""
    trading_dates = [row[0] for row in db.execute(
        "SELECT DISTINCT trade_date FROM daily_prices ORDER BY trade_date"
    )]
    if not trading_dates:
        return
    columns = [row[1] for row in db.execute("PRAGMA table_info(upstox_fundamentals_history)")]
    date_index = columns.index("snapshot_date")
    symbol_index = columns.index("symbol")
    changed_index = columns.index("changed_at")
    source_rows = db.execute(
        f"SELECT {','.join(columns)} FROM upstox_fundamentals_history "
        "ORDER BY snapshot_date,changed_at"
    ).fetchall()
    latest_by_key: dict[tuple[str, str], tuple[str, tuple[Any, ...]]] = {}
    needs_rewrite = False
    for row in source_rows:
        source_date = row[date_index]
        position = bisect_right(trading_dates, source_date) - 1
        target_date = trading_dates[position] if position >= 0 else source_date
        needs_rewrite = needs_rewrite or target_date != source_date
        key = (target_date, row[symbol_index])
        old = latest_by_key.get(key)
        if old is None or (source_date, row[changed_index]) > old[0]:
            normalized = list(row)
            normalized[date_index] = target_date
            latest_by_key[key] = ((source_date, row[changed_index]), tuple(normalized))
    normalized_rows = [value[1] for value in latest_by_key.values()]
    if len(normalized_rows) != len(source_rows) or needs_rewrite:
        db.execute("DELETE FROM upstox_fundamentals_history")
        placeholders = ",".join("?" for _ in columns)
        db.executemany(
            f"INSERT INTO upstox_fundamentals_history({','.join(columns)}) VALUES({placeholders})",
            normalized_rows,
        )


def _get_json(session: requests.Session, url: str, params: dict[str, str] | None = None) -> Any:
    response = session.get(url, params=params, timeout=30)
    if response.status_code == 429:
        raise UpstoxRateLimitError("Upstox returned HTTP 429; batch stopped")
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") not in (None, "success"):
        raise RuntimeError(f"Upstox returned status {payload.get('status')}")
    return payload.get("data")


def _optional_json(session: requests.Session, url: str,
                   params: dict[str, str] | None = None) -> Any:
    try:
        return _get_json(session, url, params)
    except requests.HTTPError as error:
        if error.response is not None and error.response.status_code == 404:
            return None
        raise


def _ratio_map(data: Any) -> dict[str, float | None]:
    mapping = {"P/E": "pe", "P/B": "pb", "EV/EBITDA": "ev_ebitda", "ROE": "roe", "ROCE": "roce"}
    result: dict[str, float | None] = {}
    if isinstance(data, list):
        for item in data:
            key = mapping.get(str(item.get("name", "")).strip().upper())
            value = _number(item.get("company_value"))
            if key and value is not None:
                result[key] = value
    return result


def _history_values(statement: Any, label: str) -> list[tuple[str, float]]:
    if not isinstance(statement, list):
        return []
    for item in statement:
        if str(item.get("particular", "")).strip().casefold() == label.casefold():
            return [
                (str(point.get("period", "")), value)
                for point in item.get("history", [])
                if (value := _number(point.get("value"))) is not None
            ]
    return []


class UpstoxRateLimitError(RuntimeError):
    """Upstox returned HTTP 429; the current batch must stop."""


class RequestPacer:
    """Apply a shared minimum gap across all workers and endpoints."""

    def __init__(self, minimum_gap: float):
        self.minimum_gap = minimum_gap
        self.lock = threading.Lock()
        self.last_started = 0.0
        self.halted = threading.Event()

    def stop(self) -> bool:
        """Halt new requests and return True only for the first stop signal."""
        with self.lock:
            first_stop = not self.halted.is_set()
            self.halted.set()
            return first_stop

    def wait(self) -> None:
        with self.lock:
            if self.halted.is_set():
                raise UpstoxRateLimitError("Batch paused after an Upstox rate limit response")
            now = time.monotonic()
            remaining = self.minimum_gap - (now - self.last_started)
            if remaining > 0:
                time.sleep(remaining)
            self.last_started = time.monotonic()


def fetch_company(client: requests.Session, item: dict[str, str],
                  request_pacer: RequestPacer) -> dict[str, Any]:
    isin = item["isin"]
    base = f"{UPSTOX_BASE}/{isin}"

    def fetch(path: str, params: dict[str, str] | None = None, optional: bool = False) -> Any:
        request_pacer.wait()
        getter = _optional_json if optional else _get_json
        try:
            return getter(client, f"{base}/{path}", params)
        except UpstoxRateLimitError:
            request_pacer.stop()
            raise
    ratios = fetch("key-ratios")
    income = fetch("income-statement", {"type": "consolidated", "time_period": "yearly", "fs": "true"})
    balance = fetch("balance-sheet", {"type": "consolidated", "fs": "true"}, optional=True)
    cashflow = fetch("cash-flow", {"type": "consolidated", "fs": "true"}, optional=True)

    # Upstox returns annual histories newest first. We derive net income growth
    # only when both years are present and the prior value is non-zero.
    income_lines = income.get("full_statement", []) if isinstance(income, dict) else []
    cf_lines = cashflow.get("full_statement", []) if isinstance(cashflow, dict) else []
    net_income = _history_values(income_lines, "Profit After Tax")
    op_cash = _history_values(cf_lines, "Cash flow from Operations")
    growth = None
    if len(net_income) >= 2 and net_income[1][1] != 0:
        growth = (net_income[0][1] - net_income[1][1]) / abs(net_income[1][1]) * 100

    raw = {
        "key_ratios": ratios,
        "income_statement": income,
        "balance_sheet": balance,
        "cash_flow": cashflow,
    }
    canonical = json.dumps(_canonicalize(raw), sort_keys=True,
                           separators=(",", ":"), allow_nan=False)
    return {
        **item,
        **_ratio_map(ratios),
        "earnings_growth": growth,
        "latest_net_income": net_income[0][1] if net_income else None,
        "previous_net_income": net_income[1][1] if len(net_income) > 1 else None,
        "latest_operating_cash_flow": op_cash[0][1] if op_cash else None,
        "period_end": net_income[0][0] if net_income else None,
        "raw_payload_json": canonical,
        "payload_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def persist_if_changed(db: sqlite3.Connection, record: dict[str, Any], snapshot_date: str) -> str:
    previous = db.execute(
        "SELECT payload_hash FROM upstox_fundamentals_history "
        "WHERE symbol=? ORDER BY snapshot_date DESC LIMIT 1",
        (record["symbol"],),
    ).fetchone()
    if previous and previous[0] == record["payload_hash"]:
        return "unchanged"
    existing_today = db.execute(
        "SELECT 1 FROM upstox_fundamentals_history WHERE symbol=? AND snapshot_date=?",
        (record["symbol"], snapshot_date),
    ).fetchone()
    values = (
        record["isin"], record.get("company"), record.get("sector"),
        datetime.now(INDIA_TZ).isoformat(timespec="seconds"), record["payload_hash"],
        record.get("pe"), record.get("pb"), record.get("ev_ebitda"), record.get("roe"),
        record.get("roce"), record.get("earnings_growth"), record.get("latest_net_income"),
        record.get("previous_net_income"), record.get("latest_operating_cash_flow"),
        record.get("period_end"), record["raw_payload_json"],
    )
    if existing_today:
        db.execute("""
            UPDATE upstox_fundamentals_history SET
                isin=?,company=?,sector=?,changed_at=?,payload_hash=?,pe=?,pb=?,ev_ebitda=?,
                roe=?,roce=?,earnings_growth=?,latest_net_income=?,previous_net_income=?,
                latest_operating_cash_flow=?,period_end=?,raw_payload_json=?
            WHERE snapshot_date=? AND symbol=?
        """, (*values, snapshot_date, record["symbol"]))
        return "updated"
    db.execute("""
        INSERT INTO upstox_fundamentals_history(
            snapshot_date,symbol,isin,company,sector,changed_at,payload_hash,
            pe,pb,ev_ebitda,roe,roce,earnings_growth,fcf_yield,ocf_ev_yield,debt_equity,
            latest_net_income,previous_net_income,latest_operating_cash_flow,period_end,raw_payload_json
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        snapshot_date, record["symbol"], *values[:10], values[10], None, None, None, *values[11:],
    ))
    return "inserted"


def refresh(database: Path = DATABASE, *, limit: int | None = None,
            minimum_gap: float = 0.23, workers: int = 4,
            resume: bool = False,
            only_symbols: set[str] | None = None,
            missing_only: bool = False) -> dict[str, int]:
    load_local_env()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("UPSTOX_ACCESS_TOKEN is missing from the environment or local .env")
    started = datetime.now(INDIA_TZ)
    with sqlite3.connect(database, timeout=60) as db:
        db.executescript(SCHEMA)
        ensure_history_schema(db)
        snapshot_date = db.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()[0]
        snapshot_date = snapshot_date or started.date().isoformat()
        listing_client = requests.Session()
        listing_client.headers.update({**HEADERS, "User-Agent": "Mozilla/5.0 MoneyPurse Value/1.0"})
        universe = get_nse_universe(db, listing_client)
        if missing_only:
            has_history = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                     "AND name='upstox_fundamentals_history'").fetchone()
            loaded_symbols = ({row[0] for row in db.execute(
                "SELECT DISTINCT symbol FROM upstox_fundamentals_history")} if has_history else set())
            universe = [item for item in universe if item["symbol"] not in loaded_symbols]
        if only_symbols is not None:
            universe = [item for item in universe if item["symbol"] in only_symbols]
        if resume:
            already_loaded = {row[0] for row in db.execute(
                "SELECT DISTINCT symbol FROM upstox_fundamentals_history WHERE snapshot_date=?",
                (snapshot_date,),
            )}
            universe = [item for item in universe if item["symbol"] not in already_loaded]
        if limit:
            universe = universe[:limit]
        print(f"Upstox refresh: {len(universe)} symbols queued; "
              f"missing_only={missing_only}, workers={max(1, workers)}, "
              f"minimum request gap={minimum_gap:.2f}s.", flush=True)

        request_pacer = RequestPacer(minimum_gap)
        def worker(item: dict[str, str]) -> tuple[dict[str, Any] | None, str | None, str | None]:
            client = requests.Session()
            client.headers.update({**HEADERS, "Authorization": f"Bearer {token}"})
            try:
                return fetch_company(client, item, request_pacer), None, None
            except UpstoxRateLimitError as error:
                first_limit = request_pacer.stop()
                if first_limit and "HTTP 429" in str(error):
                    print(f"Upstox rate limit detected for {item['symbol']} (HTTP 429). "
                          "Pausing new API requests; in-flight results will be saved and "
                          "the run summary will report the affected symbols.", flush=True)
                status = "rate_limited" if "HTTP 429" in str(error) else "paused"
                return None, f"{item['symbol']}: {error}", status
            except (requests.RequestException, ValueError, RuntimeError, KeyError, TypeError) as error:
                return None, f"{item['symbol']}: {type(error).__name__}: {error}", "failed"
            finally:
                client.close()

        inserted = updated = unchanged = paused = 0
        errors: list[str] = []
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = [pool.submit(worker, item) for item in universe]
            for completed, future in enumerate(as_completed(futures), 1):
                record, error, error_status = future.result()
                if record:
                    result = persist_if_changed(db, record, snapshot_date)
                    inserted += result == "inserted"
                    updated += result == "updated"
                    unchanged += result == "unchanged"
                    db.execute("""
                        INSERT INTO upstox_symbol_refresh_status(snapshot_date,symbol,status,attempted_at,error_message)
                        VALUES(?,?,?,?,NULL) ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
                            status=excluded.status,attempted_at=excluded.attempted_at,error_message=NULL
                    """, (snapshot_date, record["symbol"], result,
                          datetime.now(INDIA_TZ).isoformat(timespec="seconds")))
                    # Make each stock durable immediately. A later request
                    # failure or process interruption must not discard prior
                    # successful responses.
                    db.commit()
                if error:
                    if error_status == "paused":
                        paused += 1
                    else:
                        errors.append(error)
                    symbol = error.split(":", 1)[0]
                    db.execute("""
                        INSERT INTO upstox_symbol_refresh_status(snapshot_date,symbol,status,attempted_at,error_message)
                        VALUES(?,?,?,?,?) ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
                            status=excluded.status,attempted_at=excluded.attempted_at,error_message=excluded.error_message
                    """, (snapshot_date, symbol, error_status or "failed",
                          datetime.now(INDIA_TZ).isoformat(timespec="seconds"), error))
                    db.commit()
                if completed % 10 == 0:
                    print(f"Upstox refresh progress: {completed}/{len(universe)} symbols; "
                          f"{inserted} new date rows, {updated} same-day updates, "
                          f"{unchanged} unchanged, {len(errors)} failed, {paused} paused.", flush=True)
        finished = datetime.now(INDIA_TZ)
        db.execute("""
            INSERT INTO upstox_refresh_runs(
                started_at,finished_at,snapshot_date,symbols_seen,inserted_versions,
                unchanged_symbols,failed_symbols,updated_rows,errors_json
            ) VALUES(?,?,?,?,?,?,?,?,?)
        """, (started.isoformat(timespec="seconds"), finished.isoformat(timespec="seconds"),
              snapshot_date, len(universe), inserted, unchanged, len(errors) + paused, updated,
              json.dumps(errors, allow_nan=False)))
        db.commit()
        return {"symbols_seen": len(universe), "new_date_rows": inserted,
                "same_day_updates": updated, "unchanged_symbols": unchanged,
                "failed_symbols": len(errors), "paused_symbols": paused}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--limit", type=int, help="Refresh only the first N symbols; useful for a pilot")
    parser.add_argument("--resume", action="store_true",
                        help="Skip symbols already stored today; use to continue an interrupted full refresh")
    parser.add_argument("--symbol", action="append", default=[],
                        help="Refresh only this symbol; may be repeated")
    parser.add_argument("--missing-only", action="store_true",
                        help="Refresh only NSE symbols with no Upstox fundamentals history")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--request-gap", type=float, default=0.23,
                        help="Minimum gap between API request starts; default respects a conservative rate")
    args = parser.parse_args()
    result = refresh(args.db, limit=args.limit, minimum_gap=args.request_gap,
                     workers=args.workers, resume=args.resume,
                     only_symbols=set(args.symbol) or None,
                     missing_only=args.missing_only)
    print("Upstox SQLite refresh complete:")
    for key, value in result.items():
        print(f"  {key}: {value}")
    print("Unchanged responses were skipped; history keeps one row per stock and date.")


if __name__ == "__main__":
    main()
