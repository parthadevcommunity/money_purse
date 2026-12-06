"""Cache Yahoo Finance fundamentals for Growth and Value ranking inputs."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

from market_analytics import PROJECT_ROOT
from market_analytics.financial_metrics import (
    average_equity,
    calculate_debt_equity,
    calculate_ratio,
    calculate_roe,
    calculate_roce,
)

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
DEFAULT_DELAY_SECONDS = 1.0
DEFAULT_CACHE_DAYS = 7
INFO_FIELDS = (
    "currency", "financialCurrency", "symbol", "longName", "sector", "industry",
    "marketCap", "currentPrice", "regularMarketPrice", "sharesOutstanding",
    "trailingPE", "priceToBook", "enterpriseToEbitda", "returnOnEquity",
    "returnOnAssets", "debtToEquity", "totalDebt", "totalCash", "totalRevenue",
    "netIncomeToCommon", "operatingCashflow", "freeCashflow", "revenueGrowth",
    "earningsGrowth",
)
STATEMENT_ATTRS = (
    ("annual_income", "income_stmt"),
    ("annual_balance", "balance_sheet"),
    ("annual_cashflow", "cashflow"),
    ("quarterly_balance", "quarterly_balance_sheet"),
    ("ttm_income", "ttm_income_stmt"),
    ("ttm_cashflow", "ttm_cashflow"),
)
TICKER_ALIASES = {
    "BAJAJ-AUTO": "BAJAJ-AUTO.NS",
    "M&M": "M&M.NS",
    "TMPV": "TMPV.NS",
    "TMCV": "TMCV.NS",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS yahoo_fundamentals_history (
    symbol TEXT NOT NULL,
    yahoo_ticker TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    status TEXT NOT NULL,
    raw_payload_json TEXT NOT NULL,
    errors_json TEXT NOT NULL,
    PRIMARY KEY(symbol, fetched_at)
);
CREATE INDEX IF NOT EXISTS idx_yahoo_fundamentals_latest
    ON yahoo_fundamentals_history(symbol, fetched_at DESC);
"""

INCOME_ALIASES = {
    "revenue": ("Total Revenue", "Operating Revenue"),
    "ebitda": ("EBITDA", "Normalized EBITDA"),
    "pat": (
        "Net Income Common Stockholders",
        "Net Income From Continuing And Discontinued Operation",
        "Net Income",
    ),
    "eps": ("Diluted EPS", "Basic EPS"),
    "ebit": ("EBIT", "Operating Income"),
}
BALANCE_ALIASES = {
    "equity": ("Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"),
    "debt": ("Total Debt",),
    "cash": ("Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"),
    "capital_employed": ("Invested Capital",),
    "assets": ("Total Assets",),
}
CASHFLOW_ALIASES = {
    "operating_cash_flow": ("Operating Cash Flow",),
    "capex": ("Capital Expenditure",),
}


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def yahoo_ticker_for(symbol: str) -> str:
    symbol = symbol.strip().upper()
    if not symbol:
        raise ValueError("A non-empty NSE symbol is required")
    return TICKER_ALIASES.get(symbol, f"{symbol}.NS")


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, (str, bool, int)):
        return value
    number = _number(value)
    if number is not None:
        return number
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return str(value)


def _period_label(value: Any) -> str:
    try:
        return pd.Timestamp(value).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return str(value)


def _serialize_frame(frame: Any) -> dict[str, Any]:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return {"periods": [], "rows": {}}
    periods = [_period_label(value) for value in frame.columns]
    rows = {
        str(index): [_json_value(value) for value in values]
        for index, values in frame.iterrows()
    }
    return {"periods": periods, "rows": rows}


def _is_rate_limited(error: Exception) -> bool:
    message = str(error).casefold()
    return any(token in message for token in ("too many requests", "rate limit", "429"))


