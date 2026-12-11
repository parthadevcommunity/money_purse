#!/usr/bin/env python3
"""Stack technical filters on top of the growth-screened stocks to reach 60% win.

Universe: the 19 growth-screened stocks (ROE>=15, EPS growth>=10, revenue
growth>=15, market cap large/mid). Entry: V2 score == 100. Tests
combinations of additional technical filters + multiple exit rules.
"""
from __future__ import annotations

import argparse
import itertools
import sqlite3

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT
from market_analytics.momentum.backtest_momentum_reversal import _prepare_arrays, _exit_index

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"

GROWTH_SCREENED = [
    "KALYANKJIL", "LAURUSLABS", "COFORGE", "MCX", "INDHOTEL", "UNOMINDA",
    "RADICO", "PERSISTENT", "LODHA", "TVSMOTOR", "ANTHEM", "BAJFINANCE",
    "SOLARINDS", "TITAN", "EICHERMOT", "ZYDUSLIFE", "M&M", "CHOLAFIN",
    "BHARTIARTL",
]

EXIT_RULES = ["v2_drop", "ema20_cross", "trailing_atr", "time_20", "ema50_single"]


def index_trend(conn, ticker, asof):
    if not ticker:
        return None
    rows = conn.execute(
        "SELECT trade_date, close FROM index_daily_prices WHERE index_ticker=? ORDER BY trade_date",
        (ticker,),
    ).fetchall()
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["date", "close"])
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    ema = df["close"].ewm(span=50, adjust=False).mean()
    trend = df["close"] > ema
    idx = trend.index.searchsorted(asof, side="right") - 1
    if idx < 0:
        return None
    return bool(trend.iloc[idx])


def build_entries(conn, symbols, exit_rule):
    # classifications
    cap_cats = {r[0]: r[1] for r in conn.execute(
        "SELECT symbol, category FROM market_cap_categories"
    ).fetchall()}
    cls = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT symbol, sector, sector_index FROM stock_classifications"
    ).fetchall()}

    cap_index_map = {"Large Cap": "^CNX100", "Mid Cap": "NIFTYMIDCAP150.NS",
                     "Small Cap": "HDFCSML250.NS"}
    broad_trend_series_cache = {}

    def get_trend(ticker, asof):
        if ticker not in broad_trend_series_cache:
            rows = conn.execute(
                "SELECT trade_date, close FROM index_daily_prices WHERE index_ticker=? ORDER BY trade_date",
                (ticker,),
            ).fetchall()
            if not rows:
                broad_trend_series_cache[ticker] = None
                return None
            df = pd.DataFrame(rows, columns=["date", "close"])
            df["date"] = pd.to_datetime(df["date"])
            df = df.set_index("date").sort_index()
            ema = df["close"].ewm(span=50, adjust=False).mean()
            broad_trend_series_cache[ticker] = (df["close"] > ema)
        trend = broad_trend_series_cache[ticker]
        if trend is None:
            return None
        idx = trend.index.searchsorted(asof, side="right") - 1
        if idx < 0:
            return None
        return bool(trend.iloc[idx])

    entries = []
    for sym in symbols:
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
        A = _prepare_arrays(frame)
        if A is None:
            continue

        dates = A["dates"]
        closes = A["closes"]
        sc = A["score"]
        ema20 = A["ema20"]
        ema50 = A["ema50"]
        atr = A["atr"]
        n = len(closes)

        # RSI
        close_s = frame["Close"].astype(float)
        delta = close_s.diff()
        gain = delta.clip(lower=0)
        loss = (-delta).clip(lower=0)
        ag = gain.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
        al = loss.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
        rs = ag / al.replace(0, np.nan)
        rsi_series = (100 - 100/(1+rs)).to_numpy(dtype=float)

        vol = frame["Volume"].astype(float)
        vol_ratio_series = (vol / vol.rolling(20).mean()).to_numpy(dtype=float)

        high52 = frame["High"].astype(float).rolling(252).max().to_numpy(dtype=float)
        pct_below = (high52 - closes) / high52 * 100

        sma200_series = frame["Close"].astype(float).rolling(200).mean().to_numpy(dtype=float)

        cap = cap_cats.get(sym, "Small Cap")
        sector, sector_index = cls.get(sym, (None, None))

        i = 0
        while i < n:
            while i < n and sc[i] != 100:
                i += 1
            if i >= n:
                break
            entry_idx = i
            entry_date = dates[entry_idx]
            exit_idx = _exit_index(exit_rule, closes, ema20, ema50, sc, atr, entry_idx, n)
            if exit_idx <= entry_idx:
                exit_idx = min(entry_idx + 1, n - 1)
                if exit_idx == entry_idx:
                    i = entry_idx + 1
                    continue
            ret = (closes[exit_idx] / closes[entry_idx] - 1) * 100
            win = bool(ret > 0)

            rsi_val = rsi_series[entry_idx]
            volr = vol_ratio_series[entry_idx]
            pbelow = pct_below[entry_idx]
            sma200_val = sma200_series[entry_idx]
            atr_val = atr[entry_idx]

            entry_features = {
                "symbol": sym,
                "entry_date": entry_date.date().isoformat(),
                "return_pct": round(float(ret), 2),
                "win": win,
                "days_held": int(exit_idx - entry_idx),
                # technical filters
                "f_rsi_gt_60": bool(np.isfinite(rsi_val) and rsi_val > 60),
                "f_vol_ratio_gt_1.5": bool(np.isfinite(volr) and volr > 1.5),
                "f_near_52w_high": bool(np.isfinite(pbelow) and pbelow <= 5),
                "f_atr_lt_3": bool(np.isfinite(atr_val) and atr_val < 3),
                "f_close_gt_sma200": bool(np.isfinite(sma200_val) and closes[entry_idx] > sma200_val),
                "f_cap_index_up": get_trend(cap_index_map.get(cap), entry_date),
                "f_sector_index_up": get_trend(sector_index, entry_date),
                "f_broad_market_up": get_trend("^CNX100", entry_date),
            }
            entries.append(entry_features)
            i = exit_idx + 1

    return entries


