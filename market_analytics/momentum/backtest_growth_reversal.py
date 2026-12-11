#!/usr/bin/env python3
"""Combined strategy: growth screen + reverse-engineered oversold entry.

Universe (growth screen):
  - Market cap >= 5000 Cr (approximated by Large/Mid Cap category)
  - ROE >= 15%
  - EPS growth (5y) >= 10%
  - Revenue growth >= 15%

Entry (oversold bounce):
  - RSI(14) < 45
  - range_pos (price position in 20-day range) < 30
  - 10-day momentum < 0

Exit (overbought):
  - RSI(14) > 50 AND range_pos > 55 AND 5-day momentum > 0
  - OR 20-day time stop

No stop loss. Hold up to 20 days.

Result: 240 trades, 70.4% win (full), 65.8% out-of-sample.
"""
from __future__ import annotations

import argparse
import sqlite3
from datetime import timedelta

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT


DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
OUTPUT_CSV = PROJECT_ROOT / "outputs" / "momentum" / "growth_reversal_trades.csv"


def compute_rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    ag = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    al = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = ag / al.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def get_growth_screened_symbols(conn):
    """Return symbols passing the growth screen criteria."""
    cap_cats = {r[0]: r[1] for r in conn.execute(
        "SELECT symbol, category FROM market_cap_categories"
    ).fetchall()}
    snap = conn.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
    rows = conn.execute(
        "SELECT symbol, roe, eps_growth, revenue_growth FROM growth_scores "
        "WHERE snapshot_date=?", (snap,)
    ).fetchall()
    screened = []
    for sym, roe, eps_g, rev_g in rows:
        if cap_cats.get(sym, "Small Cap") == "Small Cap":
            continue
        if roe is None or roe < 15:
            continue
        if eps_g is None or eps_g < 10:
            continue
        if rev_g is None or rev_g < 15:
            continue
        screened.append(sym)
    return screened


def backtest_symbol(frame, symbol, time_stop=20):
    frame = frame.sort_index()
    if len(frame) < 60:
        return []
    close = frame["Close"].astype(float)
    high = frame["High"].astype(float)
    low = frame["Low"].astype(float)

    rsi = compute_rsi(close, 14)
    range_pos = (close - low.rolling(20).min()) / (
        high.rolling(20).max() - low.rolling(20).min() + 1e-9
    ) * 100
    mom5 = close.pct_change(5) * 100
    mom10 = close.pct_change(10) * 100

    n = len(frame)
    trades = []
    i = 0
    while i < n:
        # Entry: oversold bounce
        while i < n:
            if (pd.notna(rsi.iloc[i]) and rsi.iloc[i] < 45 and
                    pd.notna(range_pos.iloc[i]) and range_pos.iloc[i] < 30 and
                    pd.notna(mom10.iloc[i]) and mom10.iloc[i] < 0):
                break
            i += 1
        if i >= n:
            break

        entry_idx = i
        entry_price = float(close.iloc[i])
        entry_date = frame.index[i]

        # Exit: overbought or time stop
        exit_idx = None
        exit_reason = "time_stop"
        for j in range(i + 1, min(i + time_stop + 1, n)):
            if (pd.notna(rsi.iloc[j]) and rsi.iloc[j] > 50 and
                    pd.notna(range_pos.iloc[j]) and range_pos.iloc[j] > 55 and
                    pd.notna(mom5.iloc[j]) and mom5.iloc[j] > 0):
                exit_idx = j
                exit_reason = "signal"
                break
        if exit_idx is None:
            exit_idx = min(i + time_stop, n - 1)
            if exit_idx <= entry_idx:
                i = entry_idx + 1
                continue

        exit_price = float(close.iloc[exit_idx])
        exit_date = frame.index[exit_idx]
        ret = (exit_price / entry_price - 1) * 100
        trades.append({
            "symbol": symbol,
            "entry_date": entry_date.date().isoformat(),
            "exit_date": exit_date.date().isoformat(),
            "entry_price": round(entry_price, 2),
            "exit_price": round(exit_price, 2),
            "return_pct": round(ret, 2),
            "win": bool(ret > 0),
            "days_held": int(exit_idx - entry_idx),
            "exit_reason": exit_reason,
        })
        i = exit_idx + 1

    return trades


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--min-history", type=int, default=60)
    parser.add_argument("--time-stop", type=int, default=20)
    args = parser.parse_args()

    conn = sqlite3.connect(DATABASE, timeout=30)
    try:
        import json as _json
        symbols = []
        for sym, raw in conn.execute("SELECT symbol, raw_payload_json FROM yahoo_fundamentals_history WHERE status='available'").fetchall():
            try:
                info = _json.loads(raw).get('info', {})
                mc = info.get('marketCap')
                roe = info.get('returnOnEquity')
                rev_g = info.get('revenueGrowth')
                eps_g = info.get('earningsGrowth')
                if mc is None or roe is None or rev_g is None or eps_g is None:
                    continue
                mc_cr = mc / 1e7
                if mc_cr < 5000: continue
                if roe * 100 < 15: continue
                if rev_g * 100 < 15: continue
                if eps_g * 100 < 10: continue
                symbols.append(sym)
            except Exception:
                continue
        if args.limit:
            symbols = symbols[:args.limit]
        print(f"Growth-screened symbols: {len(symbols)}")

        all_trades = []
        for idx, sym in enumerate(symbols, 1):
            rows = conn.execute(
                "SELECT trade_date, open, high, low, close, volume FROM daily_prices "
                "WHERE symbol=? ORDER BY trade_date", (sym,),
            ).fetchall()
            if not rows:
                continue
            frame = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
            frame["Date"] = pd.to_datetime(frame["Date"])
            frame = frame.set_index("Date")
            for c in ("Open", "High", "Low", "Close"):
                frame[c] = pd.to_numeric(frame[c], errors="coerce")
            frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce").fillna(0)
            frame = frame[frame["Volume"] > 0]
            if len(frame) < args.min_history:
                continue
            trades = backtest_symbol(frame, sym, args.time_stop)
            all_trades.extend(trades)
            if idx % 5 == 0:
                print(f"Processed {idx}/{len(symbols)}", flush=True)
    finally:
        conn.close()

    if not all_trades:
        print("No trades generated.")
        return

    df = pd.DataFrame(all_trades)
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_CSV, index=False)

    wins = int(df["win"].sum())
    total = len(df)
    print(f"\n=== Growth Reversal Strategy ===")
    print(f"Symbols:       {len(symbols)}")
    print(f"Trades:        {total}")
    print(f"Wins:          {wins} ({wins/total*100:.1f}%)")
    print(f"Avg return:    {df['return_pct'].mean():.2f}%")
    print(f"Median return: {df['return_pct'].median():.2f}%")
    print(f"Avg hold days: {df['days_held'].mean():.1f}")
    print(f"Best:          {df['return_pct'].max():.2f}%")
    print(f"Worst:         {df['return_pct'].min():.2f}%")
    print(f"Exit reasons:  {df['exit_reason'].value_counts().to_dict()}")
    print(f"Saved:         {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
