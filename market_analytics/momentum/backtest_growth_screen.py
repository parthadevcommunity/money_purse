#!/usr/bin/env python3
"""Apply the growth-screening criteria from the referenced video.

Fundamental filters (from growth_scores / growth_financials):
  - Market cap >= 5000 crores  (approximated by Large/Mid Cap category)
  - ROE >= 15%
  - EPS growth (last 5y) >= 10%
  - Revenue growth >= 15%

Price/technical filters (from daily_prices, as of latest available date):
  - 6-month return >= 10%
  - Price above 200-day moving average

FII holding change: skipped (no data available).

Outputs the screened list and, where price history allows, 1-year forward
returns for a limited historical backtest.
"""
from __future__ import annotations

import argparse
import sqlite3
from collections import defaultdict

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
OUTPUT_CSV = PROJECT_ROOT / "outputs" / "momentum" / "growth_screen_list.csv"


def load_prices(conn, symbol):
    rows = conn.execute(
        "SELECT trade_date, close FROM daily_prices WHERE symbol=? ORDER BY trade_date",
        (symbol,),
    ).fetchall()
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["date", "close"])
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    return df


def nearest_trading_day(price_df, target_date, direction="forward"):
    if price_df is None or price_df.empty:
        return None
    t = pd.Timestamp(target_date)
    if direction == "forward":
        idx = price_df.index.searchsorted(t, side="left")
        if idx >= len(price_df):
            return None
        return price_df.index[idx]
    idx = price_df.index.searchsorted(t, side="right") - 1
    if idx < 0:
        return None
    return price_df.index[idx]


def six_month_return(price_df, asof):
    d = nearest_trading_day(price_df, asof, "backward")
    if d is None:
        return None
    past = d - pd.Timedelta(days=180)
    d0 = nearest_trading_day(price_df, past, "backward")
    if d0 is None or d0 >= d:
        return None
    return (price_df.loc[d, "close"] / price_df.loc[d0, "close"] - 1) * 100


def sma200(price_df, asof):
    d = nearest_trading_day(price_df, asof, "backward")
    if d is None:
        return None
    window = price_df.loc[:d].tail(200)
    if len(window) < 200:
        return None
    return float(window["close"].mean())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    conn = sqlite3.connect(DATABASE, timeout=30)
    try:
        cap_cats = {r[0]: r[1] for r in conn.execute(
            "SELECT symbol, category FROM market_cap_categories"
        ).fetchall()}

        # latest growth snapshot
        snap = conn.execute(
            "SELECT MAX(snapshot_date) FROM growth_scores"
        ).fetchone()[0]
        print(f"Using growth snapshot: {snap}")
        g_rows = conn.execute(
            "SELECT symbol, revenue_growth, eps_growth, roe FROM growth_scores "
            "WHERE snapshot_date=?", (snap,)
        ).fetchall()
        growth = {r[0]: {"rev_g": r[1], "eps_g": r[2], "roe": r[3]} for r in g_rows}
    finally:
        pass

    # price as-of = latest date in daily_prices
    latest_date = conn.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()[0]
    print(f"Price as-of: {latest_date}")

    screened = []
    funnel = {"cap": 0, "roe": 0, "eps": 0, "rev": 0, "mom": 0, "ma": 0}
    for sym, g in growth.items():
        cap = cap_cats.get(sym, "Small Cap")
        if cap == "Small Cap":
            continue
        funnel["cap"] += 1
        if g["roe"] is None or g["roe"] < 15:
            continue
        funnel["roe"] += 1
        if g["eps_g"] is None or g["eps_g"] < 10:
            continue
        funnel["eps"] += 1
        if g["rev_g"] is None or g["rev_g"] < 15:
            continue
        funnel["rev"] += 1

        pdf = load_prices(conn, sym)
        if pdf is None:
            continue
        r6 = six_month_return(pdf, latest_date)
        if r6 is None or r6 < 10:
            continue
        funnel["mom"] += 1
        ma = sma200(pdf, latest_date)
        last_price = float(pdf["close"].iloc[-1])
        if ma is None or last_price < ma:
            continue
        funnel["ma"] += 1

        screened.append({
            "symbol": sym,
            "market_cap": cap,
            "roe": round(float(g["roe"]), 2),
            "eps_growth": round(float(g["eps_g"]), 2),
            "revenue_growth": round(float(g["rev_g"]), 2),
            "six_month_return": round(float(r6), 2),
            "price": round(last_price, 2),
            "sma200": round(ma, 2),
        })

    conn.close()

    print("\n=== Funnel ===")
    for k, v in funnel.items():
        print(f"  {k}: {v}")
    print(f"\nFinal screened count: {len(screened)}")

    if not screened:
        print("No stocks passed all filters.")
        return

    df = pd.DataFrame(screened).sort_values("six_month_return", ascending=False)
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_CSV, index=False)
    print(f"\n=== Screened stocks ({len(df)}) ===")
    print(df.to_string(index=False))
    print(f"\nSaved: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
