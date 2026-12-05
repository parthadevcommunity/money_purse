"""V3 quote enrichment and conservative Upstox metric extraction.

Only explicitly observed Upstox line items are used. The current Upstox
fundamentals payload does not expose CapEx, debt, or shares outstanding, so
the affected yield/debt ratios remain NULL with specific diagnostics.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import random
import socket
import sqlite3
import time
import hashlib
import argparse
import logging
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from market_analytics.value.upstox_loader import HEADERS, INDIA_TZ, load_local_env

INSTRUMENT_MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
V3_QUOTES_URL = "https://api.upstox.com/v3/market-quote/quotes"
QUOTE_SOURCE = "Upstox Full Market Quotes V3"
QUOTE_BUCKET = {"per_second": 45, "per_minute": 450, "per_30_minutes": 1800}
QUOTE_ENDPOINT = "upstox_v3_market_quotes"
MASTER_TTL_SECONDS = 7 * 24 * 3600
MAX_RETRIES = 5

SNAPSHOT_DDL = """
CREATE TABLE IF NOT EXISTS fundamentals_snapshot (
 symbol TEXT NOT NULL, sector TEXT NOT NULL DEFAULT '', report_period TEXT NOT NULL DEFAULT '',
 as_of_date TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'Upstox',
 pe REAL, pb REAL, ev_ebitda REAL, fcf_yield REAL, ocf_ev_yield REAL,
 roe REAL, roce REAL, debt_equity REAL, earnings_growth REAL,
 latest_operating_cash_flow REAL, latest_capex REAL, market_price REAL,
 market_price_timestamp TEXT, market_price_source TEXT, instrument_key TEXT,
 shares_outstanding REAL, shares_source TEXT, shares_as_of_date TEXT, market_cap REAL,
 total_debt REAL, total_equity REAL, cash_and_equivalents REAL,
 statement_basis TEXT, currency TEXT, units TEXT,
 fcf_yield_reason TEXT, ocf_ev_yield_reason TEXT, debt_equity_reason TEXT,
 quote_raw_json TEXT, fundamentals_raw_json TEXT,
 PRIMARY KEY(symbol, as_of_date)
)
"""

SNAPSHOT_COLUMNS = {
    "latest_operating_cash_flow": "REAL", "latest_capex": "REAL",
    "market_price": "REAL", "market_price_timestamp": "TEXT",
    "market_price_source": "TEXT", "instrument_key": "TEXT",
    "shares_outstanding": "REAL", "shares_source": "TEXT",
    "shares_as_of_date": "TEXT", "market_cap": "REAL", "total_debt": "REAL",
    "total_equity": "REAL", "cash_and_equivalents": "REAL",
    "statement_basis": "TEXT", "currency": "TEXT", "units": "TEXT",
    "fcf_yield_reason": "TEXT", "ocf_ev_yield_reason": "TEXT",
    "debt_equity_reason": "TEXT", "quote_raw_json": "TEXT",
    "fundamentals_raw_json": "TEXT",
}

HISTORY_COLUMNS = {
    "latest_capex": "REAL", "market_price": "REAL",
    "market_price_timestamp": "TEXT", "market_price_source": "TEXT",
    "quote_raw_json": "TEXT", "instrument_key": "TEXT",
    "shares_outstanding": "REAL", "shares_source": "TEXT",
    "shares_as_of_date": "TEXT", "market_cap": "REAL",
    "total_debt": "REAL", "total_equity": "REAL",
    "cash_and_equivalents": "REAL", "fcf_yield_reason": "TEXT",
    "ocf_ev_yield_reason": "TEXT", "debt_equity_reason": "TEXT",
}


def _number(value: Any) -> float | None:
    try:
        result = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _line_values(statement: Any) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    if not isinstance(statement, dict):
        return result
    lines = statement.get("full_statement")
    if not isinstance(lines, list):
        return result
    for line in lines:
        if not isinstance(line, dict):
            continue
        label = str(line.get("particular", "")).strip().casefold()
        history = line.get("history")
        if not label or not isinstance(history, list):
            continue
        result[label] = {
            str(point.get("period", "")).strip(): value
            for point in history if isinstance(point, dict)
            if (value := _number(point.get("value"))) is not None
        }
    return result


def extract_inputs(raw_payload: dict[str, Any]) -> dict[str, Any]:
    """Extract only known Upstox statement lines; never infer debt or CapEx."""
    cf = raw_payload.get("cash_flow") or {}
    bs = raw_payload.get("balance_sheet") or {}
    cf_lines, bs_lines = _line_values(cf), _line_values(bs)
    op_line = cf_lines.get("cash flow from operations", {})
    periods = sorted(op_line, reverse=True)
    period = periods[0] if periods else None
    ocf = op_line.get(period) if period else None
    capex_lines = [v for k, v in cf_lines.items() if k == "capital expenditure"]
    capex = None
    if period:
        found = [line[period] for line in capex_lines if period in line]
        if found:
            # Upstox statement cash outflows use negative values. Normalize to
            # positive expenditure before the FCF formula subtracts it.
            capex = abs(found[0])
    cash_line = cf_lines.get("cash (end of the year)", {})
    cash = cash_line.get(period) if period else None

    bs_period_lines = ["total equity & liabilities", "current liabilities", "non-current liabilities"]
    common_periods = None
    for label in bs_period_lines:
        line_periods = set(bs_lines.get(label, {}))
        common_periods = line_periods if common_periods is None else common_periods & line_periods
    bs_period = sorted(common_periods or [], reverse=True)[0] if common_periods else None
    cf_basis = str(cf.get("type") or "").strip().casefold()
    bs_basis = str(bs.get("type") or "").strip().casefold()
    equity = None
    if bs_period and cf_basis and bs_basis and cf_basis == bs_basis:
        # Balance-sheet identity: equity = total equity & liabilities minus
        # current and non-current liabilities, all from the same period.
        equity = (bs_lines["total equity & liabilities"][bs_period]
                  - bs_lines["current liabilities"][bs_period]
                  - bs_lines["non-current liabilities"][bs_period])

    return {
        "operating_cash_flow": ocf, "capex": capex, "cash": cash,
        "cash_period": period, "balance_period": bs_period,
        "total_equity": equity, "total_debt": bs_lines.get("total debt", {}).get(bs_period) if bs_period else None,
        "fcf_yield": None, "ocf_ev_yield": None, "debt_equity": None,
        "fcf_yield_reason": (
            "CapEx line not found in Upstox Cash Flow response"
            if capex is None else "Market cap unavailable: verified shares outstanding not available"
        ),
        "ocf_ev_yield_reason": "Enterprise value unavailable: market cap and/or total debt missing",
        "debt_equity_reason": "Total debt not found in Upstox Balance Sheet response",
        "statement_basis": str(cf.get("type") or bs.get("type") or ""),
        "currency": "INR", "units": str(cf.get("units_in") or bs.get("units_in") or ""),
    }


def load_instrument_keys(session: requests.Session, *, timeout: int = 45) -> dict[str, str]:
    """Load official NSE instrument keys indexed by ISIN from Upstox JSON master."""
    response = session.get(INSTRUMENT_MASTER_URL, timeout=timeout)
    response.raise_for_status()
    content = response.content
    if content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    records = json.loads(content)
    result: dict[str, str] = {}
    for row in records:
        if (row.get("exchange") == "NSE" and row.get("segment") == "NSE_EQ"
                and row.get("instrument_type") == "EQ" and row.get("isin") and row.get("instrument_key")):
            result[str(row["isin"]).upper()] = str(row["instrument_key"])
    if not result:
        raise RuntimeError("Upstox NSE instrument master contained no NSE equity keys")
    return result


def cached_instrument_keys(db: sqlite3.Connection, session: requests.Session,
                           isin_symbols: dict[str, tuple[str, str]], *, force: bool = False) -> dict[str, str]:
    """Reuse the cached official instrument master; refresh at most weekly."""
    db.executescript(COLLECTOR_DDL)
    cached = {str(isin).upper(): str(key) for key, isin in db.execute(
        "SELECT instrument_key,isin FROM upstox_instrument_master")}
    metadata = db.execute("SELECT refreshed_at FROM upstox_instrument_master_metadata "
                          "WHERE master_name='NSE_EQ'").fetchone()
    refreshed = metadata[0] if metadata else None
    stale = True
    if refreshed:
        try:
            stale = (datetime.now(INDIA_TZ) - datetime.fromisoformat(refreshed)).total_seconds() > MASTER_TTL_SECONDS
        except ValueError:
            stale = True
    wanted = {isin.upper() for isin in isin_symbols}
    if not force and cached and not stale:
        return {isin: cached[isin] for isin in wanted if isin in cached}
    response = session.get(INSTRUMENT_MASTER_URL, timeout=45)
    response.raise_for_status()
    content = response.content
    if content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    records = json.loads(content)
    known = {isin: (symbol, company) for isin, (symbol, company) in isin_symbols.items()}
    refreshed_at = datetime.now(INDIA_TZ).isoformat(timespec="seconds")
    for item in records:
        isin = str(item.get("isin") or "").upper()
        symbol_company = known.get(isin)
        if (not symbol_company or item.get("exchange") != "NSE"
                or item.get("segment") != "NSE_EQ" or item.get("instrument_type") != "EQ"):
            continue
        key = str(item.get("instrument_key") or "")
        if not key or key in {"None", "null"}:
            continue
        db.execute("""INSERT INTO upstox_instrument_master(instrument_key,isin,symbol,company,refreshed_at)
            VALUES(?,?,?,?,?) ON CONFLICT(instrument_key) DO UPDATE SET isin=excluded.isin,
            symbol=excluded.symbol,company=excluded.company,refreshed_at=excluded.refreshed_at""",
                   (key, isin, symbol_company[0], symbol_company[1] or item.get("name"), refreshed_at))
    db.execute("INSERT INTO upstox_instrument_master_metadata(master_name,refreshed_at,source_url) "
               "VALUES('NSE_EQ',?,?) ON CONFLICT(master_name) DO UPDATE SET "
               "refreshed_at=excluded.refreshed_at,source_url=excluded.source_url",
               (refreshed_at, INSTRUMENT_MASTER_URL))
    db.commit()
    cached = {str(isin).upper(): str(key) for key, isin in db.execute(
        "SELECT instrument_key,isin FROM upstox_instrument_master")}
    return {isin: cached[isin] for isin in wanted if isin in cached}


def migrate_snapshot_schema(db: sqlite3.Connection) -> None:
    """Create or add columns to fundamentals_snapshot without dropping data."""
    db.execute(SNAPSHOT_DDL)
    columns = {row[1] for row in db.execute("PRAGMA table_info(fundamentals_snapshot)")}
    for name, sql_type in SNAPSHOT_COLUMNS.items():
        if name not in columns:
            db.execute(f"ALTER TABLE fundamentals_snapshot ADD COLUMN {name} {sql_type}")


def migrate_history_schema(db: sqlite3.Connection) -> None:
    """Add quote and diagnostic columns without rebuilding history."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(upstox_fundamentals_history)")}
    if not columns:
        raise RuntimeError("upstox_fundamentals_history does not exist; load fundamentals first")
    for name, sql_type in HISTORY_COLUMNS.items():
        if name not in columns:
            db.execute(f"ALTER TABLE upstox_fundamentals_history ADD COLUMN {name} {sql_type}")


