#!/usr/bin/env python3
"""Backtest the reverse-engineered entry/exit logic.

Entry (buy): RSI < 45 AND range_pos < 30 AND momentum_10d < 0
             (oversold bounce: price near bottom of range, recently declining)
Exit (sell): RSI > 50 AND range_pos > 55 AND momentum_5d > 0
             (overbought: price near top of range, recently rising)
             OR time stop (30 days) OR stop loss (-5%)
"""
from __future__ import annotations

import argparse
import sqlite3

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
OUTPUT_CSV = PROJECT_ROOT / "outputs" / "momentum" / "reverse_engineered_trades.csv"


def compute_rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    ag = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    al = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = ag / al.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def compute_indicators(df):
    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    volume = df["Volume"].astype(float)
    rsi = compute_rsi(close, 14)
    range_pos = (close - low.rolling(20).min()) / (high.rolling(20).max() - low.rolling(20).min() + 1e-9) * 100
    mom5 = close.pct_change(5) * 100
    mom10 = close.pct_change(10) * 100
    return rsi, range_pos, mom5, mom10


def backtest_symbol(frame, symbol, stop_loss=-5.0, time_stop=30):
    frame = frame.sort_index()
    if len(frame) < 60:
        return []
    close = frame["Close"].astype(float)
    rsi, range_pos, mom5, mom10 = compute_indicators(frame)
    vol_ratio = frame["Volume"].astype(float) / frame["Volume"].astype(float).rolling(20).mean()
    n = len(frame)
    trades = []
    i = 0
    while i < n:
        # find entry
        while i < n:
            if (pd.notna(rsi.iloc[i]) and rsi.iloc[i] < 45 and
                pd.notna(range_pos.iloc[i]) and range_pos.iloc[i] < 30 and
                pd.notna(mom10.iloc[i]) and mom10.iloc[i] < 0):
                break
            i += 1
        if i >= n:
            break
        entry_idx = i
        entry_price = close.iloc[i]
        entry_date = frame.index[i]

        # find exit
        exit_idx = None
        for j in range(i + 1, min(i + time_stop + 1, n)):
            # stop loss
            if close.iloc[j] / entry_price - 1 <= stop_loss / 100:
                exit_idx = j
                break
            # exit signal
            if (pd.notna(rsi.iloc[j]) and rsi.iloc[j] > 50 and
                pd.notna(range_pos.iloc[j]) and range_pos.iloc[j] > 55 and
                pd.notna(mom5.iloc[j]) and mom5.iloc[j] > 0):
                exit_idx = j
                break
        if exit_idx is None:
            exit_idx = min(i + time_stop, n - 1)
            if exit_idx <= entry_idx:
                i = entry_idx + 1
                continue

        exit_price = close.iloc[exit_idx]
        exit_date = frame.index[exit_idx]
        ret = (exit_price / entry_price - 1) * 100
        trades.append({
            "symbol": symbol,
            "entry_date": entry_date.date().isoformat(),
            "exit_date": exit_date.date().isoformat(),
            "entry_price": round(float(entry_price), 2),
            "exit_price": round(float(exit_price), 2),
            "return_pct": round(float(ret), 2),
            "win": bool(ret > 0),
            "days_held": int(exit_idx - entry_idx),
            "exit_reason": "signal" if exit_idx < min(i + time_stop, n - 1) else "time_stop",
        })
        i = exit_idx + 1

    return trades


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--min-history", type=int, default=60)
    parser.add_argument("--stop-loss", type=float, default=-5.0)
    parser.add_argument("--time-stop", type=int, default=30)
    args = parser.parse_args()

    conn = sqlite3.connect(DATABASE, timeout=30)
    try:
        import json as _jp
        _pit = _jp.load(open(str(PROJECT_ROOT / "outputs" / "momentum" / "pit_universe.json")))
        _elig_pit = set()
        for _y,_syms in _pit.items():
            for _s in _syms:
                _elig_pit.add((_s,int(_y)))
        symbols = sorted({s for syms in _pit.values() for s in syms})
        if args.limit:
            symbols = symbols[:args.limit]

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
            trades = backtest_symbol(frame, sym, args.stop_loss, args.time_stop)
            all_trades.extend(trades)
            if idx % 500 == 0:
                print(f"Processed {idx}/{len(symbols)}", flush=True)
    finally:
        conn.close()

    if not all_trades:
        print("No trades generated.")
        return

    all_trades = [t for t in all_trades if (t.get('symbol'), int(str(t.get('entry_date','0000'))[:4])) in _elig_pit]
    df = pd.DataFrame(all_trades)
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_CSV, index=False)

    wins = int(df["win"].sum())
    total = len(df)
    print(f"\n=== Reverse-Engineered Strategy ===")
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
