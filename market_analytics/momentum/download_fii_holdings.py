#!/usr/bin/env python3
"""Download FII holding data from NSE shareholding pattern filings.

NSE provides shareholding patterns as XBRL/PDF filings. This script
attempts to fetch FII holdings from NSE's corporate announcements API.
When data is unavailable, it logs the gap and continues.
"""
from __future__ import annotations
import sqlite3, json, time, re
from datetime import datetime, timedelta
from pathlib import Path
import requests

from market_analytics import PROJECT_ROOT
DB = PROJECT_ROOT / "nse_stock_prices.sqlite3"
NSE_BASE = "https://www.nseindia.com"

def get_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    })
    try:
        s.get(NSE_BASE, timeout=15)
    except Exception:
        pass
    return s


def fetch_announcements(session, symbol, from_date, to_date):
    """Fetch corporate announcements for a symbol."""
    url = (
        f"{NSE_BASE}/api/corporate-announcements?index=equities"
        f"&symbol={symbol}&from_date={from_date}&to_date={to_date}"
    )
    try:
        r = session.get(url, timeout=15)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []


def parse_fii_from_text(text):
    """Try to extract FII percentage from announcement text."""
    # Look for FII/Foreign Institutional patterns
    patterns = [
        r'FII[^%]*?(\d+\.?\d*)\s*%',
        r'Foreign Institutional[^%]*?(\d+\.?\d*)\s*%',
        r'FPI[^%]*?(\d+\.?\d*)\s*%',
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                pass
    return None


def download_fii_for_symbol(session, symbol):
    """Attempt to download FII data for a single symbol."""
    to_date = datetime.now().strftime("%d-%m-%Y")
    from_date = (datetime.now() - timedelta(days=365)).strftime("%d-%m-%Y")
    anns = fetch_announcements(session, symbol, from_date, to_date)
    fii_data = []
    for ann in anns:
        desc = str(ann.get("desc", "") or ann.get("attchmntText", "") or "")
        if "sharehold" in desc.lower() or "shp" in desc.lower():
            fii_pct = parse_fii_from_text(desc)
            if fii_pct is not None:
                period = ann.get("an_dt", "")[:11] if ann.get("an_dt") else ""
                fii_data.append({
                    "symbol": symbol,
                    "period_end": period,
                    "fii_pct": fii_pct,
                    "source": "nse_announcement",
                })
    return fii_data


def main():
    conn = sqlite3.connect(DB, timeout=60)
    symbols = [r[0] for r in conn.execute(
        "SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol"
    ).fetchall()]
    print(f"Processing {len(symbols)} symbols for FII data...", flush=True)

    session = get_session()
    saved = 0
    failed = 0
    for i, sym in enumerate(symbols):
        try:
            data = download_fii_for_symbol(session, sym)
            for row in data:
                conn.execute(
                    "INSERT OR REPLACE INTO fii_holdings (symbol, period_end, fii_pct, source) "
                    "VALUES (?,?,?,?)",
                    (row["symbol"], row["period_end"], row["fii_pct"], row["source"])
                )
                saved += 1
            conn.commit()
        except Exception as e:
            failed += 1
        if (i + 1) % 100 == 0:
            print(f"  Processed {i+1}/{len(symbols)}; saved {saved} FII records", flush=True)
        time.sleep(0.3)

    print(f"\nDone: {saved} FII records saved, {failed} failures")
    count = conn.execute("SELECT COUNT(*) FROM fii_holdings").fetchone()[0]
    print(f"Total FII records in DB: {count}")
    conn.close()


if __name__ == "__main__":
    main()
PYEOF