def fetch_symbol(symbol: str, *, delay_seconds: float = DEFAULT_DELAY_SECONDS) -> tuple[str, str, dict[str, Any], dict[str, str]]:
    ticker_symbol = yahoo_ticker_for(symbol)
    ticker = yf.Ticker(ticker_symbol)
    payload: dict[str, Any] = {"info": {}, "statements": {}}
    errors: dict[str, str] = {}
    operations = [("info", "info"), *STATEMENT_ATTRS]
    for index, (key, attribute) in enumerate(operations):
        if index and delay_seconds:
            time.sleep(delay_seconds)
        try:
            value = ticker.get_info() if attribute == "info" else getattr(ticker, attribute)
            if attribute == "info":
                if isinstance(value, dict):
                    payload["info"] = {
                        field: _json_value(value.get(field))
                        for field in INFO_FIELDS
                        if value.get(field) is not None
                    }
            else:
                payload["statements"][key] = _serialize_frame(value)
        except Exception as error:
            errors[key] = f"{type(error).__name__}: {error}"
            if _is_rate_limited(error):
                return ticker_symbol, "rate_limited", payload, errors
    if not payload["info"]:
        errors.setdefault("info", "Yahoo returned no company information")
    for key, statement in payload["statements"].items():
        if not statement.get("periods") or not statement.get("rows"):
            errors.setdefault(key, "Yahoo returned no statement rows")
    statement_count = sum(
        bool(statement.get("periods") and statement.get("rows"))
        for statement in payload["statements"].values()
    )
    has_data = bool(payload["info"]) or statement_count > 0
    status = (
        "available" if has_data and not errors
        else "partial" if has_data
        else "failed"
    )
    return ticker_symbol, status, payload, errors


def _table_exists(db: sqlite3.Connection, name: str) -> bool:
    return bool(db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone())


def _database_symbols(db: sqlite3.Connection) -> list[str]:
    symbols: set[str] = set()
    for table, condition in (
        ("value_stock_universe", "active=1"),
        ("stock_classifications", None),
        ("growth_financials", None),
        ("upstox_fundamentals_history", None),
    ):
        if not _table_exists(db, table):
            continue
        where = f" WHERE {condition}" if condition else ""
        symbols.update(
            str(row[0]).strip().upper()
            for row in db.execute(f"SELECT DISTINCT symbol FROM {table}{where}")
            if row[0] and str(row[0]).strip()
        )
    return sorted(symbols)


def refresh_database(
    db: sqlite3.Connection,
    *,
    symbols: set[str] | None = None,
    max_age_days: int = DEFAULT_CACHE_DAYS,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
    limit: int | None = None,
    force: bool = False,
    progress_every: int = 25,
) -> dict[str, int | bool]:
    if (max_age_days < 0 or delay_seconds < 0 or progress_every < 1
            or (limit is not None and limit < 1)):
        raise ValueError(
            "Cache age and delay must be non-negative; progress interval and limit must be positive"
        )
    ensure_schema(db)
    requested = sorted({item.strip().upper() for item in symbols}) if symbols else _database_symbols(db)
    if not requested:
        raise RuntimeError(
            "No symbols found. Populate the stock universe or pass one or more --symbol values."
        )
    if limit is not None:
        requested = requested[:limit]
    now = datetime.now(timezone.utc)
    success_cutoff = now - timedelta(days=max_age_days)
    failure_cutoff = now - timedelta(hours=6)
    counts: dict[str, int | bool] = {
        "requested": len(requested), "fetched": 0, "cached": 0,
        "available": 0, "partial": 0, "failed": 0, "rate_limited": 0,
        "stopped_early": False,
    }
    for index, symbol in enumerate(requested, 1):
        latest = db.execute(
            "SELECT fetched_at,status FROM yahoo_fundamentals_history "
            "WHERE symbol=? ORDER BY fetched_at DESC LIMIT 1", (symbol,),
        ).fetchone()
        if latest and not force:
            try:
                fetched_at = datetime.fromisoformat(latest[0])
            except ValueError:
                fetched_at = datetime.min.replace(tzinfo=timezone.utc)
            cutoff = failure_cutoff if latest[1] in {"failed", "rate_limited"} else success_cutoff
            if fetched_at.tzinfo is None:
                fetched_at = fetched_at.replace(tzinfo=timezone.utc)
            if fetched_at >= cutoff:
                counts["cached"] = int(counts["cached"]) + 1
                continue
        yahoo_ticker, status, payload, errors = fetch_symbol(symbol, delay_seconds=delay_seconds)
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        db.execute(
            "INSERT INTO yahoo_fundamentals_history"
            "(symbol,yahoo_ticker,fetched_at,status,raw_payload_json,errors_json) "
            "VALUES(?,?,?,?,?,?)",
            (symbol, yahoo_ticker, fetched_at, status,
             json.dumps(payload, sort_keys=True, allow_nan=False),
             json.dumps(errors, sort_keys=True)),
        )
        db.commit()
        counts["fetched"] = int(counts["fetched"]) + 1
        counts[status] = int(counts[status]) + 1
        if errors:
            print(f"Yahoo fundamentals {symbol}: {json.dumps(errors, sort_keys=True)}", flush=True)
        if index % progress_every == 0 or status == "rate_limited":
            print(
                f"Yahoo fundamentals {index}/{len(requested)}: "
                f"{status} for {symbol}; fetched={counts['fetched']}, cached={counts['cached']}",
                flush=True,
            )
        if status == "rate_limited":
            counts["stopped_early"] = True
            break
    return counts


