#!/usr/bin/env python3
"""Compute point-in-time growth-screened universe per calendar year.

For each year Y, a symbol qualifies if, using only data available by start of Y:
  - market cap category != Small Cap (from market_cap_categories, static)
  - latest financials with financial_year <= Y-1 give ROE>=15, EPS growth>=10, revenue growth>=10? (screen uses >=15 rev)
  - FII holding not decreased (using fii_holdings up to Y)
  - price momentum as of first trading day of Y: close > 200d SMA and 6m momentum >= 10%
Writes outputs/momentum/pit_universe.json: {year: [symbols]}
"""
import sqlite3, json
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "nse_stock_prices.sqlite3"
OUT = ROOT / "outputs" / "momentum" / "pit_universe.json"

conn = sqlite3.connect(DB)

cap_cats = {r[0]: r[1] for r in conn.execute("SELECT symbol, category FROM market_cap_categories").fetchall()}

# distinct symbols with financials
symbols = [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM growth_financials").fetchall()]

# price history per symbol
def prices(sym):
    rows = conn.execute("SELECT trade_date, close FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
    return [(r[0], r[1]) for r in rows if r[1] is not None]

def fii_change_asof(sym, asof_date):
    # latest and base fii_pct with period_end <= asof_date
    rows = conn.execute("SELECT period_end, fii_pct FROM fii_holdings WHERE symbol=? AND period_end<=? ORDER BY period_end DESC LIMIT 4",
                        (sym, asof_date)).fetchall()
    if len(rows) < 2:
        return None  # no data -> no FII filter (pass)
    if rows[0][1] is None:
        return None
    base_idx = 2 if (len(rows) >= 3 and rows[2][1] is not None) else 1
    if rows[base_idx][1] is None:
        return None
    return rows[0][1] - rows[base_idx][1]

def financials_asof(sym, max_fy):
    rows = conn.execute("SELECT * FROM growth_financials WHERE symbol=? AND financial_year<=? ORDER BY financial_year, filing_date",
                        (sym, str(max_fy))).fetchall()
    if not rows:
        return None
    # latest row
    cols = [d[0] for d in conn.execute("SELECT * FROM growth_financials LIMIT 1").description] if False else None
    # get column names
    cur = conn.execute("SELECT * FROM growth_financials LIMIT 1")
    colnames = [d[0] for d in cur.description]
    rows = [dict(zip(colnames, r)) for r in rows]
    latest = rows[-1]
    # revenue/eps growth: need prior year row
    # find previous financial year row
    # group by financial_year, take last
    by_fy = {}
    for r in rows:
        by_fy[r["financial_year"]] = r
    fys = sorted(by_fy.keys())
    if len(fys) < 2:
        rev_growth = None
        eps_growth = None
    else:
        cur_r = by_fy[fys[-1]]
        prev_r = by_fy[fys[-2]]
        def g(a, b):
            if a is None or b is None or b == 0:
                return None
            return (a / b - 1) * 100
        rev_growth = g(cur_r.get("revenue"), prev_r.get("revenue"))
        eps_growth = g(cur_r.get("eps"), prev_r.get("eps"))
    roe = latest.get("roe")
    # guard equity
    if latest.get("total_equity") is None or latest.get("total_equity", 0) <= 0:
        roe = None
    return {"roe": roe, "eps_growth": eps_growth, "revenue_growth": rev_growth}

def price_momentum_asof(px, asof_date):
    # px: list of (date, close) sorted; use closes with date <= asof_date
    closes = [c for (d, c) in px if d <= asof_date]
    if len(closes) < 200:
        return False
    s = pd.Series(closes, dtype=float)
    sma200 = s.rolling(200).mean().iloc[-1]
    if pd.isna(sma200) or s.iloc[-1] <= sma200:
        return False
    if len(closes) < 126:
        return False
    mom6 = s.iloc[-1] / s.iloc[-126] - 1
    if mom6 < 0.10:
        return False
    return True

result = {}
for year in range(2016, 2027):
    asof_date = f"{year}-01-01"  # start of year; use prices up to prior year end
    # actually use last trading day before year: prices up to Dec 31 of year-1
    asof_price_date = f"{year-1}-12-31"
    eligible = []
    for sym in symbols:
        if cap_cats.get(sym, "Small Cap") == "Small Cap":
            continue
        fin = financials_asof(sym, year - 1)
        if fin is None:
            continue
        roe = fin["roe"]
        eps_g = fin["eps_growth"]
        rev_g = fin["revenue_growth"]
        if roe is None or roe < 15:
            continue
        if eps_g is None or eps_g < 10:
            continue
        if rev_g is None or rev_g < 15:
            continue
        # FII filter
        fc = fii_change_asof(sym, asof_date)
        if fc is not None and fc < 0:
            continue
        # price momentum as of end of prior year
        px = prices(sym)
        if not price_momentum_asof(px, asof_price_date):
            continue
        eligible.append(sym)
    result[str(year)] = sorted(eligible)
    print(year, len(eligible))

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(result, indent=2))
print("Wrote", OUT)
# show 2017 and 2026
print("2017:", result["2017"])
print("2026:", result["2026"])

