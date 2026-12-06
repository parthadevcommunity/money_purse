#!/usr/bin/env python3
"""Refresh Upstox fundamentals into dated, change-only SQLite history.

Each refresh fetches current Upstox fundamentals, compares a canonical hash to
the latest stored version, and inserts a dated version only when the response
has changed. It applies persistent safety ceilings based on Upstox's published
standard API windows and reports partial endpoint responses separately. It does
not alter NSE filing data or Momentum tables.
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
from email.utils import parsedate_to_datetime
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from market_analytics import PROJECT_ROOT
from market_analytics.financial_metrics import calculate_debt_equity

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
UPSTOX_BASE = "https://api.upstox.com/v2/fundamentals"
NSE_EQUITY_MASTER = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
INDIA_TZ = ZoneInfo("Asia/Kolkata")
HEADERS = {"User-Agent": "MoneyPurseValueLoader/1.0", "Accept": "application/json"}
UPSTOX_RATE_LIMIT_DOCS = "https://upstox.com/developer/api-documentation/rate-limiting/"
# Upstox documents Standard API ceilings of 50/sec, 500/min, and 2,000 per
# rolling 30 minutes. Keep local safety margins and a slower default because
# this loader calls many distinct fundamentals endpoints for each company.
SAFE_REQUESTS_PER_SECOND = 45
SAFE_REQUESTS_PER_MINUTE = 450
SAFE_REQUESTS_PER_30_MINUTES = 1_800
DEFAULT_REQUEST_GAP_SECONDS = 1.25
FUNDAMENTAL_ENDPOINT_KEYS = (
    "profile", "key_ratios", "income_statement", "income_statement_quarterly",
    "income_statement_standalone", "income_statement_quarterly_standalone",
    "balance_sheet", "balance_sheet_standalone", "cash_flow", "cash_flow_standalone",
    "share_holdings", "corporate_actions", "competitors",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS upstox_fundamentals_history (
    snapshot_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    isin TEXT NOT NULL,
    company TEXT,
    sector TEXT,
    changed_at TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    pe REAL, pb REAL, ev_ebitda REAL, roa REAL, roe REAL, roce REAL,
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
CREATE TABLE IF NOT EXISTS upstox_fundamentals_request_starts (
    request_started_epoch REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_upstox_fundamentals_request_starts_epoch
    ON upstox_fundamentals_request_starts(request_started_epoch);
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
        "roa": "REAL", "latest_capex": "REAL", "market_price": "REAL",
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
        retry_after = response.headers.get("Retry-After")
        retry_after_seconds = None
        if retry_after:
            try:
                retry_after_seconds = max(0.0, float(retry_after))
            except ValueError:
                try:
                    retry_after_seconds = max(
                        0.0, (parsedate_to_datetime(retry_after).timestamp() - time.time())
                    )
                except (TypeError, ValueError, OverflowError):
                    retry_after_seconds = None
        retry_text = (f"; Retry-After={retry_after_seconds:.1f}s"
                      if retry_after_seconds is not None else "")
        raise UpstoxRateLimitError(
            "Upstox returned HTTP 429; stop this batch and retry after the "
            f"documented limit window resets{retry_text}",
            retry_after_seconds=retry_after_seconds,
        )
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
        if error.response is not None and error.response.status_code == 400:
            try:
                payload = error.response.json()
            except ValueError:
                payload = {}
            details = payload.get("errors", []) if isinstance(payload, dict) else []
            codes = {str(item.get("errorCode") or item.get("code") or "")
                     for item in details if isinstance(item, dict)}
            # The official Competitors API documents UDAPI1206 for an invalid
            # ISIN. Treat that as unavailable data for this stock and continue.
            if "UDAPI1206" in codes:
                return None
        raise


def _ratio_map(data: Any) -> dict[str, float | None]:
    mapping = {"P/E": "pe", "P/B": "pb", "EV/EBITDA": "ev_ebitda",
               "ROA": "roa", "ROE": "roe", "ROCE": "roce"}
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


def _payload_is_complete(raw_payload_json: str | None, *,
                         include_competitors: bool = False) -> bool:
    try:
        payload = json.loads(raw_payload_json or "{}")
    except (TypeError, json.JSONDecodeError):
        return False
    statuses = payload.get("endpoint_status")
    endpoint_errors = payload.get("endpoint_errors") or []
    if not include_competitors:
        endpoint_errors = [error for error in endpoint_errors
                           if not str(error).startswith("competitors:")]
    required_keys = (FUNDAMENTAL_ENDPOINT_KEYS if include_competitors else
                     tuple(key for key in FUNDAMENTAL_ENDPOINT_KEYS if key != "competitors"))
    return (isinstance(statuses, dict)
            and not endpoint_errors
            and all(statuses.get(key) in {"available", "not_found"}
                    for key in required_keys))


class UpstoxRateLimitError(RuntimeError):
    """Upstox returned HTTP 429; the current batch must stop."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class RequestPacer:
    """Persistently enforce safe rolling request windows across loader runs."""

    def __init__(self, minimum_gap: float, database: Path = DATABASE):
        self.minimum_gap = max(DEFAULT_REQUEST_GAP_SECONDS, minimum_gap)
        self.database = database
        self.lock = threading.Lock()
        self.halted = threading.Event()

    def stop(self) -> bool:
        """Halt new requests and return True only for the first stop signal."""
        with self.lock:
            first_stop = not self.halted.is_set()
            self.halted.set()
            return first_stop

    def wait(self) -> None:
        while True:
            with self.lock:
                if self.halted.is_set():
                    raise UpstoxRateLimitError("Batch paused after an Upstox rate limit response")
                now = time.time()
                with sqlite3.connect(self.database, timeout=60) as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute(
                        "DELETE FROM upstox_fundamentals_request_starts "
                        "WHERE request_started_epoch < ?", (now - 1_800,)
                    )
                    rows = db.execute(
                        "SELECT request_started_epoch FROM upstox_fundamentals_request_starts "
                        "ORDER BY request_started_epoch"
                    ).fetchall()
                    starts = [row[0] for row in rows]
                    delays = [self.minimum_gap - (now - starts[-1])] if starts else []
                    for window, limit in ((1, SAFE_REQUESTS_PER_SECOND),
                                          (60, SAFE_REQUESTS_PER_MINUTE),
                                          (1_800, SAFE_REQUESTS_PER_30_MINUTES)):
                        recent = [started for started in starts if started > now - window]
                        if len(recent) >= limit:
                            delays.append(recent[-limit] + window - now + 0.05)
                    delay = max(delays, default=0.0)
                    if delay <= 0:
                        db.execute(
                            "INSERT INTO upstox_fundamentals_request_starts VALUES(?)", (now,)
                        )
                        db.commit()
                        return
                    db.rollback()
            time.sleep(min(delay, 30.0))


