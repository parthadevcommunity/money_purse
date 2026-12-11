#!/usr/bin/env python3
"""Search combinations of entry factors to lift the V2-score-100 win rate.

For every entry where a stock's V2 momentum score == 100, we record a
feature vector (sector, market cap, index/sector trends, stock indicators)
and the trade outcome under the v2_drop exit rule. We then enumerate
subsets of candidate boolean filters and report those reaching a target
win rate with enough trades.

This demonstrates permutation/combination search over entry factors.
"""
from __future__ import annotations

import argparse
import itertools
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT
from market_analytics.momentum.backtest_momentum_reversal import _prepare_arrays, _backtest_arrays, _exit_index

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
OUTPUT_CSV = PROJECT_ROOT / "outputs" / "momentum" / "momentum_combo_entries.csv"
OUTPUT_SUMMARY = PROJECT_ROOT / "outputs" / "momentum" / "momentum_combo_summary.csv"


def index_trend_series(conn, ticker) -> pd.Series:
    if not ticker:
        return pd.Series(dtype=bool)
    rows = conn.execute(
        "SELECT trade_date, close FROM index_daily_prices WHERE index_ticker=? ORDER BY trade_date",
        (ticker,),
    ).fetchall()
    if not rows:
        return pd.Series(dtype=bool)
    df = pd.DataFrame(rows, columns=["date", "close"])
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    ema50 = df["close"].ewm(span=50, adjust=False).mean()
    trend = df["close"] > ema50
    return trend


def nearest_trend(trend: pd.Series, when: pd.Timestamp):
    if trend.empty:
        return None
    idx = trend.index.searchsorted(when, side="right") - 1
    if idx < 0:
        return None
    return bool(trend.iloc[idx])