def migrate_collector_schema(db: sqlite3.Connection) -> None:
    db.executescript(COLLECTOR_DDL)
    columns = {row[1] for row in db.execute("PRAGMA table_info(upstox_market_quote_snapshots)")}
    for name in ("api_symbol", "last_trade_time"):
        if name not in columns:
            db.execute(f"ALTER TABLE upstox_market_quote_snapshots ADD COLUMN {name} TEXT")
    for rowid, payload in db.execute("SELECT rowid,response_json FROM upstox_market_quote_snapshots "
                                     "WHERE api_symbol IS NULL OR last_trade_time IS NULL").fetchall():
        try:
            quote = json.loads(payload)
        except (TypeError, ValueError):
            continue
        db.execute("UPDATE upstox_market_quote_snapshots SET api_symbol=?,last_trade_time=? WHERE rowid=?",
                   (quote.get("symbol"), quote.get("last_trade_time"), rowid))
    existing = db.execute("SELECT refreshed_at FROM upstox_instrument_master_metadata "
                          "WHERE master_name='NSE_EQ'").fetchone()
    if not existing:
        prior_refresh = db.execute("SELECT MAX(refreshed_at) FROM upstox_instrument_master").fetchone()[0]
        if prior_refresh:
            db.execute("INSERT INTO upstox_instrument_master_metadata(master_name,refreshed_at,source_url) "
                       "VALUES('NSE_EQ',?,?)", (prior_refresh, INSTRUMENT_MASTER_URL))


