#!/usr/bin/env python3
"""Reverse-engineer entry/exit timing.

For every symbol, identify significant up-moves (>=20% in 20 days) and
significant down-moves (<=-15% in 20 days). Record indicator values at the
start of each move. Compare distributions to find what distinguishes
move-starts from random days. Derive simple entry/exit rules.
"""
from __future__ import annotations

import argparse
import sqlite3

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"


def compute_rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    ag = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    al = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = ag / al.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def compute_atr(high, low, close, period=14):
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    return tr.rolling(period).mean()


def compute_indicators(df):
    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    volume = df["Volume"].astype(float)

    df = df.copy()
    df["rsi14"] = compute_rsi(close, 14)
    df["atr_pct"] = compute_atr(high, low, close, 14) / close * 100
    df["vol_ratio"] = volume / volume.rolling(20).mean()
    df["sma20"] = close.rolling(20).mean()
    df["sma200"] = close.rolling(200).mean()
    df["above_sma200"] = (close > df["sma200"]).astype(int)
    df["bb_width"] = (close.rolling(20).std() * 2) / df["sma20"] * 100
    df["range_pos"] = (close - low.rolling(20).min()) / (high.rolling(20).max() - low.rolling(20).min() + 1e-9) * 100
    df["volatility_10d"] = close.pct_change().rolling(10).std() * 100
    df["momentum_5d"] = close.pct_change(5) * 100
    df["momentum_10d"] = close.pct_change(10) * 100
    return df


def find_move_starts(df, threshold_up=20, threshold_down=-15, window=20):
    close = df["Close"].astype(float)
    fwd_ret = close.shift(-window) / close * 100 - 100

    up_starts = []
    down_starts = []
    n = len(df)
    for i in range(5, n - window - 1):
        if fwd_ret.iloc[i] >= threshold_up:
            local_min = close.iloc[max(0, i-5):i+1].min()
            if close.iloc[i] <= local_min * 1.02:
                up_starts.append(i)
        if fwd_ret.iloc[i] <= threshold_down:
            local_max = close.iloc[max(0, i-5):i+1].max()
            if close.iloc[i] >= local_max * 0.98:
                down_starts.append(i)
    return up_starts, down_starts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--min-history", type=int, default=250)
    parser.add_argument("--up-threshold", type=float, default=20.0)
    parser.add_argument("--down-threshold", type=float, default=-15.0)
    args = parser.parse_args()

    conn = sqlite3.connect(DATABASE, timeout=30)
    symbols = [r[0] for r in conn.execute(
        "SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol"
    ).fetchall()]
    if args.limit:
        symbols = symbols[:args.limit]

    up_records = []
    down_records = []
    random_records = []

    indicator_cols = ["rsi14", "atr_pct", "vol_ratio", "bb_width", "range_pos",
                      "volatility_10d", "momentum_5d", "momentum_10d",
                      "above_sma200"]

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

        df = compute_indicators(frame)
        up_starts, down_starts = find_move_starts(df, args.up_threshold, args.down_threshold)

        for i in up_starts:
            rec = {"symbol": sym, "type": "up"}
            for col in indicator_cols:
                rec[col] = df[col].iloc[i]
            up_records.append(rec)

        for i in down_starts:
            rec = {"symbol": sym, "type": "down"}
            for col in indicator_cols:
                rec[col] = df[col].iloc[i]
            down_records.append(rec)

        valid_idx = list(range(50, len(df) - 25))
        if len(valid_idx) > 5:
            sampled = np.random.choice(valid_idx, size=5, replace=False)
            for i in sampled:
                rec = {"symbol": sym, "type": "random"}
                for col in indicator_cols:
                    rec[col] = df[col].iloc[i]
                random_records.append(rec)

        if idx % 200 == 0:
            print(f"Processed {idx}/{len(symbols)}", flush=True)

    conn.close()

    up_df = pd.DataFrame(up_records)
    down_df = pd.DataFrame(down_records)
    rand_df = pd.DataFrame(random_records)

    print(f"\nUp-move starts: {len(up_df)}")
    print(f"Down-move starts: {len(down_df)}")
    print(f"Random samples: {len(rand_df)}")

    print("\n" + "="*80)
    print("INDICATOR COMPARISON: Up-move starts vs Random days")
    print("="*80)
    print(f"{'indicator':<22}{'up_mean':>10}{'rand_mean':>12}{'diff':>10}{'up_median':>12}{'rand_median':>13}")
    for col in indicator_cols:
        u = up_df[col].dropna()
        r = rand_df[col].dropna()
        if len(u) == 0 or len(r) == 0:
            continue
        print(f"{col:<22}{u.mean():>10.2f}{r.mean():>12.2f}{u.mean()-r.mean():>10.2f}{u.median():>12.2f}{r.median():>13.2f}")

    print("\n" + "="*80)
    print("INDICATOR COMPARISON: Down-move starts vs Random days")
    print("="*80)
    print(f"{'indicator':<22}{'down_mean':>11}{'rand_mean':>12}{'diff':>10}{'down_median':>13}{'rand_median':>13}")
    for col in indicator_cols:
        d = down_df[col].dropna()
        r = rand_df[col].dropna()
        if len(d) == 0 or len(r) == 0:
            continue
        print(f"{col:<22}{d.mean():>11.2f}{r.mean():>12.2f}{d.mean()-r.mean():>10.2f}{d.median():>13.2f}{r.median():>13.2f}")

    print("\n" + "="*80)
    print("DERIVED ENTRY/EXIT LOGIC")
    print("="*80)
    for col in indicator_cols:
        u = up_df[col].dropna()
        r = rand_df[col].dropna()
        d = down_df[col].dropna()
        if len(u) == 0 or len(r) == 0 or len(d) == 0:
            continue
        direction = "higher" if u.mean() > r.mean() else "lower"
        exit_dir = "higher" if d.mean() > r.mean() else "lower"
        print(f"  {col:<22}: entry={direction:>7} in up-moves (up={u.mean():>7.2f} vs rand={r.mean():>7.2f})  "
              f"| exit={exit_dir:>7} in down-moves (down={d.mean():>7.2f})")


if __name__ == "__main__":
    main()