def fetch_company(client: requests.Session, item: dict[str, str],
                  request_pacer: RequestPacer, *,
                  include_competitors: bool = True) -> dict[str, Any]:
    isin = item["isin"]
    base = f"{UPSTOX_BASE}/{isin}"

    def fetch(path: str, params: dict[str, str] | None = None, optional: bool = False) -> Any:
        request_pacer.wait()
        getter = _optional_json if optional else _get_json
        try:
            return getter(client, f"{base}/{path}", params)
        except UpstoxRateLimitError as error:
            if request_pacer.stop():
                print(f"Upstox HTTP 429 at {path} for {item['symbol']}; "
                      f"stopping new API calls. {error}", flush=True)
            raise
    # Keep every Upstox fundamentals response in the raw history. Quarterly
    # income summaries are separate from the annual detailed statements; the
    # API documents full_statement as annual even when quarterly is requested.
    requests_to_make = [
        ("profile", "profile", None),
        ("key_ratios", "key-ratios", None),
        ("income_statement", "income-statement",
         {"type": "consolidated", "time_period": "yearly", "fs": "true"}),
        ("income_statement_quarterly", "income-statement",
         {"type": "consolidated", "time_period": "quarterly", "fs": "true"}),
        ("income_statement_standalone", "income-statement",
         {"type": "standalone", "time_period": "yearly", "fs": "true"}),
        ("income_statement_quarterly_standalone", "income-statement",
         {"type": "standalone", "time_period": "quarterly", "fs": "true"}),
        ("balance_sheet", "balance-sheet", {"type": "consolidated", "fs": "true"}),
        ("balance_sheet_standalone", "balance-sheet", {"type": "standalone", "fs": "true"}),
        ("cash_flow", "cash-flow", {"type": "consolidated", "fs": "true"}),
        ("cash_flow_standalone", "cash-flow", {"type": "standalone", "fs": "true"}),
        ("share_holdings", "share-holdings", None),
        ("corporate_actions", "corporate-actions", None),
    ]
    raw: dict[str, Any] = {"api_payload_version": 2, "endpoints": {}, "endpoint_status": {}}
    if include_competitors:
        requests_to_make.append(("competitors", "competitors", None))
    else:
        raw["endpoints"]["competitors"] = None
        raw["endpoint_status"]["competitors"] = "skipped_not_required_for_ranking"
    endpoint_errors: list[str] = []
    for key, path, params in requests_to_make:
        try:
            data = fetch(path, params, optional=True)
            raw["endpoints"][key] = data
            raw["endpoint_status"][key] = "available" if data is not None else "not_found"
        except UpstoxRateLimitError as error:
            raw["endpoint_status"][key] = "rate_limited"
            endpoint_errors.append(f"{key}: {error}")
            break
        except (requests.RequestException, RuntimeError, ValueError, TypeError) as error:
            raw["endpoints"][key] = None
            raw["endpoint_status"][key] = "failed"
            endpoint_errors.append(f"{key}: {type(error).__name__}: {error}")
            response = getattr(error, "response", None)
            if response is not None and response.status_code in {401, 403}:
                break

    # Preserve the original keys expected by existing readers while retaining
    # the complete endpoint set under `endpoints` above.
    ratios = raw["endpoints"].get("key_ratios")
    income = raw["endpoints"].get("income_statement") or {}
    balance = raw["endpoints"].get("balance_sheet") or {}
    cashflow = raw["endpoints"].get("cash_flow") or {}
    raw.update({"key_ratios": ratios, "income_statement": income,
                "balance_sheet": balance, "cash_flow": cashflow,
                "endpoint_errors": endpoint_errors})

    # Upstox returns annual histories newest first. We derive net income growth
    # only when both years are present and the prior value is non-zero.
    income_lines = income.get("full_statement", []) if isinstance(income, dict) else []
    cf_lines = cashflow.get("full_statement", []) if isinstance(cashflow, dict) else []
    net_income = _history_values(income_lines, "Profit After Tax")
    op_cash = _history_values(cf_lines, "Cash flow from Operations")
    growth = None
    if len(net_income) >= 2 and net_income[1][1] != 0:
        growth = (net_income[0][1] - net_income[1][1]) / abs(net_income[1][1]) * 100
    from market_analytics.value.upstox_value_metrics import extract_inputs
    extracted = extract_inputs({"cash_flow": cashflow, "balance_sheet": balance})
    equity = extracted.get("total_equity")
    debt = extracted.get("total_debt")
    canonical = json.dumps(_canonicalize(raw), sort_keys=True,
                           separators=(",", ":"), allow_nan=False)
    return {
        **item,
        **_ratio_map(ratios),
        "earnings_growth": growth,
        "latest_net_income": net_income[0][1] if net_income else None,
        "previous_net_income": net_income[1][1] if len(net_income) > 1 else None,
        "latest_operating_cash_flow": op_cash[0][1] if op_cash else None,
        "latest_capex": extracted.get("capex"),
        "total_debt": debt,
        "total_equity": equity,
        "cash_and_equivalents": extracted.get("cash"),
        "debt_equity": calculate_debt_equity(debt, equity),
        "period_end": net_income[0][0] if net_income else None,
        "raw_payload_json": canonical,
        "payload_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "endpoint_errors": endpoint_errors,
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
    row = {
        "isin": record["isin"], "company": record.get("company"), "sector": record.get("sector"),
        "changed_at": datetime.now(INDIA_TZ).isoformat(timespec="seconds"),
        "payload_hash": record["payload_hash"], "pe": record.get("pe"), "pb": record.get("pb"),
        "ev_ebitda": record.get("ev_ebitda"), "roa": record.get("roa"),
        "roe": record.get("roe"), "roce": record.get("roce"),
        "earnings_growth": record.get("earnings_growth"),
        "fcf_yield": record.get("fcf_yield"), "ocf_ev_yield": record.get("ocf_ev_yield"),
        "debt_equity": record.get("debt_equity"),
        "latest_net_income": record.get("latest_net_income"),
        "previous_net_income": record.get("previous_net_income"),
        "latest_operating_cash_flow": record.get("latest_operating_cash_flow"),
        "latest_capex": record.get("latest_capex"), "total_debt": record.get("total_debt"),
        "total_equity": record.get("total_equity"),
        "cash_and_equivalents": record.get("cash_and_equivalents"),
        "period_end": record.get("period_end"), "raw_payload_json": record["raw_payload_json"],
    }
    if existing_today:
        assignments = ",".join(f"{column}=?" for column in row)
        db.execute(f"UPDATE upstox_fundamentals_history SET {assignments} "
                   "WHERE snapshot_date=? AND symbol=?",
                   (*row.values(), snapshot_date, record["symbol"]))
        return "updated"
    columns = ("snapshot_date", "symbol", *row.keys())
    db.execute(f"INSERT INTO upstox_fundamentals_history({','.join(columns)}) "
               f"VALUES({','.join('?' for _ in columns)})",
               (snapshot_date, record["symbol"], *row.values()))
    return "inserted"


def refresh(database: Path = DATABASE, *, limit: int | None = None,
            minimum_gap: float = DEFAULT_REQUEST_GAP_SECONDS, workers: int = 1,
            resume: bool = False,
            only_symbols: set[str] | None = None,
            missing_only: bool = False,
            include_competitors: bool = True) -> dict[str, int]:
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
            complete_today = {row[0] for row in db.execute(
                "SELECT symbol,raw_payload_json FROM upstox_fundamentals_history "
                "WHERE snapshot_date=?", (snapshot_date,),
            ) if _payload_is_complete(row[1], include_competitors=include_competitors)}
            universe = [item for item in universe if item["symbol"] not in complete_today]
        if limit:
            universe = universe[:limit]
        print(f"Upstox refresh: {len(universe)} symbols queued; "
              f"missing_only={missing_only}, workers={max(1, workers)}, "
              f"minimum request gap={max(DEFAULT_REQUEST_GAP_SECONDS, minimum_gap):.2f}s; "
              f"competitors_endpoint={'included' if include_competitors else 'skipped'}; "
              f"safety ceilings={SAFE_REQUESTS_PER_SECOND}/sec, "
              f"{SAFE_REQUESTS_PER_MINUTE}/min, "
              f"{SAFE_REQUESTS_PER_30_MINUTES}/30min per "
              f"{UPSTOX_RATE_LIMIT_DOCS}.", flush=True)

        request_pacer = RequestPacer(minimum_gap, database)
        def worker(item: dict[str, str]) -> tuple[dict[str, Any] | None, str | None, str | None]:
            client = requests.Session()
            client.headers.update({**HEADERS, "Authorization": f"Bearer {token}"})
            try:
                record = fetch_company(client, item, request_pacer,
                                       include_competitors=include_competitors)
                endpoint_errors = record.get("endpoint_errors") or []
                if not endpoint_errors:
                    return record, None, None
                joined_errors = "; ".join(endpoint_errors)
                if any("HTTP 429" in message for message in endpoint_errors):
                    status = "rate_limited"
                elif any("paused after an Upstox rate limit" in message
                          for message in endpoint_errors):
                    status = "paused"
                else:
                    status = "partial"
                return record, f"{item['symbol']}: {joined_errors}", status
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

        inserted = updated = unchanged = paused = partial = rate_limited = 0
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
                    record_status = error_status or result
                    db.execute("""
                        INSERT INTO upstox_symbol_refresh_status(snapshot_date,symbol,status,attempted_at,error_message)
                        VALUES(?,?,?,?,?) ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
                            status=excluded.status,attempted_at=excluded.attempted_at,
                            error_message=excluded.error_message
                    """, (snapshot_date, record["symbol"], record_status,
                          datetime.now(INDIA_TZ).isoformat(timespec="seconds"), error))
                    # Make each stock durable immediately. A later request
                    # failure or process interruption must not discard prior
                    # successful responses.
                    db.commit()
                if error:
                    if error_status == "paused":
                        paused += 1
                    elif error_status == "rate_limited":
                        rate_limited += 1
                        errors.append(error)
                    elif error_status == "partial":
                        partial += 1
                        errors.append(error)
                    else:
                        errors.append(error)
                    if not record:
                        symbol = error.split(":", 1)[0]
                        db.execute("""
                            INSERT INTO upstox_symbol_refresh_status(snapshot_date,symbol,status,attempted_at,error_message)
                            VALUES(?,?,?,?,?) ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
                                status=excluded.status,attempted_at=excluded.attempted_at,
                                error_message=excluded.error_message
                        """, (snapshot_date, symbol, error_status or "failed",
                              datetime.now(INDIA_TZ).isoformat(timespec="seconds"), error))
                    db.commit()
                if completed % 10 == 0:
                    print(f"Upstox refresh progress: {completed}/{len(universe)} symbols; "
                          f"{inserted} new date rows, {updated} same-day updates, "
                          f"{unchanged} unchanged, {partial} partial, {rate_limited} rate-limited, "
                          f"{len(errors)} failed/partial, {paused} paused.", flush=True)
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
                "partial_symbols": partial, "rate_limited_symbols": rate_limited,
                "failed_symbols": len(errors) - partial - rate_limited,
                "paused_symbols": paused}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--limit", type=int, help="Refresh only the first N symbols; useful for a pilot")
    parser.add_argument("--resume", action="store_true",
                        help="Skip only complete payloads stored for the current snapshot date")
    parser.add_argument("--symbol", action="append", default=[],
                        help="Refresh only this symbol; may be repeated")
    parser.add_argument("--missing-only", action="store_true",
                        help="Refresh only NSE symbols with no Upstox fundamentals history")
    parser.add_argument("--skip-competitors", action="store_true",
                        help="Skip the competitors endpoint (not used by Value ranking)")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--request-gap", type=float, default=DEFAULT_REQUEST_GAP_SECONDS,
                        help="Minimum gap between request starts; cannot be lower than the safety default")
    args = parser.parse_args()
    result = refresh(args.db, limit=args.limit, minimum_gap=args.request_gap,
                     workers=args.workers, resume=args.resume,
                     only_symbols=set(args.symbol) or None,
                     missing_only=args.missing_only,
                     include_competitors=not args.skip_competitors)
    print("Upstox SQLite refresh complete:")
    for key, value in result.items():
        print(f"  {key}: {value}")
    print("Unchanged responses were skipped; history keeps one row per stock and date.")


if __name__ == "__main__":
    main()