COLLECTOR_DDL = """
CREATE TABLE IF NOT EXISTS upstox_instrument_master (
 instrument_key TEXT PRIMARY KEY, isin TEXT NOT NULL, symbol TEXT NOT NULL,
 company TEXT, refreshed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_upstox_instrument_isin ON upstox_instrument_master(isin);
CREATE TABLE IF NOT EXISTS upstox_instrument_master_metadata (
 master_name TEXT PRIMARY KEY, refreshed_at TEXT NOT NULL, source_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS upstox_market_quote_snapshots (
 instrument_key TEXT NOT NULL, symbol TEXT NOT NULL, isin TEXT NOT NULL,
 last_price REAL NOT NULL, market_data_timestamp TEXT NOT NULL,
 api_symbol TEXT, last_trade_time TEXT,
 collection_timestamp TEXT NOT NULL, source TEXT NOT NULL,
 collection_run_id INTEGER NOT NULL, batch_number INTEGER NOT NULL,
 response_json TEXT NOT NULL,
 PRIMARY KEY(instrument_key,market_data_timestamp)
);
CREATE INDEX IF NOT EXISTS idx_upstox_quotes_symbol_time
 ON upstox_market_quote_snapshots(symbol,market_data_timestamp DESC);
CREATE TABLE IF NOT EXISTS upstox_quote_collection_runs (
 run_id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL,
 heartbeat_at TEXT NOT NULL, finished_at TEXT, collection_date TEXT NOT NULL,
 host TEXT NOT NULL, pid INTEGER NOT NULL, status TEXT NOT NULL,
 universe_size INTEGER NOT NULL DEFAULT 0, total_batches INTEGER NOT NULL DEFAULT 0,
 successful_batches INTEGER NOT NULL DEFAULT 0, failed_batches INTEGER NOT NULL DEFAULT 0,
 updated_stocks INTEGER NOT NULL DEFAULT 0, missing_instruments INTEGER NOT NULL DEFAULT 0,
 requests_consumed INTEGER NOT NULL DEFAULT 0, duration_seconds REAL,
 last_successful_at TEXT, summary_json TEXT
);
CREATE TABLE IF NOT EXISTS upstox_quote_collection_batches (
 run_id INTEGER NOT NULL, batch_number INTEGER NOT NULL, batch_hash TEXT NOT NULL,
 instrument_keys_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 attempt_count INTEGER NOT NULL DEFAULT 0, error_message TEXT,
 response_timestamp TEXT, completed_at TEXT,
 PRIMARY KEY(run_id,batch_number), UNIQUE(run_id,batch_hash)
);
CREATE TABLE IF NOT EXISTS upstox_quote_missing_instruments (
 run_id INTEGER NOT NULL, batch_number INTEGER NOT NULL, instrument_key TEXT NOT NULL,
 symbol TEXT, status TEXT NOT NULL, detected_at TEXT NOT NULL,
 PRIMARY KEY(run_id,batch_number,instrument_key)
);
CREATE TABLE IF NOT EXISTS upstox_rate_limit_requests (
 request_id INTEGER PRIMARY KEY AUTOINCREMENT, endpoint_bucket TEXT NOT NULL,
 run_id INTEGER, requested_at REAL NOT NULL, status_code INTEGER,
 result TEXT NOT NULL DEFAULT 'reserved'
);
CREATE INDEX IF NOT EXISTS idx_upstox_rate_window
 ON upstox_rate_limit_requests(endpoint_bucket,requested_at);
"""