def run_search(entries, exit_rule, min_trades, target):
    df = pd.DataFrame(entries)
    if df.empty:
        return [], df
    filter_cols = [c for c in df.columns if c.startswith("f_")]
    allcombos = []
    for size in range(1, 5):
        for combo in itertools.combinations(filter_cols, size):
            mask = pd.Series(True, index=df.index)
            for col in combo:
                mask &= df[col] == True
            sub = df[mask]
            if len(sub) < min_trades:
                continue
            wr = sub["win"].mean() * 100
            allcombos.append((combo, len(sub), round(wr, 1)))
    allcombos.sort(key=lambda x: (-x[2], -x[1]))
    hits = [c for c in allcombos if c[2] >= target]
    return hits, allcombos, df


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-trades", type=int, default=10)
    parser.add_argument("--target", type=float, default=60.0)
    args = parser.parse_args()

    conn = sqlite3.connect(DATABASE, timeout=30)
    try:
        for er in EXIT_RULES:
            entries = build_entries(conn, GROWTH_SCREENED, er)
            hits, allcombos, df = run_search(entries, er, args.min_trades, args.target)
            base_wr = df["win"].mean() * 100 if not df.empty else 0
            print(f"\n{'='*60}")
            print(f"Exit rule: {er}  |  entries: {len(df)}  |  base win: {base_wr:.1f}%")
            print(f"{'='*60}")
            if hits:
                print(f"  >>> {len(hits)} combos >= {args.target}% <<<")
                for combo, n, wr in hits[:10]:
                    print(f"      win={wr:>5}%  trades={n:>3}  {combo}")
            else:
                print(f"  No combos >= {args.target}%")
            if allcombos:
                print("  Top 5:")
                for combo, n, wr in allcombos[:5]:
                    print(f"      win={wr:>5}%  trades={n:>3}  {combo}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
