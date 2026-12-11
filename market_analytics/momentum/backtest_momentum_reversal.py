#!/usr/bin/env python3
"""Backtest a trend-following momentum strategy.

Entry:  a stock's V2 momentum score reaches 100 (all 8 rules pass).
Exit:   trend reversal, defined as the close falling below its EMA50
        (the same EMA50 that the entry rule requires price to be above).
        Also exits at the end of the available price history.

Reports per-trade results and aggregate statistics (win rate, average
return, average holding period, number of trades).
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
OUTPUT_DIR = PROJECT_ROOT / "outputs" / "momentum"
OUTPUT_CSV = OUTPUT_DIR / "momentum_reversal_trades.csv"


def v2_score_series(frame: pd.DataFrame) -> pd.Series:
    """Compute the V2 momentum score (0..100) for every day in ``frame``."""
    close = frame["Close"].astype(float)
    high = frame["High"].astype(float)
    low = frame["Low"].astype(float)
    volume = frame["Volume"].astype(float)

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()

    prev_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    atr14_pct = true_range.rolling(14).mean() / close * 100

    high52 = high.rolling(252).max()
    pct_below_high = (high52 - close) / high52 * 100
    near_high = (close >= high52) | pct_below_high.between(0, 20, inclusive="both")

    typical = (high + low + close) / 3
    typical_sma20 = typical.rolling(20).mean()
    mean_deviation20 = typical.rolling(20).apply(
        lambda values: np.mean(np.abs(values - np.mean(values))), raw=True
    )
    cci = (typical - typical_sma20) / (0.015 * mean_deviation20)
    cci_rising = cci.rolling(20).apply(
        lambda values: float(np.polyfit(np.arange(len(values)), values, 1)[0]) > 0
        if np.isfinite(values).all() and len(values) > 1
        else False,
        raw=True,
    )

    volume_above20 = volume > volume.rolling(20).mean()
    volume2_above5 = volume.rolling(2).mean() > volume.rolling(5).mean()

    score = (
        (close > ema50).astype(int) * 10
        + (close > ema20).astype(int) * 10
        + (ema20 > ema50).astype(int) * 20
        + near_high.fillna(False).astype(int) * 30
        + (atr14_pct < 3).fillna(False).astype(int) * 10
        + cci_rising.fillna(False).astype(int) * 10
        + volume_above20.fillna(False).astype(int) * 5
        + volume2_above5.fillna(False).astype(int) * 5
    )
    # Attach EMA50 for the exit rule.
    score = score.astype(int)
    return score, ema50


EXIT_RULES = ("ema50_single", "ema50_two", "ema20_cross", "v2_drop", "time_20", "trailing_atr")


def _exit_index(rule: str, closes, ema20, ema50, sc, atr, entry_idx, n) -> int:
    """Return the exit index for a given entry under ``rule``."""
    if rule == "ema50_single":
        j = entry_idx + 1
        while j < n and not (np.isfinite(ema50[j]) and closes[j] < ema50[j]):
            j += 1
        return min(j, n - 1)
    if rule == "ema50_two":
        j = entry_idx + 1
        while j < n:
            if (np.isfinite(ema50[j]) and closes[j] < ema50[j]
                    and j > 0 and np.isfinite(ema50[j-1]) and closes[j-1] < ema50[j-1]):
                break
            j += 1
        return min(j, n - 1)
    if rule == "ema20_cross":
        j = entry_idx + 1
        while j < n and not (np.isfinite(ema20[j]) and closes[j] < ema20[j]):
            j += 1
        return min(j, n - 1)
    if rule == "v2_drop":
        j = entry_idx + 1
        while j < n and sc[j] >= 75:
            j += 1
        return min(j, n - 1)
    if rule == "time_20":
        return min(entry_idx + 20, n - 1)
    if rule == "trailing_atr":
        atr_entry = atr[entry_idx] if np.isfinite(atr[entry_idx]) else np.nan
        stop_dist = (2.0 * atr_entry) if np.isfinite(atr_entry) else np.nan
        peak = closes[entry_idx]
        j = entry_idx + 1
        while j < n:
            if closes[j] > peak:
                peak = closes[j]
            if np.isfinite(stop_dist) and closes[j] < (peak - stop_dist):
                break
            j += 1
        return min(j, n - 1)
    raise ValueError(f"unknown exit rule: {rule}")


def _prepare_arrays(frame: pd.DataFrame):
    """Compute V2 score and helper series once per symbol. Returns None if insufficient."""
    frame = frame.sort_index()
    if len(frame) < 200:
        return None
    score, ema50 = v2_score_series(frame)
    close = frame["Close"].astype(float)
    ema20 = close.ewm(span=20, adjust=False).mean()
    high = frame["High"].astype(float)
    low = frame["Low"].astype(float)
    prev_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    atr14 = true_range.rolling(14).mean()
    return {
        "frame": frame,
        "dates": frame.index,
        "closes": close.to_numpy(dtype=float),
        "ema20": ema20.to_numpy(dtype=float),
        "ema50": ema50.to_numpy(dtype=float),
        "score": score.to_numpy(dtype=int),
        "atr": atr14.to_numpy(dtype=float),
    }


def _backtest_arrays(symbol: str, A: dict, rule: str) -> list[dict]:
    dates = A["dates"]
    closes = A["closes"]
    ema20_arr = A["ema20"]
    ema50_arr = A["ema50"]
    sc = A["score"]
    atr_arr = A["atr"]
    n = len(closes)
    trades = []
    i = 0

    while i < n:
        while i < n and sc[i] != 100:
            i += 1
        if i >= n:
            break
        entry_idx = i
        entry_price = closes[entry_idx]
        entry_date = dates[entry_idx].date().isoformat()

        exit_idx = _exit_index(rule, closes, ema20_arr, ema50_arr, sc, atr_arr, entry_idx, n)
        if exit_idx <= entry_idx:
            exit_idx = min(entry_idx + 1, n - 1)
            if exit_idx == entry_idx:
                i = entry_idx + 1
                continue

        exit_price = closes[exit_idx]
        exit_date = dates[exit_idx].date().isoformat()
        ret_pct = (exit_price / entry_price - 1) * 100
        reversed_exit = (
            np.isfinite(ema50_arr[exit_idx]) and closes[exit_idx] < ema50_arr[exit_idx]
        )
        trades.append(
            {
                "symbol": symbol,
                "rule": rule,
                "entry_date": entry_date,
                "exit_date": exit_date,
                "entry_price": round(float(entry_price), 2),
                "exit_price": round(float(exit_price), 2),
                "return_pct": round(float(ret_pct), 2),
                "days_held": int(exit_idx - entry_idx),
                "win": bool(ret_pct > 0),
                "exit_reason": "reversal" if reversed_exit else "end_of_data_or_rule",
            }
        )
        i = exit_idx + 1
    return trades


def _load_frames(connection, symbols, min_history):
    frames = {}
    for symbol in symbols:
        rows = connection.execute(
            "SELECT trade_date, open, high, low, close, volume FROM daily_prices "
            "WHERE symbol=? ORDER BY trade_date",
            (symbol,),
        ).fetchall()
        if not rows:
            continue
        frame = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
        frame["Date"] = pd.to_datetime(frame["Date"])
        frame = frame.set_index("Date")
        for col in ("Open", "High", "Low", "Close"):
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
        frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce").fillna(0)
        frame = frame[frame["Volume"] > 0]
        if len(frame) < min_history:
            continue
        frames[symbol] = frame
    return frames


def _summarise(df: pd.DataFrame) -> dict:
    total = len(df)
    wins = int(df["win"].sum()) if total else 0
    return {
        "trades": total,
        "win_rate_pct": round(wins / total * 100, 1) if total else 0.0,
        "avg_return_pct": round(float(df["return_pct"].mean()), 2) if total else 0.0,
        "median_return_pct": round(float(df["return_pct"].median()), 2) if total else 0.0,
        "avg_hold_days": round(float(df["days_held"].mean()), 1) if total else 0.0,
        "best_pct": round(float(df["return_pct"].max()), 2) if total else 0.0,
        "worst_pct": round(float(df["return_pct"].min()), 2) if total else 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="Limit number of symbols (for testing)")
    parser.add_argument("--min-history", type=int, default=200)
    parser.add_argument("--rule", default="ema50_single", choices=EXIT_RULES,
                        help="Exit rule for single-run mode")
    parser.add_argument("--compare", action="store_true",
                        help="Run all exit rules and print a comparison table")
    args = parser.parse_args()

    connection = sqlite3.connect(DATABASE, timeout=30)
    try:
        import json as _jp
        _pit = _jp.load(open(str(PROJECT_ROOT / "outputs" / "momentum" / "pit_universe.json")))
        _elig_pit = set()
        for _y,_syms in _pit.items():
            for _s in _syms:
                _elig_pit.add((_s,int(_y)))
        symbols = sorted({s for syms in _pit.values() for s in syms})
        if args.limit:
            symbols = symbols[: args.limit]
        frames = _load_frames(connection, symbols, args.min_history)
    finally:
        connection.close()

    prepared = {sym: _prepare_arrays(fr) for sym, fr in frames.items()}
    prepared = {sym: A for sym, A in prepared.items() if A is not None}

    rules = EXIT_RULES if args.compare else (args.rule,)
    summaries = {}
    for rule in rules:
        all_trades = []
        for symbol, A in prepared.items():
            all_trades.extend(_backtest_arrays(symbol, A, rule))
        all_trades = [t for t in all_trades if (t.get('symbol'), int(str(t.get('entry_date','0000'))[:4])) in _elig_pit]
        df = pd.DataFrame(all_trades) if all_trades else pd.DataFrame()
        summaries[rule] = (_summarise(df), df)
        if not args.compare:
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            out = OUTPUT_DIR / f"momentum_reversal_trades_{rule}.csv"
            if not df.empty:
                df.to_csv(out, index=False)
            s = summaries[rule][0]
            print("\n=== Momentum reversal backtest (exit: %s) ===" % rule)
            print(f"Trades:        {s['trades']}")
            print(f"Wins:          {s['trades'] and int(s['win_rate_pct']/100*s['trades'])} ({s['win_rate_pct']}%)")
            print(f"Avg return:    {s['avg_return_pct']}%")
            print(f"Median return: {s['median_return_pct']}%")
            print(f"Avg hold days: {s['avg_hold_days']}")
            print(f"Best / worst:  {s['best_pct']}% / {s['worst_pct']}%")
            print(f"Saved:         {out}")

    if args.compare:
        print("\n=== Exit-rule comparison (entry: V2 score == 100) ===")
        print(f"{'rule':<16}{'trades':>8}{'win%':>8}{'avg%':>9}{'med%':>9}{'hold':>7}{'best%':>9}{'worst%':>9}")
        for rule in rules:
            s = summaries[rule][0]
            print(f"{rule:<16}{s['trades']:>8}{s['win_rate_pct']:>8}{s['avg_return_pct']:>9}{s['median_return_pct']:>9}{s['avg_hold_days']:>7}{s['best_pct']:>9}{s['worst_pct']:>9}")
        # Save the best-by-avg-return rule's trades.
        best = max(rules, key=lambda r: summaries[r][0]["avg_return_pct"])
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        if not summaries[best][1].empty:
            summaries[best][1].to_csv(OUTPUT_DIR / "momentum_reversal_trades.csv", index=False)
        print(f"\nBest by avg return: {best} -> saved to momentum_reversal_trades.csv")


if __name__ == "__main__":
    main()