class PersistentRateLimiter:
    """Cross-process rolling-window limiter backed by SQLite reservations."""

    def __init__(self, db: sqlite3.Connection, *, bucket: str = QUOTE_ENDPOINT,
                 limits: dict[str, int] | None = None, clock=time.time, sleeper=time.sleep):
        self.db, self.bucket = db, bucket
        self.limits = limits or QUOTE_BUCKET
        self.clock, self.sleeper = clock, sleeper

    def reserve(self, run_id: int | None = None) -> int:
        while True:
            now = self.clock()
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("DELETE FROM upstox_rate_limit_requests WHERE endpoint_bucket=? AND requested_at<?",
                            (self.bucket, now - 1860.0))
            recent = [r[0] for r in self.db.execute(
                "SELECT requested_at FROM upstox_rate_limit_requests "
                "WHERE endpoint_bucket=? AND requested_at>? ORDER BY requested_at",
                (self.bucket, now - 1800.0),
            )]
            candidate = max([now, *recent])
            while True:
                moved = False
                for window, max_count in ((1.0, self.limits["per_second"]),
                                          (60.0, self.limits["per_minute"]),
                                          (1800.0, self.limits["per_30_minutes"])):
                    active = [stamp for stamp in recent if candidate - window < stamp <= candidate]
                    if len(active) >= max_count:
                        candidate = min(active) + window
                        moved = True
                        break
                if not moved:
                    break
            delay = max(0.0, candidate - now)
            cursor = self.db.execute(
                "INSERT INTO upstox_rate_limit_requests(endpoint_bucket,run_id,requested_at) "
                "VALUES(?,?,?)", (self.bucket, run_id, candidate),
            )
            self.db.commit()
            if delay:
                self.sleeper(delay)
            return int(cursor.lastrowid)

    def finish(self, request_id: int, status_code: int | None, result: str) -> None:
        self.db.execute("UPDATE upstox_rate_limit_requests SET status_code=?,result=? WHERE request_id=?",
                        (status_code, result, request_id))
        self.db.commit()

    def remaining(self) -> dict[str, int]:
        now = self.clock()
        counts = {window: self.db.execute(
            "SELECT COUNT(*) FROM upstox_rate_limit_requests WHERE endpoint_bucket=? AND requested_at>?",
            (self.bucket, now - seconds),
        ).fetchone()[0] for window, seconds in (("per_second", 1), ("per_minute", 60), ("per_30_minutes", 1800))}
        return {name: max(0, self.limits[name] - counts[name]) for name in counts}