def refresh_file(
    database: Path = DATABASE,
    *,
    symbols: set[str] | None = None,
    max_age_days: int = DEFAULT_CACHE_DAYS,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
    limit: int | None = None,
    force: bool = False,
    progress_every: int = 25,
) -> dict[str, int | bool]:
    with sqlite3.connect(database, timeout=60) as db:
        return refresh_database(
            db, symbols=symbols, max_age_days=max_age_days,
            delay_seconds=delay_seconds, limit=limit, force=force,
            progress_every=progress_every,
        )


def load_latest_payload(db: sqlite3.Connection, symbol: str) -> dict[str, Any] | None:
    if not _table_exists(db, "yahoo_fundamentals_history"):
        return None
    row = db.execute(
        "SELECT yahoo_ticker,fetched_at,status,raw_payload_json,errors_json "
        "FROM yahoo_fundamentals_history WHERE symbol=? "
        "AND status IN ('available','partial','rate_limited') "
        "ORDER BY CASE WHEN status IN ('available','partial') THEN 0 ELSE 1 END,"
        "fetched_at DESC LIMIT 1", (symbol.upper(),),
    ).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(row[3])
        payload["_source"] = {
            "source": "Yahoo Finance via yfinance",
            "ticker": row[0],
            "fetched_at": row[1],
            "status": row[2],
            "errors": json.loads(row[4] or "{}"),
        }
        return payload
    except (TypeError, json.JSONDecodeError):
        return None


def _normalized_name(value: str) -> str:
    return "".join(character.lower() for character in value if character.isalnum())


def _frame_value(
    payload: dict[str, Any],
    frame_name: str,
    aliases: tuple[str, ...],
    period_end: str | None = None,
) -> float | None:
    frame = payload.get("statements", {}).get(frame_name, {})
    periods = frame.get("periods", [])
    rows = frame.get("rows", {})
    normalized_rows = {_normalized_name(name): values for name, values in rows.items()}
    values = next(
        (normalized_rows[_normalized_name(alias)] for alias in aliases
         if _normalized_name(alias) in normalized_rows),
        None,
    )
    if not values:
        return None
    if period_end:
        target = _period_date(period_end)
        for index, period in enumerate(periods):
            if _period_date(period) == target and index < len(values):
                return _number(values[index])
        return None
    return next((_number(value) for value in values if _number(value) is not None), None)


def _period_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _frame_value_at_or_before(
    payload: dict[str, Any],
    frame_name: str,
    aliases: tuple[str, ...],
    as_of: date,
) -> tuple[date, float] | None:
    frame = payload.get("statements", {}).get(frame_name, {})
    periods = frame.get("periods", [])
    rows = frame.get("rows", {})
    normalized_rows = {_normalized_name(name): values for name, values in rows.items()}
    values = next(
        (normalized_rows[_normalized_name(alias)] for alias in aliases
         if _normalized_name(alias) in normalized_rows),
        None,
    )
    if not values:
        return None
    observations = []
    for index, period in enumerate(periods):
        period_date = _period_date(period)
        value = _number(values[index]) if index < len(values) else None
        if period_date and value is not None and period_date <= as_of:
            observations.append((period_date, value))
    return max(observations, default=None, key=lambda row: row[0])


def _to_crore(value: Any, currency: str | None) -> float | None:
    number = _number(value)
    if number is None or str(currency or "").upper() != "INR":
        return None
    return number / 10_000_000


def _period_average(
    payload: dict[str, Any],
    frame_name: str,
    aliases: tuple[str, ...],
    period_end: str | None,
    period_start: str | None,
) -> float | None:
    end = _period_date(period_end)
    start = _period_date(period_start)
    if not end or not start:
        return None
    opening = _frame_value_at_or_before(payload, frame_name, aliases, start)
    closing = _frame_value_at_or_before(payload, frame_name, aliases, end)
    if not opening or not closing:
        return None
    return average_equity(opening[1], closing[1])


