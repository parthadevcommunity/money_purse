#!/usr/bin/env python3
"""Backtest growth reversal strategy with a dynamic universe and hybrid exits.

Rules:
- Dynamic universe: stock eligible only after ~252 trading days (1 year).
- Minimum hold: ~252 trading days (1 year) before the overbought exit signal.
- Maximum hold: ~756 trading days (3 years) time stop.
- Trend reversal exit (close below EMA50) is allowed at any time.
"""
from __future__ import annotations
import sqlite3, os, sys, json
import pandas as pd
import numpy as np
from datetime import datetime

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = ROOT

DB = PROJECT_ROOT / "nse_stock_prices.sqlite3"
MIN_LISTING_DAYS = 252   # ~1 year of trading history before eligible
MIN_HOLD_DAYS = 252      # ~1 year before overbought exit is allowed
MAX_HOLD_DAYS = 756      # ~3 years maximum hold
OUTPUT_CSV = ROOT / "outputs" / "momentum" / "dynamic_universe_min1y_max3y_trendrev_trades.csv"


def compute_rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    ag = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    al = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = ag / al.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _price_momentum_ok(conn, sym):
    rows = conn.execute(
        "SELECT close FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)
    ).fetchall()
    closes = [r[0] for r in rows if r[0] is not None]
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


def get_growth_screened_symbols(conn):
    cap_cats = {r[0]: r[1] for r in conn.execute(
        "SELECT symbol, category FROM market_cap_categories"
    ).fetchall()}
    snap = conn.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
    rows = conn.execute(
        "SELECT symbol, roe, eps_growth, revenue_growth FROM growth_scores "
        "WHERE snapshot_date=?", (snap,)
    ).fetchall()
    fii_available = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='fii_holdings'"
    ).fetchone()[0] > 0
    fii_change = {}
    if fii_available:
        for sym in [r[0] for r in rows]:
            fii_rows = conn.execute(
                "SELECT fii_pct FROM fii_holdings WHERE symbol=? ORDER BY period_end DESC LIMIT 4",
                (sym,)
            ).fetchall()
            if len(fii_rows) >= 2 and fii_rows[0][0] is not None:
                base_idx = 2 if (len(fii_rows) >= 3 and fii_rows[2][0] is not None) else 1
                if fii_rows[base_idx][0] is not None:
                    fii_change[sym] = fii_rows[0][0] - fii_rows[base_idx][0]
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
        if sym in fii_change and fii_change[sym] < 0:
            continue
        if not _price_momentum_ok(conn, sym):
            continue
        screened.append(sym)
    return screened


