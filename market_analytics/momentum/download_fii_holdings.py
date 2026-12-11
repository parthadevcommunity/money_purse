#!/usr/bin/env python3
"""Download FII (foreign institutional) holding data from NSE shareholding pattern XBRL.

NSE publishes shareholding patterns as XBRL filings under the
"corporate-share-holdings-master" feed.  This script fetches the latest filings
per symbol, downloads the referenced XBRL, parses foreign-institutional holding
percentages, and stores them in the ``fii_holdings`` table.

Run manually (first population) or from the daily refresh (incremental: only
symbols whose latest period is not yet stored are processed).
"""
from __future__ import annotations

import argparse
import sqlite3
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from xml.etree import ElementTree as ET

import requests

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "nse_stock_prices.sqlite3"
NSE_BASE = "https://www.nseindia.com"
MASTER_API = NSE_BASE + "/api/corporate-share-holdings-master"
XBRL_NS = "{http://www.xbrl.org/2003/instance}"
DI_NS = "{http://xbrl.org/2006/xbrldi}"
SHP_PREFIX = "http://www.bseindia.com/xbrl/shp/"
PCT_CONCEPT = "ShareholdingAsAPercentageOfTotalNumberOfShares"


def get_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                      "AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    })
    try:
        s.get(NSE_BASE, timeout=15)
    except Exception:
        pass
    return s


def _date_iso(value: str | None) -> str | None:
    if not value:
        return None
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def fetch_master(session: requests.Session, symbol: str) -> list[dict]:
    """Return filing records (newest first) for a symbol."""
    try:
        r = session.get(MASTER_API, params={"index": "equities", "symbol": symbol},
                        headers={"Referer": NSE_BASE + "/companies-listing/"
                                             "corporate-filings-shareholding-pattern"},
                        timeout=20)
        if r.status_code != 200:
            return []
        data = r.json()
        if not isinstance(data, list):
            return []
        # sort newest first by date
        def key(rec):
            d = _date_iso(rec.get("date"))
            return d or ""
        data.sort(key=key, reverse=True)
        return data
    except Exception:
        return []


def download_xbrl(session: requests.Session, url: str, retries: int = 3) -> bytes | None:
    for attempt in range(retries):
        try:
            r = session.get(url, timeout=40)
            if r.status_code == 200 and r.content:
                return r.content
        except Exception:
            pass
        time.sleep(1 + attempt)
    return None


def parse_shareholding(xbrl_bytes: bytes) -> dict | None:
    """Parse foreign-institutional holding % and related aggregates from XBRL."""
    try:
        root = ET.fromstring(xbrl_bytes)
    except Exception:
        return None

    # context id -> list of dimension members
    ctx_members: dict[str, list[str]] = {}
    for ctx in root.findall(f"{XBRL_NS}context"):
        cid = ctx.get("id")
        mems = [m.text or "" for m in ctx.findall(f".//{DI_NS}explicitMember")]
        ctx_members[cid or ""] = mems

    # member -> percentage (for the total-shareholding concept)
    member_pct: dict[str, float] = {}
    for el in root.iter():
        tag = el.tag
        if not tag.endswith(PCT_CONCEPT):
            continue
        cref = el.get("contextRef")
        if not cref:
            continue
        txt = (el.text or "").strip()
        if not txt:
            continue
        try:
            val = float(txt)
        except ValueError:
            continue
        members = ctx_members.get(cref, [])
        if len(members) != 1:
            continue
        member = members[0]
        # keep the first (total) value seen for a member
        if member not in member_pct:
            member_pct[member] = val

    if not member_pct:
        return None

    def get_member(name: str) -> float | None:
        for m, v in member_pct.items():
            if m.endswith(name) or m.split(":")[-1] == name:
                return v
        return None

    # FII = sum of top-level foreign categories (excluding sub-breakdowns).
    fii_pct = 0.0
    fii_found = False
    for member, val in member_pct.items():
        short = member.split(":")[-1]
        if "Foreign" not in short:
            continue
        if "Category" in short:
            continue  # sub-breakdown of an aggregate (avoid double count)
        fii_pct += val
        fii_found = True

    if not fii_found:
        fii_pct = None

    promoter_pct = get_member("ShareholdingOfPromoterAndPromoterGroupMember")
    # DII: domestic institutions aggregate
    dii_pct = get_member("InstitutionsDomesticMember")
    public_pct = get_member("PublicShareholdingMember")

    # period end from context
    period_end = None
    for ctx in root.findall(f"{XBRL_NS}context"):
        inst = ctx.find(f"{XBRL_NS}period/{XBRL_NS}instant")
        if inst is not None and inst.text:
            period_end = inst.text.strip()
            break
    if not period_end:
        # try any
        for ctx in root.findall(f"{XBRL_NS}context"):
            for child in ctx.iter():
                if child.tag == f"{XBRL_NS}instant" and child.text:
                    period_end = child.text.strip()
                    break
            if period_end:
                break

    return {
        "period_end": _date_iso(period_end) if period_end else None,
        "fii_pct": fii_pct,
        "promoter_pct": promoter_pct,
        "dii_pct": dii_pct,
        "public_pct": public_pct,
    }