def build_entries(conn, symbols, min_history, limit=None, exit_rule="v2_drop"):
    if limit:
        symbols = symbols[:limit]
    # Preload classifications + market cap.
    classifications = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT symbol, sector, sector_index FROM stock_classifications"
    ).fetchall()}
    cap_cats = {r[0]: r[1] for r in conn.execute(
        "SELECT symbol, category FROM market_cap_categories"
    ).fetchall()}

    # Latest growth metrics per symbol (annual fundamentals, static feature).
    growth_metrics = {}
    try:
        g_rows = conn.execute(
            "SELECT symbol, final_score, roe, eps_growth, revenue_growth "
            "FROM growth_scores "
            "WHERE snapshot_date=(SELECT MAX(snapshot_date) FROM growth_scores)"
        ).fetchall()
        for r in g_rows:
            growth_metrics[r[0]] = {
                "final_score": r[1], "roe": r[2],
                "eps_growth": r[3], "revenue_growth": r[4],
            }
    except Exception:
        growth_metrics = {}
    growth_scores = {k: v["final_score"] for k, v in growth_metrics.items()
                     if v["final_score"] is not None}
    if growth_scores:
        g_vals = sorted(growth_scores.values())
        g_thresh = g_vals[int(len(g_vals) * 0.75)] if g_vals else None
    else:
        g_thresh = None

    # Index trend cache.
    index_trends = {}
    def get_trend(ticker):
        if ticker not in index_trends:
            index_trends[ticker] = index_trend_series(conn, ticker)
        return index_trends[ticker]

    # Broad market trend (Nifty 100 proxy).
    broad_trend_series = get_trend("^CNX100")

    entries = []
    for idx, symbol in enumerate(symbols, 1):
        rows = conn.execute(
            "SELECT trade_date, open, high, low, close, volume FROM daily_prices "
            "WHERE symbol=? ORDER BY trade_date", (symbol,),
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
        if len(frame) < min_history:
            continue

        A = _prepare_arrays(frame)
        if A is None:
            continue
        dates = A["dates"]
        closes = A["closes"]
        sc = A["score"]
        # ema20/50 for stock-level trend
        ema20 = frame["Close"].astype(float).ewm(span=20, adjust=False).mean().to_numpy()
        ema50 = A["ema50"]
        rsi = None
        # compute rsi14 series
        close_s = frame["Close"].astype(float)
        delta = close_s.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        ag = gain.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
        al = loss.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
        rs = ag / al.replace(0, np.nan)
        rsi_series = (100 - (100 / (1 + rs))).to_numpy(dtype=float)
        atr_series = A["atr"]
        vol = frame["Volume"].astype(float)
        vol_ratio_series = (vol / vol.rolling(20).mean()).to_numpy(dtype=float)
        high52 = frame["High"].astype(float).rolling(252).max().to_numpy(dtype=float)
        pct_below = ((high52 - closes) / high52 * 100)

        sector, sector_index = classifications.get(symbol, (None, None))
        cap_cat = cap_cats.get(symbol, "Unclassified")
        sector_trend_series = get_trend(sector_index) if sector_index else pd.Series(dtype=bool)
        cap_index_ticker = {"Large Cap": "^CNX100", "Mid Cap": "NIFTYMIDCAP150.NS",
                            "Small Cap": "HDFCSML250.NS"}.get(cap_cat)
        cap_trend_series = get_trend(cap_index_ticker)

        # Walk entries.
        i = 0
        n = len(closes)
        while i < n:
            while i < n and sc[i] != 100:
                i += 1
            if i >= n:
                break
            entry_idx = i
            entry_date = dates[entry_idx]
            # run exit (v2_drop) to get outcome
            exit_idx = _exit_index(exit_rule, closes, A["ema20"], ema50, sc, atr_series, entry_idx, n)
            if exit_idx <= entry_idx:
                exit_idx = min(entry_idx + 1, n - 1)
                if exit_idx == entry_idx:
                    i = entry_idx + 1
                    continue
            ret = (closes[exit_idx] / closes[entry_idx] - 1) * 100
            win = bool(ret > 0)

            # Features (binary) at entry.
            rsi_val = rsi_series[entry_idx]
            atr_val = atr_series[entry_idx]
            volr = vol_ratio_series[entry_idx]
            pbelow = pct_below[entry_idx]
            features = {
                "symbol": symbol,
                "entry_date": entry_date.date().isoformat(),
                "return_pct": round(float(ret), 2),
                "win": win,
                "days_held": int(exit_idx - entry_idx),
                "sector": sector or "Unclassified",
                "market_cap": cap_cat,
                # binary filters
                "f_sector_index_up": nearest_trend(sector_trend_series, entry_date),
                "f_cap_index_up": nearest_trend(cap_trend_series, entry_date),
                "f_broad_market_up": nearest_trend(broad_trend_series, entry_date),
                "f_rsi_gt_60": bool(np.isfinite(rsi_val) and rsi_val > 60),
                "f_atr_lt_3": bool(np.isfinite(atr_val) and atr_val < 3),
                "f_vol_ratio_gt_1.5": bool(np.isfinite(volr) and volr > 1.5),
                "f_near_52w_high": bool(np.isfinite(pbelow) and pbelow <= 5),
                "f_close_gt_ema200": bool(np.isfinite(ema50[entry_idx]) and closes[entry_idx] > (frame["Close"].astype(float).rolling(200).mean().to_numpy()[entry_idx] if entry_idx >= 199 else np.nan)),
                "f_large_cap": cap_cat == "Large Cap",
                "f_mid_cap": cap_cat == "Mid Cap",
                "f_small_cap": cap_cat == "Small Cap",
                # growth features
                "f_has_growth": symbol in growth_scores,
                "f_growth_top_quartile": (symbol in growth_scores and g_thresh is not None
                                          and growth_scores[symbol] >= g_thresh),
                "f_growth_score_gt_60": (symbol in growth_scores
                                         and growth_scores[symbol] >= 60),
                # combined growth screen (video criteria)
                "f_growth_screen": (
                    symbol in growth_metrics and
                    growth_metrics[symbol].get("roe") is not None and
                    growth_metrics[symbol]["roe"] >= 15 and
                    growth_metrics[symbol].get("eps_growth") is not None and
                    growth_metrics[symbol]["eps_growth"] >= 10 and
                    growth_metrics[symbol].get("revenue_growth") is not None and
                    growth_metrics[symbol]["revenue_growth"] >= 15 and
                    cap_cat in ("Large Cap", "Mid Cap")
                ),
            }
            entries.append(features)
            i = exit_idx + 1

        if idx % 100 == 0:
            print(f"Processed {idx} symbols, {len(entries)} entries so far", flush=True)
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--min-history", type=int, default=200)
    parser.add_argument("--min-trades", type=int, default=30)
    parser.add_argument("--target-win", type=float, default=60.0)
    parser.add_argument("--max-combo-size", type=int, default=4)
    parser.add_argument("--split-date", default=None,
                        help="Hold out entries after this date (YYYY-MM-DD) for testing")
    parser.add_argument("--regime", choices=["all", "up", "down"], default="all",
                        help="Restrict entries to broad-market up/down regime")
    parser.add_argument("--exit-rule", default="v2_drop",
                        help="Exit rule used to label trade outcomes")
    args = parser.parse_args()

    conn = sqlite3.connect(DATABASE, timeout=30)
    try:
        symbols = [r[0] for r in conn.execute(
            "SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol"
        ).fetchall()]
        entries = build_entries(conn, symbols, args.min_history, args.limit, args.exit_rule)
    finally:
        conn.close()

    if not entries:
        print("No entries generated.")
        return

    df = pd.DataFrame(entries)
    if args.regime == "up":
        df = df[df["f_broad_market_up"] == True].copy()
    elif args.regime == "down":
        df = df[df["f_broad_market_up"] == False].copy()
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_CSV, index=False)
    print(f"Total entries: {len(df)}  base win rate: {df['win'].mean()*100:.1f}%  regime={args.regime}")

    # Train/test split for out-of-sample validation.
    if args.split_date:
        split_date = args.split_date
    else:
        split_date = df["entry_date"].sort_values().iloc[len(df) // 2]
    train_df = df[df["entry_date"] <= split_date].copy()
    test_df = df[df["entry_date"] > split_date].copy()
    print(f"Split date: {split_date}  train={len(train_df)}  test={len(test_df)}")
    search_df = train_df if len(test_df) > 0 else df

    filter_cols = [c for c in df.columns if c.startswith("f_")]
    print(f"Candidate filters: {filter_cols}")

    # Single-factor win rates.
    print("\n=== Single-factor win rates (min %d trades) ===" % args.min_trades)
    single = []
    for col in filter_cols:
        sub = search_df[search_df[col] == True]
        if len(sub) < args.min_trades:
            continue
        wr = sub["win"].mean() * 100
        single.append((col, len(sub), round(wr, 1)))
    single.sort(key=lambda x: -x[2])
    for col, n, wr in single:
        print(f"  {col:<28} trades={n:>5}  win={wr:>5}%")

    # Enumerate combinations.
    best = []
    for size in range(1, args.max_combo_size + 1):
        for combo in itertools.combinations(filter_cols, size):
            mask = pd.Series(True, index=search_df.index)
            for col in combo:
                mask &= search_df[col] == True
            sub = search_df[mask]
            if len(sub) < args.min_trades:
                continue
            wr = sub["win"].mean() * 100
            if wr >= args.target_win:
                best.append((combo, len(sub), round(wr, 1)))

    best.sort(key=lambda x: (-x[2], -x[1]))
    print(f"\n=== Combinations reaching >= {args.target_win}% win (min {args.min_trades} trades) ===")
    print(f"Found {len(best)}")
    for combo, n, wr in best[:30]:
        print(f"  win={wr:>5}%  trades={n:>5}  filters={combo}")

    # Also report top 15 by win rate regardless of target.
    allcombos = []
    for size in range(1, args.max_combo_size + 1):
        for combo in itertools.combinations(filter_cols, size):
            mask = pd.Series(True, index=search_df.index)
            for col in combo:
                mask &= search_df[col] == True
            sub = search_df[mask]
            if len(sub) < args.min_trades:
                continue
            wr = sub["win"].mean() * 100
            allcombos.append((combo, len(sub), round(wr, 1)))
    allcombos.sort(key=lambda x: (-x[2], -x[1]))
    print("\n=== Top 15 combinations by win rate ===")
    for combo, n, wr in allcombos[:15]:
        print(f"  win={wr:>5}%  trades={n:>5}  filters={combo}")

    # Out-of-sample validation on held-out test set.
    if len(test_df) > 0:
        print(f"\n=== Out-of-sample validation (test set, n={len(test_df)}) ===")
        print(f"{'train_win':>9}{'test_win':>9}{'train_n':>9}{'test_n':>9}  filters")
        val_rows = []
        for combo, tr_n, tr_wr in allcombos[:15]:
            mask = pd.Series(True, index=test_df.index)
            for col in combo:
                mask &= test_df[col] == True
            sub = test_df[mask]
            te_n = len(sub)
            te_wr = round(sub["win"].mean() * 100, 1) if te_n > 0 else float("nan")
            print(f"{tr_wr:>9}{te_wr:>9}{tr_n:>9}{te_n:>9}  {combo}")
            val_rows.append({"combo": " & ".join(combo), "train_trades": tr_n,
                            "train_win_pct": tr_wr, "test_trades": te_n,
                            "test_win_pct": te_wr})
        val_df = pd.DataFrame(val_rows)
        val_path = OUTPUT_CSV.parent / "momentum_combo_validation.csv"
        val_df.to_csv(val_path, index=False)
        print(f"Saved validation: {val_path}")

    summary = pd.DataFrame([
        {"combo": " & ".join(c), "trades": n, "win_rate_pct": wr}
        for c, n, wr in allcombos
    ])
    summary.to_csv(OUTPUT_SUMMARY, index=False)
    print(f"\nSaved entries: {OUTPUT_CSV}")
    print(f"Saved summary: {OUTPUT_SUMMARY}")


if __name__ == "__main__":
    main()