def _retry_after_seconds(response: requests.Response | None) -> float | None:
    if response is None:
        return None
    header = response.headers.get("Retry-After")
    if not header:
        return None
    try:
        return max(0.0, float(header))
    except ValueError:
        try:
            return max(0.0, (parsedate_to_datetime(header).timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError):
            return None


def _batch_request(session: requests.Session, keys: list[str], limiter: PersistentRateLimiter,
                   run_id: int, *, max_retries: int = MAX_RETRIES,
                   sleeper=time.sleep, jitter=random.uniform) -> tuple[dict[str, dict[str, Any]], int]:
    for attempt in range(max_retries + 1):
        request_id = limiter.reserve(run_id)
        response = None
        try:
            response = session.get(V3_QUOTES_URL, params={"instrument_key": ",".join(keys)}, timeout=30)
            status = response.status_code
            if status == 429 or status in {500, 502, 503, 504}:
                limiter.finish(request_id, status, "retryable_http_error")
                if attempt >= max_retries:
                    response.raise_for_status()
                delay = _retry_after_seconds(response) if status == 429 else None
                sleeper(delay if delay is not None else min(60.0, 0.5 * (2 ** attempt) + jitter(0, 0.3)))
                continue
            if status in {400, 401, 403, 404, 422}:
                limiter.finish(request_id, status, "permanent_http_error")
                response.raise_for_status()
            response.raise_for_status()
            payload = response.json()
            if payload.get("status") not in (None, "success"):
                limiter.finish(request_id, status, "api_error")
                raise RuntimeError(f"Upstox V3 returned status {payload.get('status')}")
            data = payload.get("data") or {}
            quotes = {str(item["instrument_token"]): item for item in data.values()
                      if isinstance(item, dict) and item.get("instrument_token")}
            limiter.finish(request_id, status, "success")
            return quotes, request_id
        except (requests.ConnectionError, requests.Timeout) as error:
            limiter.finish(request_id, None, "network_error")
            if attempt >= max_retries:
                raise
            sleeper(min(60.0, 0.5 * (2 ** attempt) + jitter(0, 0.3)))
        except requests.HTTPError:
            raise
    raise RuntimeError("Unreachable quote retry state")


def calculate_metrics(inputs: dict[str, Any], *, market_price: float | None,
                      shares_outstanding: float | None, total_debt: float | None,
                      total_equity: float | None, cash: float | None) -> dict[str, Any]:
    """Compute ratios only when each required input is present and valid."""
    ocf, capex = inputs.get("operating_cash_flow"), inputs.get("capex")
    # Upstox statements are in crore in the current stored dataset; quote is
    # INR/share and verified share count is shares, so normalize INR to crore.
    market_cap = (market_price * shares_outstanding / 10_000_000
                 if market_price and shares_outstanding else None)
    enterprise_value = market_cap + total_debt - cash if (
        market_cap is not None and total_debt is not None and cash is not None
    ) else None
    fcf_yield = ((ocf - capex) / market_cap * 100
                 if ocf is not None and capex is not None and market_cap and market_cap > 0 else None)
    ocf_ev_yield = (ocf / enterprise_value * 100
                    if ocf is not None and enterprise_value is not None and enterprise_value != 0 else None)
    debt_equity = (total_debt / total_equity
                   if total_debt is not None and total_equity is not None and total_equity != 0 else None)
    return {"market_cap": market_cap, "enterprise_value": enterprise_value,
            "fcf_yield": fcf_yield, "ocf_ev_yield": ocf_ev_yield,
            "debt_equity": debt_equity}


def _chunks(items: list[tuple[str, str]], size: int = 500) -> list[list[tuple[str, str]]]:
    """Deduplicate keys, discard blanks, then split instrument/symbol pairs."""
    if not 1 <= size <= 500:
        raise ValueError("V3 request batch size must be between 1 and 500")
    unique = {}
    for key, symbol in items:
        if key and key not in {"None", "null"}:
            unique.setdefault(key, symbol)
    ordered = sorted(unique.items())
    return [ordered[i:i + size] for i in range(0, len(ordered), size)]


def _pid_is_alive(pid: int, host: str, heartbeat: str) -> bool:
    if host != socket.gethostname():
        try:
            return (datetime.now(INDIA_TZ) - datetime.fromisoformat(heartbeat)).total_seconds() < 7200
        except ValueError:
            return True
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, ValueError):
        return False
    except PermissionError:
        return True


def _start_or_resume_run(db: sqlite3.Connection, collection_date: str) -> int:
    db.execute("BEGIN IMMEDIATE")
    running = db.execute("SELECT run_id,host,pid,heartbeat_at FROM upstox_quote_collection_runs "
                         "WHERE status='running' ORDER BY run_id DESC LIMIT 1").fetchone()
    if running:
        if _pid_is_alive(int(running[2]), running[1], running[3]):
            db.rollback()
            raise RuntimeError(f"Quote collection run {running[0]} is already active")
        db.execute("UPDATE upstox_quote_collection_runs SET status='interrupted' WHERE run_id=?", (running[0],))
    row = db.execute("SELECT run_id FROM upstox_quote_collection_runs "
                     "WHERE collection_date=? AND status IN ('partial','interrupted') "
                     "ORDER BY run_id DESC LIMIT 1", (collection_date,)).fetchone()
    now = datetime.now(INDIA_TZ).isoformat(timespec="seconds")
    if row:
        run_id = int(row[0])
        db.execute("UPDATE upstox_quote_collection_runs SET status='running',pid=?,host=?,heartbeat_at=? "
                   "WHERE run_id=?", (os.getpid(), socket.gethostname(), now, run_id))
    else:
        cursor = db.execute("INSERT INTO upstox_quote_collection_runs "
                            "(started_at,heartbeat_at,collection_date,host,pid,status) VALUES(?,?,?,?,?,'running')",
                            (now, now, collection_date, socket.gethostname(), os.getpid()))
        run_id = int(cursor.lastrowid)
    db.commit()
    return run_id


