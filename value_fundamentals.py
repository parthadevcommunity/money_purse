#!/usr/bin/env python3
"""Persist normalized filings, calculate Value ratios, and cross-check Upstox.

This layer deliberately keeps Value data in Value-specific SQLite tables. It
does not write to Momentum tables or the public Pages export.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sqlite3
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
INDIA_TZ = ZoneInfo("Asia/Kolkata")
DATABASE = ROOT / "nse_stock_prices.sqlite3"
INPUT_CSV = ROOT / "data" / "value_fundamentals_normalized.csv"
OUTPUT_CSV = ROOT / "NSE_Value_Ranking.csv"
UPSTOX_BASE = "https://api.upstox.com/v2/fundamentals"
WEIGHTS = {
    "PE": 15, "PB": 10, "EV_EBITDA": 15, "FCF_YIELD": 15,
    "OCF_EV_YIELD": 10, "ROE": 10, "ROCE": 10, "DEBT_EQUITY": 10,
    "EARNINGS_GROWTH": 5,
}
LOWER_BETTER = {"PE", "PB", "EV_EBITDA", "DEBT_EQUITY"}
MAX_FILING_AGE_DAYS = 180
INPUT_FIELDS = {
    "SYMBOL", "SECTOR", "ISIN", "PERIOD_END", "FILING_DATE", "SOURCE_URL",
    "SHARES", "TTM_NET_INCOME", "TTM_EBITDA", "TTM_CFO", "TTM_CAPEX",
    "TOTAL_EQUITY", "AVG_EQUITY", "TOTAL_DEBT", "CASH", "TTM_EBIT",
    "CAPITAL_EMPLOYED", "PREVIOUS_TTM_NET_INCOME",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS value_stock_universe (
    symbol TEXT PRIMARY KEY, isin TEXT, company TEXT, sector TEXT,
    active INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS value_financials (
    financial_id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL, sector TEXT NOT NULL, period_end TEXT NOT NULL, filing_date TEXT NOT NULL,
    statement_basis TEXT NOT NULL DEFAULT 'consolidated', source_url TEXT NOT NULL,
    shares REAL, ttm_net_income REAL, ttm_ebitda REAL, ttm_cfo REAL,
    ttm_capex REAL, total_equity REAL, avg_equity REAL, total_debt REAL,
    cash REAL, ttm_ebit REAL, capital_employed REAL,
    previous_ttm_net_income REAL, raw_json TEXT NOT NULL,
    UNIQUE(symbol, period_end, filing_date, statement_basis, source_url)
);
CREATE INDEX IF NOT EXISTS idx_value_financials_symbol_filing
    ON value_financials(symbol, filing_date DESC, period_end DESC);
CREATE TABLE IF NOT EXISTS value_metric_snapshots (
    snapshot_date TEXT NOT NULL, symbol TEXT NOT NULL, sector TEXT, isin TEXT,
    period_end TEXT NOT NULL, filing_date TEXT NOT NULL, source_url TEXT NOT NULL,
    price REAL, shares REAL, market_cap REAL, enterprise_value REAL,
    pe REAL, pb REAL, ev_ebitda REAL, fcf_yield REAL, ocf_ev_yield REAL,
    roe REAL, roce REAL, debt_equity REAL, earnings_growth REAL,
    metrics_json TEXT NOT NULL,
    PRIMARY KEY(snapshot_date, symbol)
);
CREATE TABLE IF NOT EXISTS value_factor_scores (
    snapshot_date TEXT NOT NULL, symbol TEXT NOT NULL, sector TEXT,
    value_score REAL, value_rank INTEGER, data_coverage REAL NOT NULL,
    score_status TEXT NOT NULL, metrics_json TEXT NOT NULL,
    PRIMARY KEY(snapshot_date, symbol)
);
CREATE INDEX IF NOT EXISTS idx_value_factor_scores_rank
    ON value_factor_scores(snapshot_date, value_rank);
CREATE TABLE IF NOT EXISTS value_upstox_checks (
    checked_at TEXT NOT NULL, symbol TEXT NOT NULL, isin TEXT NOT NULL,
    metric TEXT NOT NULL, filing_value REAL, upstox_value REAL,
    difference_pct REAL, status TEXT NOT NULL, payload_json TEXT NOT NULL,
    PRIMARY KEY(checked_at, symbol, metric)
);
"""