def process_symbol(symbol: str, existing: set[tuple[str, str]],
                  max_new: int = 2) -> list[dict]:
    """Return list of parsed filing rows for new periods of a symbol."""
    session = get_session()
    records = fetch_master(session, symbol)
    rows: list[dict] = []
    new_count = 0
    for rec in records:
        if new_count >= max_new:
            break
        period = _date_iso(rec.get("date"))
        if not period:
            continue
        if (symbol, period) in existing:
            continue
        xbrl_url = rec.get("xbrl")
        if not xbrl_url:
            continue
        data = download_xbrl(session, xbrl_url)
        if not data:
            continue
        parsed = parse_shareholding(data)
        if not parsed or not parsed.get("period_end"):
            parsed = parsed or {}
            parsed["period_end"] = period
        pe = parsed.get("period_end") or period
        if (symbol, pe) in existing:
            continue
        rows.append({
            "symbol": symbol,
            "period_end": pe,
            "fii_pct": parsed.get("fii_pct"),
            "promoter_pct": parsed.get("promoter_pct"),
            "dii_pct": parsed.get("dii_pct"),
            "public_pct": parsed.get("public_pct"),
            "source": "nse_shp_xbrl",
        })
        existing.add((symbol, pe))
        new_count += 1
        time.sleep(0.15)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0, help="Limit symbols (0=all)")
    parser.add_argument("--offset", type=int, default=0, help="Skip first N symbols")
    parser.add_argument("--workers", type=int, default=4, help="Parallel workers")
    parser.add_argument("--max-new", type=int, default=2, help="New periods per symbol")
    args = parser.parse_args()

    conn = sqlite3.connect(DB, timeout=60)
    conn.execute("""CREATE TABLE IF NOT EXISTS fii_holdings (
        symbol TEXT NOT NULL, period_end TEXT NOT NULL, fii_pct REAL,
        promoter_pct REAL, dii_pct REAL, public_pct REAL, source TEXT,
        fetched_at TEXT DEFAULT (datetime('now')), PRIMARY KEY (symbol, period_end))""")
    conn.commit()

    symbols = [r[0] for r in conn.execute(
        "SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol").fetchall()]
    if args.offset and args.offset > 0:
        symbols = symbols[args.offset:]
    if args.limit and args.limit > 0:
        symbols = symbols[:args.limit]

    existing = set(conn.execute(
        "SELECT symbol, period_end FROM fii_holdings").fetchall())

    print(f"Processing {len(symbols)} symbols for FII data...", flush=True)

    saved = 0
    failed = 0
    processed = 0
    all_rows: list[dict] = []

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = {ex.submit(process_symbol, sym, existing, args.max_new): sym
                   for sym in symbols}
        for fut in as_completed(futures):
            sym = futures[fut]
            processed += 1
            try:
                rows = fut.result()
                all_rows.extend(rows)
                saved += len(rows)
            except Exception:
                failed += 1
            if processed % 50 == 0:
                print(f"  Processed {processed}/{len(symbols)}; "
                      f"saved {saved} FII records", flush=True)

    # bulk insert
    for row in all_rows:
        conn.execute(
            "INSERT OR REPLACE INTO fii_holdings "
            "(symbol, period_end, fii_pct, promoter_pct, dii_pct, public_pct, source) "
            "VALUES (?,?,?,?,?,?,?)",
            (row["symbol"], row["period_end"], row["fii_pct"], row["promoter_pct"],
             row["dii_pct"], row["public_pct"], row["source"]))
    conn.commit()

    print(f"\nDone: {saved} FII records saved, {failed} failures")
    count = conn.execute("SELECT COUNT(*) FROM fii_holdings").fetchone()[0]
    print(f"Total FII records in DB: {count}")
    conn.close()


if __name__ == "__main__":
    main()