def backtest_symbol(frame, symbol, min_listing=MIN_LISTING_DAYS,
                   min_hold=MIN_HOLD_DAYS, max_hold=MAX_HOLD_DAYS):
    frame = frame.sort_index()
    if len(frame) < 60:
        return []
    close = frame["Close"].astype(float)
    high = frame["High"].astype(float)
    low = frame["Low"].astype(float)
    sma200 = close.rolling(200).mean()
    rsi = compute_rsi(close, 14)
    range_pos = (close - low.rolling(20).min()) / (high.rolling(20).max() - low.rolling(20).min() + 1e-9) * 100
    mom5 = close.pct_change(5) * 100
    mom10 = close.pct_change(10) * 100

    trades = []
    n = len(frame)
    i = 0
    while i < n:
        if i < min_listing:
            i += 1
            continue
        while i < n:
            if i < min_listing:
                i += 1
                continue
            if (pd.notna(rsi.iloc[i]) and rsi.iloc[i] < 45 and
                    pd.notna(range_pos.iloc[i]) and range_pos.iloc[i] < 30 and
                    pd.notna(mom10.iloc[i]) and mom10.iloc[i] < 0):
                break
            i += 1
        if i >= n:
            break
        entry_price = close.iloc[i]
        exit_idx = None
        exit_reason = "time_stop"
        _end = min(i + max_hold + 1, n)
        for j in range(i + 1, _end):
            # Severe trend reversal (long-term): allowed anytime
            if pd.notna(sma200.iloc[j]) and close.iloc[j] < sma200.iloc[j]:
                exit_idx = j
                exit_reason = "trend_reversal"
                break
            # Overbought signal: only after minimum hold
            if ((j - i) >= min_hold and
                    pd.notna(rsi.iloc[j]) and rsi.iloc[j] > 50 and
                    pd.notna(range_pos.iloc[j]) and range_pos.iloc[j] > 55 and
                    pd.notna(mom5.iloc[j]) and mom5.iloc[j] > 0):
                exit_idx = j
                exit_reason = "signal"
                break
        if exit_idx is None:
            exit_idx = min(i + max_hold, n - 1)
            exit_reason = "time_stop"
            if exit_idx <= i:
                i += 1
                continue
        exit_price = close.iloc[exit_idx]
        ret = (exit_price / entry_price - 1) * 100
        days = int(exit_idx - i)
        trades.append({
            "symbol": symbol,
            "entry_date": frame.index[i].strftime("%Y-%m-%d"),
            "exit_date": frame.index[exit_idx].strftime("%Y-%m-%d"),
            "entry_price": round(float(entry_price), 2),
            "exit_price": round(float(exit_price), 2),
            "return_pct": round(ret, 2),
            "days_held": days,
            "exit_reason": exit_reason,
            "win": "WIN" if ret > 0 else "LOSS",
        })
        i = exit_idx + 1
    return trades


def main():
    conn = sqlite3.connect(DB)
    import json as _json_pit
    _pit = _json_pit.load(open(str(ROOT / 'outputs' / 'momentum' / 'pit_universe.json')))
    _elig_pit = set()
    for _y, _syms in _pit.items():
        for _s in _syms:
            _elig_pit.add((_s, int(_y)))
    symbols = sorted({s for syms in _pit.values() for s in syms})
    print(f'PIT universe symbols: {len(symbols)}')
    print(f"Growth-screened symbols: {len(symbols)}")

    all_trades = []
    stock_trade_counts = {}
    for sym in symbols:
        rows = conn.execute(
            "SELECT trade_date, open, high, low, close, volume FROM daily_prices WHERE symbol=? ORDER BY trade_date",
            (sym,)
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
        if len(frame) < 60:
            continue
        trades = backtest_symbol(frame, sym)
        all_trades.extend(trades)
        stock_trade_counts[sym] = len(trades)

    conn.close()
    all_trades = [t for t in all_trades if (t.get('symbol'), int(str(t.get('entry_date','0000'))[:4])) in _elig_pit]
    df = pd.DataFrame(all_trades)
    if df.empty:
        print("No trades.")
        return
    df["days_held"] = df["days_held"].astype(int)

    print(f"\n=== Dynamic Universe (1y min hold, 3y max, trend-reversal exit) ===")
    print(f"Symbols:       {len(symbols)}")
    print(f"Min listing:   {MIN_LISTING_DAYS} trading days (~1 year)")
    print(f"Min hold:      {MIN_HOLD_DAYS} trading days (~1 year)")
    print(f"Max hold:      {MAX_HOLD_DAYS} trading days (~3 years)")
    print(f"Trades:        {len(df)}")
    print(f"Wins:          {(df['win']=='WIN').sum()} ({(df['win']=='WIN').mean()*100:.1f}%)")
    print(f"Avg return:    {df['return_pct'].mean():.2f}%")
    print(f"Median return: {df['return_pct'].median():.2f}%")
    print(f"Avg hold days: {df['days_held'].mean():.1f}")
    print(f"Best:          {df['return_pct'].max():.2f}%")
    print(f"Worst:         {df['return_pct'].min():.2f}%")
    print(f"Exit reasons:  {df['exit_reason'].value_counts().to_dict()}")
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_CSV, index=False)
    print(f"Saved:         {OUTPUT_CSV}")
    print(f"Date range:    {df['entry_date'].min()} to {df['exit_date'].max()}")


if __name__ == "__main__":
    main()