def _period_sum_average(
    payload: dict[str, Any],
    frame_name: str,
    first_aliases: tuple[str, ...],
    second_aliases: tuple[str, ...],
    period_end: str | None,
    period_start: str | None,
) -> float | None:
    end = _period_date(period_end)
    start = _period_date(period_start)
    if not end or not start:
        return None
    opening_first = _frame_value_at_or_before(payload, frame_name, first_aliases, start)
    opening_second = _frame_value_at_or_before(payload, frame_name, second_aliases, start)
    closing_first = _frame_value_at_or_before(payload, frame_name, first_aliases, end)
    closing_second = _frame_value_at_or_before(payload, frame_name, second_aliases, end)
    if not all((opening_first, opening_second, closing_first, closing_second)):
        return None
    opening = opening_first[1] + opening_second[1]
    closing = closing_first[1] + closing_second[1]
    return (opening + closing) / 2


def _ttm_period(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    frame = payload.get("statements", {}).get("ttm_income", {})
    end = frame.get("periods", [None])[0] if frame.get("periods") else None
    end_date = _period_date(end)
    start = (end_date - timedelta(days=365)).isoformat() if end_date else None
    return end, start


def value_candidates(payload: dict[str, Any], market_price: float | None) -> dict[str, Any]:
    info = payload.get("info", {})
    currency = info.get("financialCurrency") or info.get("currency")
    period_end, period_start = _ttm_period(payload)
    net_income = _to_crore(
        _frame_value(payload, "ttm_income", INCOME_ALIASES["pat"]), currency
    )
    ebitda = _to_crore(
        _frame_value(payload, "ttm_income", INCOME_ALIASES["ebitda"]), currency
    )
    ebit = _to_crore(
        _frame_value(payload, "ttm_income", INCOME_ALIASES["ebit"]), currency
    )
    operating_cash = _to_crore(
        _frame_value(payload, "ttm_cashflow", CASHFLOW_ALIASES["operating_cash_flow"]), currency
    )
    if operating_cash is None:
        operating_cash = _to_crore(info.get("operatingCashflow"), currency)
    capex_value = _to_crore(
        _frame_value(payload, "ttm_cashflow", CASHFLOW_ALIASES["capex"]), currency
    )
    capex = abs(capex_value) if capex_value is not None else None
    equity_value = _frame_value_at_or_before(
        payload, "quarterly_balance", BALANCE_ALIASES["equity"], _period_date(period_end) or date.min
    )
    debt_value = _frame_value_at_or_before(
        payload, "quarterly_balance", BALANCE_ALIASES["debt"], _period_date(period_end) or date.min
    )
    cash_value = _frame_value_at_or_before(
        payload, "quarterly_balance", BALANCE_ALIASES["cash"], _period_date(period_end) or date.min
    )
    equity = _to_crore(equity_value[1] if equity_value else None, currency)
    debt = _to_crore(debt_value[1] if debt_value else info.get("totalDebt"), currency)
    cash = _to_crore(cash_value[1] if cash_value else info.get("totalCash"), currency)
    shares = _number(info.get("sharesOutstanding"))
    price = _number(market_price) or _number(info.get("currentPrice")) or _number(info.get("regularMarketPrice"))
    market_cap = (
        price * shares / 10_000_000 if price is not None and shares is not None
        else _to_crore(info.get("marketCap"), currency)
    )
    enterprise_value = (
        market_cap + debt - cash
        if market_cap is not None and debt is not None and cash is not None else None
    )
    average_equity_value = _period_average(
        payload, "quarterly_balance", BALANCE_ALIASES["equity"], period_end, period_start
    )
    average_capital = _period_average(
        payload, "quarterly_balance", BALANCE_ALIASES["capital_employed"], period_end, period_start
    )
    if average_capital is None:
        average_capital = _period_sum_average(
            payload, "quarterly_balance", BALANCE_ALIASES["equity"],
            BALANCE_ALIASES["debt"], period_end, period_start,
        )
    average_equity_crore = _to_crore(average_equity_value, currency)
    average_capital_crore = _to_crore(average_capital, currency)
    average_assets_crore = _to_crore(
        _period_average(
            payload, "quarterly_balance", BALANCE_ALIASES["assets"],
            period_end, period_start,
        ),
        currency,
    )
    fcf = operating_cash - capex if operating_cash is not None and capex is not None else None
    if fcf is None:
        fcf = _to_crore(info.get("freeCashflow"), currency)
    yahoo_roe = _number(info.get("returnOnEquity"))
    yahoo_roa = _number(info.get("returnOnAssets"))
    yahoo_de = _number(info.get("debtToEquity"))
    info_roe = yahoo_roe * 100 if yahoo_roe is not None else None
    info_roa = yahoo_roa * 100 if yahoo_roa is not None else None
    info_de = yahoo_de / 100 if yahoo_de is not None else None
    metrics = {
        "pe": (
            calculate_ratio(market_cap, net_income)
            if market_cap is not None and net_income not in {None, 0}
            else _number(info.get("trailingPE"))
        ),
        "pb": (
            calculate_ratio(market_cap, equity)
            if market_cap is not None and equity not in {None, 0}
            else _number(info.get("priceToBook"))
        ),
        "ev_ebitda": calculate_ratio(enterprise_value, ebitda)
        if enterprise_value is not None and ebitda not in {None, 0}
        else _number(info.get("enterpriseToEbitda")),
        "fcf_yield": calculate_ratio(fcf, market_cap, multiplier=100, positive_denominator=True),
        "ocf_ev_yield": calculate_ratio(operating_cash, enterprise_value, multiplier=100),
        "roe": calculate_roe(net_income, average_equity_crore)
        if net_income is not None and average_equity_crore is not None else info_roe,
        "roce": calculate_roce(ebit, average_capital_crore),
        "roa": calculate_ratio(net_income, average_assets_crore, multiplier=100)
        if net_income is not None and average_assets_crore is not None else info_roa,
        "debt_equity": calculate_debt_equity(debt, equity) if debt is not None else info_de,
        "earnings_growth": (
            _number(info.get("earningsGrowth")) * 100
            if _number(info.get("earningsGrowth")) is not None else None
        ),
    }
    return {
        "metrics": metrics,
        "metric_formulas": {
            "pe": "Yahoo market capitalization / Yahoo TTM net income; Yahoo trailingPE fallback",
            "pb": "Yahoo market capitalization / latest Yahoo equity; Yahoo priceToBook fallback",
            "ev_ebitda": "Yahoo enterprise value / Yahoo TTM EBITDA; Yahoo enterpriseToEbitda fallback",
            "fcf_yield": "Yahoo statement-derived or reported free cash flow / market capitalization * 100",
            "ocf_ev_yield": "Yahoo TTM operating cash flow / Yahoo enterprise value * 100",
            "roe": "Yahoo TTM net income / average Yahoo opening and closing equity * 100",
            "roce": "Yahoo TTM EBIT / average Yahoo invested capital * 100",
            "debt_equity": "Yahoo latest total debt / Yahoo latest total equity",
            "roa": "Yahoo TTM net income / average Yahoo opening and closing assets * 100",
            "earnings_growth": "Yahoo-reported earningsGrowth fraction * 100",
        },
        "period_end": period_end,
        "period_start": period_start,
        "balance_period_end": (
            max(
                (value[0] for value in (equity_value, debt_value, cash_value) if value),
                default=None,
            ).isoformat()
            if any((equity_value, debt_value, cash_value)) else None
        ),
        "currency": currency,
        "market_price": price,
        "market_cap": market_cap,
        "shares_outstanding": shares,
        "total_debt": debt,
        "total_equity": equity,
        "cash_and_equivalents": cash,
        "net_income": net_income,
        "ebitda": ebitda,
        "ebit": ebit,
        "operating_cash_flow": operating_cash,
        "capex": capex,
        "free_cash_flow": fcf,
        "enterprise_value": enterprise_value,
        "source": payload.get("_source", {}),
    }


def growth_rows(payload: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    income = payload.get("statements", {}).get("annual_income", {})
    periods = income.get("periods", [])
    currency = payload.get("info", {}).get("financialCurrency") or payload.get("info", {}).get("currency")
    rows: list[dict[str, Any]] = []
    parsed_periods = sorted(
        (parsed, period) for period in periods
        if (parsed := _period_date(period)) is not None and parsed.month == 3
    )
    for period_date, period_label in parsed_periods:
        period_end = period_date.isoformat()
        previous_date = period_date.replace(year=period_date.year - 1)
        revenue = _to_crore(
            _frame_value(payload, "annual_income", INCOME_ALIASES["revenue"], period_label), currency
        )
        ebitda = _to_crore(
            _frame_value(payload, "annual_income", INCOME_ALIASES["ebitda"], period_label), currency
        )
        pat = _to_crore(
            _frame_value(payload, "annual_income", INCOME_ALIASES["pat"], period_label), currency
        )
        eps = _frame_value(payload, "annual_income", INCOME_ALIASES["eps"], period_label)
        operating_cash = _to_crore(
            _frame_value(payload, "annual_cashflow", CASHFLOW_ALIASES["operating_cash_flow"], period_label),
            currency,
        )
        ebit = _to_crore(
            _frame_value(payload, "annual_income", INCOME_ALIASES["ebit"], period_label), currency
        )
        equity_current = _frame_value(
            payload, "annual_balance", BALANCE_ALIASES["equity"], period_end
        )
        equity_previous = _frame_value(
            payload, "annual_balance", BALANCE_ALIASES["equity"], previous_date.isoformat()
        )
        average_equity_value = (
            average_equity(
                _to_crore(equity_previous, currency),
                _to_crore(equity_current, currency),
            )
            if equity_previous is not None and equity_current is not None else None
        )
        capital_current = _frame_value(
            payload, "annual_balance", BALANCE_ALIASES["capital_employed"], period_end
        )
        capital_previous = _frame_value(
            payload, "annual_balance", BALANCE_ALIASES["capital_employed"], previous_date.isoformat()
        )
        average_capital = (
            average_equity(
                _to_crore(capital_previous, currency),
                _to_crore(capital_current, currency),
            )
            if capital_previous is not None and capital_current is not None else None
        )
        if average_capital is None:
            debt_current = _frame_value(
                payload, "annual_balance", BALANCE_ALIASES["debt"], period_end
            )
            debt_previous = _frame_value(
                payload, "annual_balance", BALANCE_ALIASES["debt"], previous_date.isoformat()
            )
            if all(value is not None for value in (debt_current, debt_previous, equity_current, equity_previous)):
                capital_parts = [
                    _to_crore(value, currency)
                    for value in (debt_current, debt_previous, equity_current, equity_previous)
                ]
                if all(value is not None for value in capital_parts):
                    average_capital = sum(capital_parts) / 2
        total_debt = _frame_value(
            payload, "annual_balance", BALANCE_ALIASES["debt"], period_end
        )
        total_equity = _frame_value(
            payload, "annual_balance", BALANCE_ALIASES["equity"], period_end
        )
        audit = {
            "yahoo": {
                "ticker": payload.get("_source", {}).get("ticker"),
                "fetched_at": payload.get("_source", {}).get("fetched_at"),
                "period_end": period_end,
                "currency": currency,
                "statement_basis": "unspecified",
            }
        }
        rows.append({
            "symbol": symbol,
            "financial_year": str(period_date.year),
            "period_end": period_end,
            "revenue": revenue,
            "ebitda": ebitda,
            "pat": pat,
            "eps": eps,
            "operating_cash_flow": operating_cash,
            "roe": calculate_roe(pat, average_equity_value) if pat is not None else None,
            "roce": calculate_roce(ebit, average_capital) if ebit is not None else None,
            "operating_margin": calculate_ratio(ebit, revenue, multiplier=100)
            if ebit is not None and revenue else None,
            "total_debt": _to_crore(total_debt, currency),
            "total_equity": _to_crore(total_equity, currency),
            "source": "Yahoo Finance annual statements",
            "statement_basis": "yahoo-unspecified",
            "source_snapshot_date": payload.get("_source", {}).get("fetched_at", "")[:10],
            "raw_observation_json": json.dumps(audit, sort_keys=True),
        })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--symbol", action="append", dest="symbols",
                        help="Refresh one or more NSE symbols; may be repeated")
    parser.add_argument("--limit", type=int, help="Limit the ordered symbol list")
    parser.add_argument("--max-age-days", type=int, default=DEFAULT_CACHE_DAYS)
    parser.add_argument("--delay-seconds", type=float, default=DEFAULT_DELAY_SECONDS,
                        help="Serial pause between Yahoo fundamentals endpoints")
    parser.add_argument("--force", action="store_true", help="Ignore cached snapshots")
    parser.add_argument("--progress-every", type=int, default=25)
    args = parser.parse_args()
    result = refresh_file(
        args.database,
        symbols=set(args.symbols) if args.symbols else None,
        max_age_days=args.max_age_days,
        delay_seconds=args.delay_seconds,
        limit=args.limit,
        force=args.force,
        progress_every=args.progress_every,
    )
    print(json.dumps(result, sort_keys=True))
    if result["stopped_early"]:
        raise SystemExit(2)
    if result["requested"] and result["failed"] == result["fetched"] and not result["cached"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