RAW_COLUMNS = {
    "SHARES": "shares", "TTM_NET_INCOME": "ttm_net_income",
    "TTM_EBITDA": "ttm_ebitda", "TTM_CFO": "ttm_cfo",
    "TTM_CAPEX": "ttm_capex", "TOTAL_EQUITY": "total_equity",
    "AVG_EQUITY": "avg_equity", "TOTAL_DEBT": "total_debt", "CASH": "cash",
    "TTM_EBIT": "ttm_ebit", "CAPITAL_EMPLOYED": "capital_employed",
    "PREVIOUS_TTM_NET_INCOME": "previous_ttm_net_income",
}
RATIO_MAP = {
    "P/E": "PE", "PE": "PE", "P/B": "PB", "PB": "PB",
    "EV/EBITDA": "EV_EBITDA", "ROE": "ROE", "ROCE": "ROCE",
}


def load_local_env() -> None:
    """Load simple KEY=VALUE entries without logging or overriding env values."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        if key.strip() and not os.environ.get(key.strip(), "").strip():
            os.environ[key.strip()] = value


def number(value: Any) -> float | None:
    if value is None or str(value).strip().upper() in {"", "-", "NA", "N/A", "NULL"}:
        return None
    try:
        result = float(str(value).strip().replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def import_financials(db: sqlite3.Connection, path: Path) -> int:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = {str(name).strip().upper() for name in (reader.fieldnames or [])}
        missing = INPUT_FIELDS - columns
        if missing:
            raise ValueError(f"Missing normalized filing columns: {', '.join(sorted(missing))}")
        inserted = 0
        imported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for source_row in reader:
            row = {str(key).strip().upper(): value for key, value in source_row.items()}
            symbol = str(row["SYMBOL"]).strip().upper()
            if not symbol:
                continue
            filing_date = str(row["FILING_DATE"]).strip()
            period_end = str(row["PERIOD_END"]).strip()
            source_url = str(row["SOURCE_URL"]).strip()
            if not filing_date or not period_end or not source_url:
                raise ValueError(f"{symbol}: PERIOD_END, FILING_DATE and SOURCE_URL are required")
            try:
                date.fromisoformat(filing_date)
                date.fromisoformat(period_end)
            except ValueError as error:
                raise ValueError(f"{symbol}: PERIOD_END and FILING_DATE must use YYYY-MM-DD") from error
            statement_basis = str(row.get("STATEMENT_BASIS") or "consolidated").strip().lower()
            if statement_basis not in {"consolidated", "standalone"}:
                raise ValueError(f"{symbol}: STATEMENT_BASIS must be consolidated or standalone")
            sector = str(row.get("SECTOR") or "").strip()
            if not sector:
                raise ValueError(f"{symbol}: SECTOR is required for sector-relative scoring")
            payload = json.dumps(row, ensure_ascii=False, sort_keys=True)
            db.execute(
                "INSERT INTO value_stock_universe(symbol,isin,sector,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(symbol) DO UPDATE SET isin=excluded.isin,sector=excluded.sector,updated_at=excluded.updated_at",
                (symbol, str(row.get("ISIN") or "").strip() or None,
                 str(row.get("SECTOR") or "").strip() or None, imported_at),
            )
            fields = [RAW_COLUMNS[name] for name in RAW_COLUMNS]
            values = [number(row.get(name)) for name in RAW_COLUMNS]
            db.execute(
                "INSERT INTO value_financials(symbol,sector,period_end,filing_date,statement_basis,source_url,"
                + ",".join(fields) + ",raw_json) VALUES(" + ",".join("?" for _ in range(6 + len(fields) + 1)) + ") "
                "ON CONFLICT(symbol,period_end,filing_date,statement_basis,source_url) DO NOTHING",
                (symbol, sector, period_end, filing_date, statement_basis, source_url, *values, payload),
            )
            inserted += 1
    return inserted


def ratio(numerator: float | None, denominator: float | None, *, pct: bool = False,
          positive_denominator: bool = True) -> float | None:
    if numerator is None or denominator is None:
        return None
    if (positive_denominator and denominator <= 0) or (not positive_denominator and denominator == 0):
        return None
    result = numerator / denominator * (100 if pct else 1)
    return result if math.isfinite(result) else None


def calculate_snapshot(db: sqlite3.Connection, as_of: str) -> list[dict[str, Any]]:
    db.row_factory = sqlite3.Row
    rows = db.execute("""
        WITH eligible_filings AS (
            SELECT f.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY f.symbol
                       ORDER BY f.filing_date DESC, f.period_end DESC,
                                CASE WHEN f.statement_basis='consolidated' THEN 0 ELSE 1 END
                   ) AS filing_order
            FROM value_financials f
            WHERE f.filing_date < ?
        )
        SELECT f.*, u.isin,
               (SELECT p.close FROM daily_prices p
                WHERE p.symbol=f.symbol AND p.trade_date<=?
                ORDER BY p.trade_date DESC LIMIT 1) AS price
        FROM eligible_filings f
        LEFT JOIN value_stock_universe u ON u.symbol=f.symbol
        WHERE f.filing_order=1
        ORDER BY f.symbol
    """, (as_of, as_of)).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        values = dict(row)
        price, shares = number(values.get("price")), number(values.get("shares"))
        market_cap = ratio(price * shares if price is not None and shares is not None else None, 10_000_000)
        debt, cash = number(values.get("total_debt")), number(values.get("cash"))
        enterprise_value = (market_cap + debt - cash) if market_cap is not None and debt is not None and cash is not None else None
        net_income = number(values.get("ttm_net_income"))
        previous_income = number(values.get("previous_ttm_net_income"))
        fcf = (number(values.get("ttm_cfo")) - number(values.get("ttm_capex"))) \
            if number(values.get("ttm_cfo")) is not None and number(values.get("ttm_capex")) is not None else None
        metrics = {
            "PE": ratio(market_cap, net_income),
            "PB": ratio(market_cap, number(values.get("total_equity"))),
            "EV_EBITDA": ratio(enterprise_value, number(values.get("ttm_ebitda"))),
            "FCF_YIELD": ratio(fcf, market_cap, pct=True),
            "OCF_EV_YIELD": ratio(number(values.get("ttm_cfo")), enterprise_value, pct=True),
            "ROE": ratio(net_income, number(values.get("avg_equity")), pct=True),
            "ROCE": ratio(number(values.get("ttm_ebit")), number(values.get("capital_employed")), pct=True),
            "DEBT_EQUITY": ratio(debt, number(values.get("total_equity"))),
            "EARNINGS_GROWTH": ratio(net_income - previous_income if net_income is not None and previous_income is not None else None,
                                      abs(previous_income) if previous_income is not None and previous_income > 0 else None, pct=True),
        }
        # An enterprise value <= 0 and conventional valuation multiples are invalid.
        for metric in ("PE", "PB", "EV_EBITDA"):
            if metrics[metric] is not None and metrics[metric] <= 0:
                metrics[metric] = None
        record = {
            "snapshot_date": as_of, "symbol": values["symbol"], "sector": values.get("sector"),
            "isin": values.get("isin"), "period_end": values["period_end"],
            "filing_date": values["filing_date"], "source_url": values["source_url"],
            "price": price, "shares": shares, "market_cap": market_cap,
            "enterprise_value": enterprise_value, **{key.lower(): val for key, val in metrics.items()},
            "metrics": metrics,
        }
        db.execute("""
            INSERT INTO value_metric_snapshots(snapshot_date,symbol,sector,isin,period_end,filing_date,source_url,
                price,shares,market_cap,enterprise_value,pe,pb,ev_ebitda,fcf_yield,ocf_ev_yield,roe,roce,
                debt_equity,earnings_growth,metrics_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
                sector=excluded.sector,isin=excluded.isin,period_end=excluded.period_end,
                filing_date=excluded.filing_date,source_url=excluded.source_url,price=excluded.price,
                shares=excluded.shares,market_cap=excluded.market_cap,enterprise_value=excluded.enterprise_value,
                pe=excluded.pe,pb=excluded.pb,ev_ebitda=excluded.ev_ebitda,fcf_yield=excluded.fcf_yield,
                ocf_ev_yield=excluded.ocf_ev_yield,roe=excluded.roe,roce=excluded.roce,
                debt_equity=excluded.debt_equity,earnings_growth=excluded.earnings_growth,
                metrics_json=excluded.metrics_json
        """, (as_of, record["symbol"], record["sector"], record["isin"], record["period_end"],
              record["filing_date"], record["source_url"], price, shares, market_cap, enterprise_value,
              *(metrics[key] for key in ("PE", "PB", "EV_EBITDA", "FCF_YIELD", "OCF_EV_YIELD", "ROE", "ROCE", "DEBT_EQUITY", "EARNINGS_GROWTH")),
              json.dumps(metrics, allow_nan=False)))
        result.append(record)
    return result


def percentile(value: float, peers: list[float], lower_better: bool) -> float:
    if len(peers) < 2:
        score = 50.0
    else:
        less = sum(peer < value for peer in peers)
        equal = sum(peer == value for peer in peers)
        score = 100 * (less + (equal - 1) / 2) / (len(peers) - 1)
    return 100 - score if lower_better else score


def score_snapshot(db: sqlite3.Connection, records: list[dict[str, Any]], as_of: str,
                   minimum_coverage: float = 80) -> list[dict[str, Any]]:
    # Banks and diversified financial firms need a separate metric model.
    eligible = [r for r in records if r["sector"] and "financial" not in r["sector"].lower() and "bank" not in r["sector"].lower()]
    peers: dict[tuple[str, str], list[float]] = {}
    for row in eligible:
        for name in WEIGHTS:
            value = row["metrics"].get(name)
            if value is not None:
                peers.setdefault((row["sector"], name), []).append(float(value))
    scored: list[dict[str, Any]] = []
    for row in eligible:
        points = coverage = 0.0
        for name, weight in WEIGHTS.items():
            value = row["metrics"].get(name)
            group = peers.get((row["sector"], name), [])
            if value is None or not group:
                continue
            points += percentile(float(value), group, name in LOWER_BETTER) * weight
            coverage += weight
        score = round(points / coverage, 2) if coverage else None
        filing_age = (date.fromisoformat(as_of) - date.fromisoformat(row["filing_date"])).days
        status = "Stale" if filing_age > MAX_FILING_AGE_DAYS else (
            "Ready" if coverage >= minimum_coverage else "Incomplete"
        )
        scored.append({**row, "value_score": score, "value_rank": None,
                       "data_coverage": coverage, "score_status": status})
    ranked = sorted((r for r in scored if r["score_status"] == "Ready"),
                    key=lambda r: (-float(r["value_score"]), r["symbol"]))
    ranks = {row["symbol"]: index for index, row in enumerate(ranked, 1)}
    for row in scored:
        row["value_rank"] = ranks.get(row["symbol"])
        db.execute("""
            INSERT INTO value_factor_scores(snapshot_date,symbol,sector,value_score,value_rank,data_coverage,score_status,metrics_json)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
            sector=excluded.sector,value_score=excluded.value_score,value_rank=excluded.value_rank,
            data_coverage=excluded.data_coverage,score_status=excluded.score_status,metrics_json=excluded.metrics_json
        """, (as_of, row["symbol"], row["sector"], row["value_score"], row["value_rank"],
              row["data_coverage"], row["score_status"], json.dumps(row["metrics"], allow_nan=False)))
    return sorted(scored, key=lambda r: (r["value_rank"] is None, r["value_rank"] or 0, r["symbol"]))


def upstox_check(db: sqlite3.Connection, records: list[dict[str, Any]], tolerance_pct: float = 10.0,
                 delay_seconds: float = 0.1) -> tuple[int, int]:
    load_local_env()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Set UPSTOX_ACCESS_TOKEN in the local .env file")
    session = requests.Session()
    session.headers.update({"Accept": "application/json", "Authorization": f"Bearer {token}"})
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = mismatches = 0
    for row in records:
        isin = row.get("isin")
        if not isin:
            continue
        response = session.get(f"{UPSTOX_BASE}/{isin}/key-ratios", timeout=25)
        response.raise_for_status()
        payload = response.json()
        ratios = payload.get("data") or []
        if isinstance(ratios, dict):
            ratios = ratios.get("ratios", ratios)
        mapped: dict[str, float] = {}
        for item in ratios if isinstance(ratios, list) else []:
            metric = RATIO_MAP.get(str(item.get("name", "")).strip().upper()) or RATIO_MAP.get(str(item.get("name", "")).strip())
            if metric:
                value = number(item.get("company_value"))
                if value is not None:
                    mapped[metric] = value
        for metric, up_value in mapped.items():
            our_value = row["metrics"].get(metric)
            difference = (abs(float(our_value) - up_value) / max(abs(up_value), 1e-9) * 100
                          if our_value is not None else None)
            status = "match" if difference is not None and difference <= tolerance_pct else "review"
            mismatches += int(status == "review")
            db.execute("""
                INSERT OR REPLACE INTO value_upstox_checks
                (checked_at,symbol,isin,metric,filing_value,upstox_value,difference_pct,status,payload_json)
                VALUES(?,?,?,?,?,?,?,?,?)
            """, (checked_at, row["symbol"], isin, metric, our_value, up_value, difference,
                  status, json.dumps(item, allow_nan=False)))
            count += 1
        if delay_seconds:
            time.sleep(delay_seconds)
    return count, mismatches


def export_csv(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["value_rank", "symbol", "sector", "value_score", "data_coverage", "score_status",
              "period_end", "filing_date", "price", *[key.lower() for key in WEIGHTS]]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            exported = dict(row)
            exported.update({key.lower(): value for key, value in row["metrics"].items()})
            writer.writerow(exported)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import-csv", type=Path, help="Import standardized official filing data")
    today_india = datetime.now(INDIA_TZ).date()
    parser.add_argument("--as-of", default=today_india.isoformat())
    parser.add_argument("--verify-upstox", action="store_true", help="Cross-check supported ratios via Upstox")
    parser.add_argument("--output", type=Path, default=OUTPUT_CSV)
    parser.add_argument("--min-coverage", type=float, default=80)
    args = parser.parse_args()
    if args.verify_upstox and args.as_of != today_india.isoformat():
        raise SystemExit("Upstox provides current ratios; cross-check only the current India date.")
    with sqlite3.connect(DATABASE, timeout=30) as db:
        ensure_schema(db)
        if args.import_csv:
            imported = import_financials(db, args.import_csv)
            print(f"Imported {imported} normalized financial filing row(s).")
        records = calculate_snapshot(db, args.as_of)
        if not records:
            raise SystemExit("No eligible filings are stored. Import official filings before scoring.")
        ranked = score_snapshot(db, records, args.as_of, args.min_coverage)
        db.commit()
        if args.verify_upstox:
            try:
                checks, mismatches = upstox_check(db, records)
                db.commit()
                print(f"Upstox checks saved: {checks}; flagged for review: {mismatches}.")
            except Exception as error:
                print(f"Upstox cross-check did not complete ({type(error).__name__}); Value calculation was saved.")
    export_csv(ranked, args.output)
    print(f"Saved {len(ranked)} Value rows to SQLite and {args.output}.")


if __name__ == "__main__":
    main()
