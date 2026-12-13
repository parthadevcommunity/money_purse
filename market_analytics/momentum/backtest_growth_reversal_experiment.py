#!/usr/bin/env python3
"""Parameterized growth-reversal experiment runner."""
from __future__ import annotations
import argparse, sqlite3, sys
import pandas as pd
import numpy as np
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "nse_stock_prices.sqlite3"


def compute_rsi(close, period=14):
    delta = close.diff(); gain = delta.clip(lower=0); loss = (-delta).clip(lower=0)
    ag = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    al = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = ag / al.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _price_momentum_ok(conn, sym):
    rows = conn.execute("SELECT close FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
    closes = [r[0] for r in rows if r[0] is not None]
    if len(closes) < 200: return False
    s = pd.Series(closes, dtype=float)
    sma200 = s.rolling(200).mean().iloc[-1]
    if pd.isna(sma200) or s.iloc[-1] <= sma200: return False
    if len(closes) < 126: return False
    mom6 = s.iloc[-1] / s.iloc[-126] - 1
    if mom6 < 0.10: return False
    return True


def get_growth_screened_symbols(conn):
    cap_cats = {r[0]: r[1] for r in conn.execute("SELECT symbol, category FROM market_cap_categories").fetchall()}
    snap = conn.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
    rows = conn.execute("SELECT symbol, roe, eps_growth, revenue_growth FROM growth_scores WHERE snapshot_date=?", (snap,)).fetchall()
    fii_available = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='fii_holdings'").fetchone()[0] > 0
    fii_change = {}
    if fii_available:
        for sym in [r[0] for r in rows]:
            fii_rows = conn.execute("SELECT fii_pct FROM fii_holdings WHERE symbol=? ORDER BY period_end DESC LIMIT 4", (sym,)).fetchall()
            if len(fii_rows) >= 2 and fii_rows[0][0] is not None:
                base_idx = 2 if (len(fii_rows) >= 3 and fii_rows[2][0] is not None) else 1
                if fii_rows[base_idx][0] is not None:
                    fii_change[sym] = fii_rows[0][0] - fii_rows[base_idx][0]
    screened = []
    for sym, roe, eps_g, rev_g in rows:
        if cap_cats.get(sym, "Small Cap") == "Small Cap": continue
        if roe is None or roe < 15: continue
        if eps_g is None or eps_g < 10: continue
        if rev_g is None or rev_g < 15: continue
        if sym in fii_change and fii_change[sym] < 0: continue
        if not _price_momentum_ok(conn, sym): continue
        screened.append(sym)
    return screened


def backtest_symbol(frame, args, eligible_entry_dates=None):
    frame = frame.sort_index()
    if len(frame) < 60: return []
    close = frame["Close"].astype(float); high = frame["High"].astype(float); low = frame["Low"].astype(float)
    ema50 = close.ewm(span=50, adjust=False).mean()
    sma200 = close.rolling(200).mean()
    rsi = compute_rsi(close, 14)
    range_pos = (close - low.rolling(20).min()) / (high.rolling(20).max() - low.rolling(20).min() + 1e-9) * 100
    mom5 = close.pct_change(5) * 100; mom10 = close.pct_change(10) * 100
    trades = []; n = len(frame); i = 0
    while i < n:
        if i < args.min_listing:
            i += 1; continue
        if eligible_entry_dates is not None and frame.index[i].strftime("%Y-%m-%d") not in eligible_entry_dates:
            i += 1; continue
        while i < n:
            if i < args.min_listing:
                i += 1; continue
            if eligible_entry_dates is not None and frame.index[i].strftime("%Y-%m-%d") not in eligible_entry_dates:
                i += 1; continue
            if (pd.notna(rsi.iloc[i]) and rsi.iloc[i] < args.rsi_entry and
                    pd.notna(range_pos.iloc[i]) and range_pos.iloc[i] < args.range_pos_entry and
                    pd.notna(mom10.iloc[i]) and mom10.iloc[i] < args.mom10_entry):
                if args.require_ema50 and not (pd.notna(ema50.iloc[i]) and close.iloc[i] > ema50.iloc[i]):
                    i += 1; continue
                if args.require_ema20 and not (pd.notna(ema50.iloc[i]) and pd.notna(close.ewm(span=20, adjust=False).mean().iloc[i]) and close.ewm(span=20, adjust=False).mean().iloc[i] > ema50.iloc[i]):
                    i += 1; continue
                if args.entry_above_sma200 and not (pd.notna(sma200.iloc[i]) and close.iloc[i] > sma200.iloc[i]):
                    i += 1; continue
                break
            i += 1
        if i >= n: break
        entry_price = close.iloc[i]
        exit_idx = None; exit_reason = "time_stop"
        _end = n if args.max_hold is None else min(i + args.max_hold + 1, n)
        for j in range(i + 1, _end):
            ret_now = (close.iloc[j] / entry_price - 1) * 100
            if args.stop_loss is not None and ret_now <= args.stop_loss:
                exit_idx = j; exit_reason = "stop_loss"; break
            if args.early_exit == "sma200" and pd.notna(sma200.iloc[j]) and close.iloc[j] < sma200.iloc[j]:
                exit_idx = j; exit_reason = "trend_reversal"; break
            if args.early_exit == "ema50" and pd.notna(ema50.iloc[j]) and close.iloc[j] < ema50.iloc[j]:
                exit_idx = j; exit_reason = "trend_reversal"; break
            if args.early_exit == "mom_bad" and pd.notna(mom5.iloc[j]) and mom5.iloc[j] < args.mom_bad_threshold:
                exit_idx = j; exit_reason = "bad_momentum"; break
            if ((j - i) >= args.min_hold and pd.notna(rsi.iloc[j]) and rsi.iloc[j] > args.exit_rsi and
                    pd.notna(range_pos.iloc[j]) and range_pos.iloc[j] > 55 and
                    pd.notna(mom5.iloc[j]) and mom5.iloc[j] > 0):
                exit_idx = j; exit_reason = "signal"; break
        if exit_idx is None:
            if args.max_hold is None:
                exit_idx = n - 1; exit_reason = "end_of_data"
            else:
                exit_idx = min(i + args.max_hold, n - 1); exit_reason = "time_stop"
            if exit_idx <= i:
                i += 1; continue
        exit_price = close.iloc[exit_idx]
        ret = (exit_price / entry_price - 1) * 100
        days = int(exit_idx - i)
        trades.append({"symbol": None, "entry_date": frame.index[i].strftime("%Y-%m-%d"), "exit_date": frame.index[exit_idx].strftime("%Y-%m-%d"), "entry_price": round(float(entry_price), 2), "exit_price": round(float(exit_price), 2), "return_pct": round(ret, 2), "days_held": days, "exit_reason": exit_reason, "win": "WIN" if ret > 0 else "LOSS"})
        i = exit_idx + 1
    return trades


def pit_eligible_dates(conn, sym, frame, cap_cats):
    """Return set of entry dates (YYYY-MM-DD) where the growth screen holds
    using only data available on or before each date. Never use current-year
    growth data for an older trade."""
    eligible = set()
    if cap_cats.get(sym, "Small Cap") == "Small Cap":
        return eligible
    fin_rows = conn.execute("SELECT financial_year, revenue, eps, roe FROM growth_financials WHERE symbol=? ORDER BY financial_year", (sym,)).fetchall()
    fin_by_year = {r[0]: r for r in fin_rows}
    fii_rows = conn.execute("SELECT period_end, fii_pct FROM fii_holdings WHERE symbol=? ORDER BY period_end", (sym,)).fetchall()
    close = frame["Close"].astype(float)
    sma200 = close.rolling(200).mean()
    for i in range(len(frame)):
        if i < 200:
            continue
        as_of = frame.index[i]
        c = close.iloc[i]
        s200 = sma200.iloc[i]
        if pd.isna(s200) or c <= s200:
            continue
        if i < 126:
            continue
        mom6 = c / close.iloc[i-126] - 1
        if mom6 < 0.10:
            continue
        max_fy = as_of.year - 1
        cur = fin_by_year.get(str(max_fy))
        prev = fin_by_year.get(str(max_fy-1))
        if not cur or not prev:
            continue
        roe = cur[3]
        rev_cur = cur[1]; rev_prev = prev[1]
        eps_cur = cur[2]; eps_prev = prev[2]
        if roe is None or roe < 15:
            continue
        if rev_prev in (None, 0) or rev_cur is None:
            continue
        if (rev_cur - rev_prev) / rev_prev < 0.15:
            continue
        if eps_prev in (None, 0) or eps_cur is None:
            continue
        if (eps_cur - eps_prev) / eps_prev < 0.10:
            continue
        as_of_str = as_of.strftime("%Y-%m-%d")
        eligible_fii = [r for r in fii_rows if r[0] <= as_of_str]
        if len(eligible_fii) >= 2 and eligible_fii[-1][1] is not None:
            base_idx = 2 if (len(eligible_fii) >= 3 and eligible_fii[-3][1] is not None) else 1
            base_value = eligible_fii[-1 - base_idx][1]
            if base_value is not None and eligible_fii[-1][1] < base_value:
                continue
        eligible.add(as_of_str)
    return eligible


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--label", default="experiment")
    p.add_argument("--min-listing", type=int, default=252)
    p.add_argument("--min-hold", type=int, default=0)
    p.add_argument("--max-hold", type=int, default=None)
    p.add_argument("--rsi-entry", type=float, default=45)
    p.add_argument("--range-pos-entry", type=float, default=30)
    p.add_argument("--mom10-entry", type=float, default=0)
    p.add_argument("--require-ema50", action="store_true")
    p.add_argument("--require-ema20", action="store_true")
    p.add_argument("--entry-above-sma200", action="store_true")
    p.add_argument("--exit-rsi", type=float, default=50)
    p.add_argument("--early-exit", choices=["none", "sma200", "ema50", "mom_bad"], default="none")
    p.add_argument("--mom-bad-threshold", type=float, default=-15)
    p.add_argument("--stop-loss", type=float, default=None)
    args = p.parse_args()

    conn = sqlite3.connect(DB)
    cap_cats = {r[0]: r[1] for r in conn.execute("SELECT symbol, category FROM market_cap_categories").fetchall()}
    snap = conn.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
    rows = conn.execute("SELECT symbol, roe, eps_growth, revenue_growth FROM growth_scores WHERE snapshot_date=?", (snap,)).fetchall()
    symbols = []
    for sym, roe, eps_g, rev_g in rows:
        if cap_cats.get(sym, "Small Cap") == "Small Cap": continue
        if roe is None or roe < 15: continue
        if eps_g is None or eps_g < 10: continue
        if rev_g is None or rev_g < 15: continue
        symbols.append(sym)

    def pit_eligible_dates(sym, frame):
        eligible = set()
        if cap_cats.get(sym, "Small Cap") == "Small Cap":
            return eligible
        fin_rows = conn.execute("SELECT financial_year, revenue, eps, roe FROM growth_financials WHERE symbol=? ORDER BY financial_year", (sym,)).fetchall()
        fin_by_year = {r[0]: r for r in fin_rows}
        fii_rows = conn.execute("SELECT period_end, fii_pct FROM fii_holdings WHERE symbol=? ORDER BY period_end", (sym,)).fetchall()
        close = frame["Close"].astype(float)
        sma200 = close.rolling(200).mean()
        for i in range(len(frame)):
            if i < 200: continue
            as_of = frame.index[i]
            c = close.iloc[i]
            s200 = sma200.iloc[i]
            if pd.isna(s200) or c <= s200: continue
            if i < 126: continue
            mom6 = c / close.iloc[i-126] - 1
            if mom6 < 0.10: continue
            max_fy = as_of.year - 1
            cur = fin_by_year.get(str(max_fy))
            prev = fin_by_year.get(str(max_fy-1))
            if not cur or not prev: continue
            roe = cur[3]
            rev_cur = cur[1]; rev_prev = prev[1]
            eps_cur = cur[2]; eps_prev = prev[2]
            if roe is None or roe < 15: continue
            if rev_prev in (None, 0) or rev_cur is None: continue
            if (rev_cur - rev_prev) / rev_prev < 0.15: continue
            if eps_prev in (None, 0) or eps_cur is None: continue
            if (eps_cur - eps_prev) / eps_prev < 0.10: continue
            as_of_str = as_of.strftime("%Y-%m-%d")
            eligible_fii = [r for r in fii_rows if r[0] <= as_of_str]
            if len(eligible_fii) >= 2:
                if eligible_fii[-1][1] is not None and eligible_fii[-2][1] is not None:
                    if eligible_fii[-1][1] < eligible_fii[-2][1]:
                        continue
            eligible.add(as_of_str)
        return eligible

    all_trades = []
    for sym in symbols:
        rows = conn.execute("SELECT trade_date, open, high, low, close, volume FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
        if not rows: continue
        frame = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
        frame["Date"] = pd.to_datetime(frame["Date"]); frame = frame.set_index("Date")
        for c in ("Open", "High", "Low", "Close"): frame[c] = pd.to_numeric(frame[c], errors="coerce")
        frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce").fillna(0)
        frame = frame[frame["Volume"] > 0]
        if len(frame) < 60: continue
        eligible = pit_eligible_dates(sym, frame)
        ts = backtest_symbol(frame, args, eligible_entry_dates=eligible)
        for t in ts:
            t["symbol"] = sym
        all_trades.extend(ts)
    conn.close()
    df = pd.DataFrame(all_trades)
    if df.empty:
        print(f"{args.label}: No trades.")
        return
    df["days_held"] = df["days_held"].astype(int)
    print(f"{args.label}: trades={len(df)} win={(df['win']=='WIN').mean()*100:.1f}% avg={df['return_pct'].mean():.2f}% median={df['return_pct'].median():.2f}% hold={df['days_held'].mean():.1f} best={df['return_pct'].max():.2f}% worst={df['return_pct'].min():.2f}% exits={df['exit_reason'].value_counts().to_dict()}")


if __name__ == "__main__":
    main()