def _save_quote(db: sqlite3.Connection, run_id: int, batch_number: int,
                row: tuple[Any, ...], key: str, quote: dict[str, Any]) -> bool:
    (as_of, symbol, isin, sector, pe, pb, ev_ebitda, roe, roce, growth, raw_json) = row
    price = _number(quote.get("last_price"))
    if price is None:
        return False
    quote_timestamp = quote.get("timestamp") or quote.get("last_trade_time")
    quote_timestamp = str(quote_timestamp or datetime.now(INDIA_TZ).isoformat(timespec="seconds"))
    collected_at = datetime.now(INDIA_TZ).isoformat(timespec="seconds")
    quote_raw = json.dumps(quote, sort_keys=True, allow_nan=False)
    db.execute("""INSERT OR IGNORE INTO upstox_market_quote_snapshots
        (instrument_key,symbol,isin,last_price,market_data_timestamp,api_symbol,last_trade_time,
         collection_timestamp,source,collection_run_id,batch_number,response_json)
         VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (key, symbol, isin, price, quote_timestamp, quote.get("symbol"),
                quote.get("last_trade_time"), collected_at, QUOTE_SOURCE,
                run_id, batch_number, quote_raw))
    values = extract_inputs(json.loads(raw_json))
    metrics = calculate_metrics(values, market_price=price, shares_outstanding=None,
                                total_debt=values["total_debt"],
                                total_equity=values["total_equity"], cash=values["cash"])
    fcf_reason = ("CapEx line not found in Upstox Cash Flow response" if values["capex"] is None
                  else "Market cap unavailable: shares outstanding not available")
    ocf_reason = "Enterprise value unavailable: verified shares outstanding and total debt not available"
    debt_reason = ("Total debt not found in Upstox Balance Sheet response" if values["total_debt"] is None
                   else "Debt/Equity unavailable: total equity is not available for the same statement period and basis")
    fields = {
        "latest_operating_cash_flow": values["operating_cash_flow"], "latest_capex": values["capex"],
        "market_price": price, "market_price_timestamp": quote_timestamp,
        "market_price_source": QUOTE_SOURCE, "quote_raw_json": quote_raw, "instrument_key": key,
        "shares_outstanding": None, "shares_source": None, "shares_as_of_date": None,
        "market_cap": metrics["market_cap"], "total_debt": values["total_debt"],
        "total_equity": values["total_equity"], "cash_and_equivalents": values["cash"],
        "fcf_yield": metrics["fcf_yield"], "ocf_ev_yield": metrics["ocf_ev_yield"],
        "debt_equity": metrics["debt_equity"], "fcf_yield_reason": fcf_reason,
        "ocf_ev_yield_reason": ocf_reason, "debt_equity_reason": debt_reason,
    }
    columns = list(fields)
    db.execute(f"UPDATE upstox_fundamentals_history SET {','.join(c+'=?' for c in columns)} "
               "WHERE snapshot_date=? AND symbol=?", (*[fields[c] for c in columns], as_of, symbol))
    snapshot = {
        "symbol": symbol, "sector": sector or "", "report_period": values["cash_period"] or "",
        "as_of_date": as_of, "source": f"Upstox fundamentals + {QUOTE_SOURCE}",
        "pe": pe, "pb": pb, "ev_ebitda": ev_ebitda, "fcf_yield": metrics["fcf_yield"],
        "ocf_ev_yield": metrics["ocf_ev_yield"], "roe": roe, "roce": roce,
        "debt_equity": metrics["debt_equity"], "earnings_growth": growth, **fields,
        "statement_basis": values["statement_basis"], "currency": values["currency"],
        "units": values["units"], "fundamentals_raw_json": raw_json,
    }
    columns = list(snapshot)
    db.execute(f"INSERT INTO fundamentals_snapshot({','.join(columns)}) "
               f"VALUES({','.join('?' for _ in columns)}) ON CONFLICT(symbol,as_of_date) DO UPDATE SET "
               + ",".join(c + "=excluded." + c for c in columns if c not in {"symbol", "as_of_date"}),
               [snapshot[c] for c in columns])
    return True


def _cached_quote_remaining(db: sqlite3.Connection) -> dict[str, int] | None:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='upstox_rate_limit_requests'").fetchone():
        return None
    return PersistentRateLimiter(db).remaining()


def refresh_quotes(database: str = "nse_stock_prices.sqlite3", *, limit: int | None = None,
                   dry_run: bool = False, max_retries: int = MAX_RETRIES,
                   force: bool = False) -> dict[str, Any]:
    """Bulk V3 daily quote collection with rolling limits, retries and resume."""
    with sqlite3.connect(database, timeout=60) as db:
        rows = db.execute("""
            SELECT h.snapshot_date,h.symbol,h.isin,h.sector,h.pe,h.pb,h.ev_ebitda,h.roe,h.roce,
                   h.earnings_growth,h.raw_payload_json
            FROM upstox_fundamentals_history h
            JOIN (SELECT symbol,MAX(snapshot_date) d FROM upstox_fundamentals_history GROUP BY symbol)
                 latest ON latest.symbol=h.symbol AND latest.d=h.snapshot_date ORDER BY h.symbol
        """).fetchall()
        rows = rows[:limit] if limit else rows
        if dry_run:
            master_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='upstox_instrument_master'").fetchone()
            cached = {}
            if master_exists:
                cached = {isin: key for key, isin in db.execute("SELECT instrument_key,isin FROM upstox_instrument_master")}
            metadata_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                          "AND name='upstox_instrument_master_metadata'").fetchone()
            master_cached = False
            if metadata_exists:
                refreshed = db.execute("SELECT refreshed_at FROM upstox_instrument_master_metadata "
                                       "WHERE master_name='NSE_EQ'").fetchone()
                if refreshed:
                    try:
                        master_cached = (datetime.now(INDIA_TZ) - datetime.fromisoformat(refreshed[0])).total_seconds() < MASTER_TTL_SECONDS
                    except ValueError:
                        pass
            key_pairs = [(cached.get(str(row[2]).upper(), ""), row[1]) for row in rows]
            known_keys = _chunks(key_pairs)
            estimated = (len(known_keys) if master_cached else (len(rows) + 499) // 500)
            return {"dry_run": True, "total_stocks": len(rows),
                    "instrument_keys_known": sum(len(batch) for batch in known_keys),
                    "total_batches": estimated, "estimated_api_requests": estimated,
                    "remaining_rate_capacity": _cached_quote_remaining(db),
                    "master_cached": master_cached}
        run_table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                               "AND name='upstox_quote_collection_runs'").fetchone()
        if run_table and not force:
            today = datetime.now(INDIA_TZ).date().isoformat()
            completed = db.execute("SELECT summary_json FROM upstox_quote_collection_runs "
                                   "WHERE collection_date=? AND status='complete' "
                                   "ORDER BY run_id DESC LIMIT 1", (today,)).fetchone()
            if completed:
                prior = json.loads(completed[0]) if completed[0] else {}
                return {**prior, "skipped": True, "skip_reason": "A successful quote collection already ran today"}

    load_local_env()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("UPSTOX_ACCESS_TOKEN is missing from environment/.env")
    client = requests.Session()
    client.headers.update({**HEADERS, "Authorization": f"Bearer {token}"})
    started = time.monotonic()
    try:
        with sqlite3.connect(database, timeout=60) as db:
            migrate_collector_schema(db)
            migrate_history_schema(db)
            migrate_snapshot_schema(db)
            collection_date = datetime.now(INDIA_TZ).date().isoformat()
            run_id = _start_or_resume_run(db, collection_date)
            universe = {str(row[2]).upper(): (str(row[1]), str(row[3] or "")) for row in rows}
            keys_by_isin = cached_instrument_keys(db, client, universe)
            keyed_rows = {keys_by_isin[isin]: row for row in rows
                          if (isin := str(row[2]).upper()) in keys_by_isin}
            batches = _chunks([(key, row[1]) for key, row in keyed_rows.items()])
            if not batches:
                raise RuntimeError("No valid NSE equity instrument keys mapped to the Value universe")
            missing_master = [(row[2], row[1]) for row in rows if str(row[2]).upper() not in keys_by_isin]
            for isin, symbol in missing_master:
                db.execute("""INSERT INTO upstox_quote_missing_instruments
                    (run_id,batch_number,instrument_key,symbol,status,detected_at) VALUES(?,0,?,?,?,?)
                    ON CONFLICT(run_id,batch_number,instrument_key) DO UPDATE SET
                    status=excluded.status,detected_at=excluded.detected_at""",
                           (run_id, f"UNMAPPED:{isin}", symbol, "no_valid_nse_equity_key",
                            datetime.now(INDIA_TZ).isoformat(timespec="seconds")))
            if missing_master:
                db.execute("UPDATE upstox_quote_collection_runs SET missing_instruments=missing_instruments+? WHERE run_id=?",
                           (len(missing_master), run_id))
            db.commit()
            for batch_number, batch in enumerate(batches, 1):
                pairs = [(key, symbol) for key, symbol in batch]
                keys = [key for key, _ in pairs]
                digest = hashlib.sha256("\n".join(keys).encode()).hexdigest()
                record = db.execute("SELECT batch_number,status,attempt_count FROM upstox_quote_collection_batches "
                                    "WHERE run_id=? AND batch_hash=?", (run_id, digest)).fetchone()
                if record:
                    saved_batch_number, status, attempts = record
                    if status == "success":
                        continue
                    batch_number = int(saved_batch_number)
                    if attempts > max_retries:
                        continue
                    db.execute("UPDATE upstox_quote_collection_batches SET status='running',attempt_count=attempt_count+1,error_message=NULL "
                               "WHERE run_id=? AND batch_number=?", (run_id, batch_number))
                else:
                    db.execute("""INSERT INTO upstox_quote_collection_batches
                        (run_id,batch_number,batch_hash,instrument_keys_json,status,attempt_count)
                        VALUES(?,?,?,?, 'running',1)""",
                               (run_id, batch_number, digest, json.dumps(keys)))
                db.execute("UPDATE upstox_quote_collection_runs SET heartbeat_at=? WHERE run_id=?",
                           (datetime.now(INDIA_TZ).isoformat(timespec="seconds"), run_id))
                db.commit()
                limiter = PersistentRateLimiter(db)
                try:
                    quotes, _ = _batch_request(client, keys, limiter, run_id, max_retries=max_retries)
                    success_count = missing_count = 0
                    response_time = None
                    for key, symbol in pairs:
                        quote = quotes.get(key)
                        if quote is None or _number(quote.get("last_price")) is None:
                            db.execute("""INSERT INTO upstox_quote_missing_instruments
                                (run_id,batch_number,instrument_key,symbol,status,detected_at) VALUES(?,?,?,?,?,?)
                                ON CONFLICT(run_id,batch_number,instrument_key) DO UPDATE SET
                                status=excluded.status,detected_at=excluded.detected_at""",
                                        (run_id, batch_number, key, symbol, "missing_from_response",
                                         datetime.now(INDIA_TZ).isoformat(timespec="seconds")))
                            missing_count += 1
                            continue
                        _save_quote(db, run_id, batch_number, keyed_rows[key], key, quote)
                        response_time = response_time or quote.get("timestamp") or quote.get("last_trade_time")
                        success_count += 1
                    db.execute("UPDATE upstox_quote_collection_batches SET status='success',response_timestamp=?,completed_at=? "
                               "WHERE run_id=? AND batch_number=?",
                               (response_time, datetime.now(INDIA_TZ).isoformat(timespec="seconds"), run_id, batch_number))
                    db.execute("UPDATE upstox_quote_collection_runs SET heartbeat_at=?,updated_stocks=updated_stocks+?,missing_instruments=missing_instruments+?,last_successful_at=? "
                               "WHERE run_id=?", (datetime.now(INDIA_TZ).isoformat(timespec="seconds"),
                                                  success_count, missing_count,
                                                  datetime.now(INDIA_TZ).isoformat(timespec="seconds"), run_id))
                    db.commit()
                except Exception as error:
                    db.execute("UPDATE upstox_quote_collection_batches SET status='failed',error_message=? "
                               "WHERE run_id=? AND batch_number=?", (f"{type(error).__name__}: {error}", run_id, batch_number))
                    db.commit()
                    logging.exception("Quote batch %s failed", batch_number)
            failed = db.execute("SELECT COUNT(*) FROM upstox_quote_collection_batches WHERE run_id=? AND status!='success'",
                                (run_id,)).fetchone()[0]
            succeeded = db.execute("SELECT COUNT(*) FROM upstox_quote_collection_batches WHERE run_id=? AND status='success'",
                                   (run_id,)).fetchone()[0]
            requests_used = db.execute("SELECT COUNT(*) FROM upstox_rate_limit_requests WHERE run_id=?",
                                       (run_id,)).fetchone()[0]
            updated = db.execute("SELECT updated_stocks,missing_instruments FROM upstox_quote_collection_runs WHERE run_id=?",
                                 (run_id,)).fetchone()
            last_success = db.execute("SELECT last_successful_at FROM upstox_quote_collection_runs WHERE run_id=?",
                                      (run_id,)).fetchone()[0]
            elapsed = round(time.monotonic() - started, 3)
            status = "partial" if failed else "complete"
            summary = {"run_id": run_id, "total_stocks": len(rows), "total_batches": len(batches),
                       "valid_instrument_keys": len(keyed_rows),
                       "successful_batches": succeeded, "failed_batches": failed,
                       "updated_stocks": updated[0], "missing_instruments": updated[1],
                       "api_requests_consumed": requests_used,
                       "remaining_rate_capacity": PersistentRateLimiter(db).remaining(),
                       "duration_seconds": elapsed,
                       "last_successful_collection_timestamp": last_success}
            db.execute("UPDATE upstox_quote_collection_runs SET status=?,finished_at=?,duration_seconds=?,"
                       "universe_size=?,total_batches=?,successful_batches=?,failed_batches=?,requests_consumed=?,summary_json=? "
                       "WHERE run_id=?", (status, datetime.now(INDIA_TZ).isoformat(timespec="seconds"),
                                           elapsed, len(rows), len(batches), succeeded, failed, requests_used,
                                           json.dumps(summary), run_id))
            db.commit()
            return summary
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="nse_stock_prices.sqlite3")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-retries", type=int, default=MAX_RETRIES)
    parser.add_argument("--force", action="store_true", help="Collect another quote snapshot even if today's run completed")
    args = parser.parse_args()
    print(json.dumps(refresh_quotes(args.db, limit=args.limit, dry_run=args.dry_run,
                                    max_retries=args.max_retries, force=args.force), indent=2))
