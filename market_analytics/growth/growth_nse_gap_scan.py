#!/usr/bin/env python3
"""Audit Growth metric gaps against NSE filings already staged in SQLite.

This scanner is read-only and makes no network requests. It writes a CSV with
one row per company/metric gap and a text log with a concise summary.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import json
import logging
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
REPORTS = ROOT / "reports"

LINE_GROUPS = {
    "revenue_growth": ("revenue from operations",),
    "ebitda_growth": ("revenue from operations", "total expenses", "finance costs",
                      "depreciation, depletion and amortisation expense"),
    "pat_growth": ("total profit (loss) for period", "total profit or loss for the period",
                   "net profit loss for the period from continuing operations"),
    "eps_growth": ("earnings per share - basic", "earnings per share - diluted",
                   "basic earnings per share", "diluted earnings per share",
                   "basic earnings (loss) per share from continuing",
                   "diluted earnings (loss) per share from continuing"),
    "ocf_growth": ("net cash flows from (used in) operating activities",
                   "cash flow from operations"),
    "roe": ("total profit (loss) for period", "total equity"),
    "roce": ("revenue from operations", "total expenses", "finance costs",
             "depreciation, depletion and amortisation expense", "total equity"),
    "margin_improvement": ("revenue from operations", "total expenses", "finance costs",
                           "depreciation, depletion and amortisation expense"),
    "debt_equity": ("borrowings, current", "borrowings, non-current", "total equity",
                    "total borrowings", "short term borrowings", "long term borrowings"),
}


def _json(value: Any, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, json.JSONDecodeError):
        return fallback


class _Tee:
    """Write importer progress to both the terminal and the audit log."""
    def __init__(self, *streams):
        self.streams = streams

    def write(self, value: str) -> int:
        for stream in self.streams:
            stream.write(value)
            stream.flush()
        return len(value)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()


def _basis(value: str | None) -> str:
    return "consolidated" if "consolidated" in str(value or "").casefold() else "standalone"


def _line_map(rows: list[dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    for row in rows:
        label = str(row.get("label", "")).strip().casefold()
        if label:
            result.setdefault(label, []).append(row)
    return result


def _nse_evidence(db: sqlite3.Connection, symbol: str, basis: str, metric: str) -> dict[str, Any]:
    filings = db.execute("""SELECT period_end,filing_date,source_url,source_scale,rows_json,
        candidates_json,validation_status,extraction_confidence,consolidation
        FROM value_rendered_filing_imports
        WHERE symbol=? AND status='PARSED' ORDER BY filing_date DESC""", (symbol,)).fetchall()
    target_labels = LINE_GROUPS[metric]
    matches = []
    for filing in filings:
        if _basis(filing["consolidation"]) != basis:
            continue
        rows = _json(filing["rows_json"], [])
        line_map = _line_map(rows)
        found = []
        for target in target_labels:
            for label in line_map:
                if target in label:
                    found.append((target, label, line_map[label][0].get("raw_values", [])))
                    break
        candidates = _json(filing["candidates_json"], {})
        facts = candidates.get("fact_validation", {})
        if metric == "ocf_growth" and facts.get("operating_cash_flow", {}).get("status") == "AVAILABLE":
            found.append(("operating_cash_flow", facts["operating_cash_flow"].get("label", ""),
                          [facts["operating_cash_flow"].get("raw_value")]))
        if metric == "debt_equity":
            for key in ("debt_direct", "debt_current", "debt_noncurrent", "total_equity"):
                fact = facts.get(key, {})
                if fact.get("status") == "AVAILABLE":
                    found.append((key, fact.get("label", ""), [fact.get("raw_value")]))
        if found:
            matches.append({"period_end": filing["period_end"], "filing_date": filing["filing_date"],
                "url": filing["source_url"], "scale": filing["source_scale"],
                "validation": filing["validation_status"], "confidence": filing["extraction_confidence"],
                "basis": filing["consolidation"], "found": found, "found_labels": sorted({x[1] for x in found if x[1]})})
    return {"filing_count": len(filings), "evidence": matches}


def scan(database: Path, symbol: str | None = None) -> tuple[list[dict], dict]:
    db = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        latest = db.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
        if not latest:
            raise RuntimeError("No Growth scores found. Run growth_ranking.py first.")
        sql = "SELECT symbol,company_name,sector,statement_basis,data_coverage,audit_json FROM growth_scores WHERE snapshot_date=?"
        params: list[Any] = [latest]
        if symbol:
            sql += " AND symbol=?"; params.append(symbol.upper())
        records = db.execute(sql + " ORDER BY symbol", params).fetchall()
        if symbol and not records:
            raise RuntimeError(f"No Growth score found for {symbol.upper()} at {latest}.")
        gaps = []
        totals: dict[str, int] = {metric: 0 for metric in LINE_GROUPS}
        evidence_cache = {}
        for record in records:
            audit = _json(record["audit_json"], {})
            metric_values = audit.get("metric_scores", {})
            # The score audit stores scores; missing scores may also mean too few
            # sector peers. Use the actual raw metric columns for missingness.
            score_row = db.execute("SELECT * FROM growth_scores WHERE snapshot_date=? AND symbol=?",
                                   (latest, record["symbol"])).fetchone()
            for metric, labels in LINE_GROUPS.items():
                raw_field = metric
                if score_row[raw_field] is not None:
                    continue
                totals[metric] += 1
                cache_key = (record["symbol"], record["statement_basis"], metric)
                if cache_key not in evidence_cache:
                    evidence_cache[cache_key] = _nse_evidence(db, record["symbol"], record["statement_basis"], metric)
                evidence = evidence_cache[cache_key]
                latest_evidence = evidence["evidence"][0] if evidence["evidence"] else {}
                gaps.append({"Symbol": record["symbol"], "Company Name": record["company_name"],
                    "Sector": record["sector"], "Missing Metric": metric,
                    "Company Coverage": record["data_coverage"], "Statement Basis": record["statement_basis"],
                    "NSE Parsed Filing Count": evidence["filing_count"],
                    "NSE Matching Filing Count": len(evidence["evidence"]),
                    "Latest Matching Filing Date": latest_evidence.get("filing_date", ""),
                    "Latest Matching Period": latest_evidence.get("period_end", ""),
                    "Source Scale": latest_evidence.get("scale", ""),
                    "Validation Status": latest_evidence.get("validation", ""),
                    "Extraction Confidence": latest_evidence.get("confidence", ""),
                    "Matched NSE Lines": "; ".join(latest_evidence.get("found_labels", [])),
                    "Source URL": latest_evidence.get("url", ""),
                    "Possible NSE Source": "YES" if evidence["evidence"] else "NO MATCH IN STAGED PARSED FILINGS"})
        summary = {"snapshot_date": latest, "companies_scanned": len(records), "companies_with_gaps": len({r["Symbol"] for r in gaps}),
                   "metric_gap_counts": totals, "gap_rows": len(gaps), "database": str(database)}
        return gaps, summary
    finally:
        db.close()


def symbols_needing_nse_refresh(
    db: sqlite3.Connection, snapshot_date: str, symbol: str | None = None
) -> set[str]:
    """Return incomplete ranked symbols plus active companies not ranked yet."""
    if symbol:
        symbol = symbol.upper()
        row = db.execute(
            "SELECT data_coverage FROM growth_scores WHERE snapshot_date=? AND symbol=?",
            (snapshot_date, symbol),
        ).fetchone()
        return {symbol} if row is None or row[0] < 1 else set()

    symbols = {row[0] for row in db.execute(
        "SELECT DISTINCT symbol FROM growth_scores WHERE snapshot_date=? AND data_coverage<1",
        (snapshot_date,),
    )}
    symbols.update(row[0] for row in db.execute("""
        SELECT u.symbol FROM value_stock_universe u
        WHERE u.active=1 AND NOT EXISTS (
            SELECT 1 FROM growth_scores s
            WHERE s.snapshot_date=? AND s.symbol=u.symbol
        )
    """, (snapshot_date,)))
    return symbols


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--symbol", help="Scan one symbol only, such as RELIANCE")
    parser.add_argument("--output", type=Path, help="CSV output path")
    parser.add_argument("--log", type=Path, help="Log output path")
    parser.add_argument("--local-only", action="store_true",
                        help="Do not contact NSE; scan filings already stored locally")
    parser.add_argument("--history-limit", type=int, default=2500,
                        help="Maximum missing historical filings to fetch per run (default: 2500)")
    parser.add_argument("--delay", type=float, default=0.5,
                        help="Pause between NSE filing downloads (default: 0.5 seconds)")
    args = parser.parse_args()
    REPORTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = args.output or REPORTS / f"growth_nse_gap_scan_{stamp}.csv"
    log_path = args.log or REPORTS / f"growth_nse_gap_scan_{stamp}.log"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler()])
    live_attempted = False
    live_succeeded = False
    try:
        if not args.local_only:
            db = sqlite3.connect(f"file:{args.database.resolve()}?mode=ro", uri=True)
            try:
                latest = db.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
                if not latest:
                    raise RuntimeError("No Growth scores found. Run growth_ranking.py first.")
                missing_symbols = symbols_needing_nse_refresh(db, latest, args.symbol)
            finally:
                db.close()
            if missing_symbols:
                live_attempted = True
                logging.info("Live NSE scan requested for %s companies with Growth gaps or no rank; history cap=%s filings.",
                             len(missing_symbols), args.history_limit)
                try:
                    from market_analytics.value.rendered_filing_ingest import import_all
                    with log_path.open("a", encoding="utf-8") as log_stream:
                        with contextlib.redirect_stdout(_Tee(sys.stdout, log_stream)):
                            live_summary = import_all(database=args.database, delay=args.delay,
                                force=False, progress_every=25, history_limit=max(0, args.history_limit),
                                only_symbols=missing_symbols)
                    logging.info("NSE live import summary: %s", json.dumps(live_summary, sort_keys=True))
                    from market_analytics.growth.growth_ranking import run as refresh_growth
                    growth_summary = refresh_growth(database=args.database)
                    live_succeeded = True
                    logging.info("Growth refreshed after NSE import: companies=%s, eligible=%s, full coverage=%s",
                        growth_summary["companies"], growth_summary["eligible"],
                        sum(r[3] == 1 for r in growth_summary["records"]))
                except Exception as error:
                    logging.exception("Live NSE retrieval failed; continuing with staged filings: %s", error)
            else:
                logging.info("No companies currently have missing Growth metrics; no NSE requests needed.")
        else:
            logging.info("Local-only mode selected; no live NSE requests will be made.")
        rows, summary = scan(args.database, args.symbol)
        fields = ["Symbol", "Company Name", "Sector", "Missing Metric", "Company Coverage", "Statement Basis",
                  "NSE Parsed Filing Count", "NSE Matching Filing Count", "Latest Matching Filing Date",
                  "Latest Matching Period", "Source Scale", "Validation Status", "Extraction Confidence",
                  "Matched NSE Lines", "Source URL", "Possible NSE Source"]
        with csv_path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(rows)
        logging.info("Growth snapshot: %s", summary["snapshot_date"])
        logging.info("Companies scanned: %s; companies with gaps: %s; gap rows: %s",
                     summary["companies_scanned"], summary["companies_with_gaps"], summary["gap_rows"])
        for metric, count in summary["metric_gap_counts"].items():
            logging.info("Missing %s: %s", metric, count)
        logging.info("CSV: %s", csv_path.resolve())
        logging.info("Log: %s", log_path.resolve())
        if live_succeeded:
            logging.info("Live NSE retrieval completed; final report includes newly staged files and existing parsed filings.")
        elif live_attempted:
            logging.info("Live NSE retrieval did not complete; final report reflects only locally staged parsed filings.")
        else:
            logging.info("No NSE requests were needed for this scan.")
        if live_attempted and not live_succeeded:
            raise SystemExit(2)
    except Exception as error:
        logging.exception("Growth NSE gap scan failed: %s", error)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
