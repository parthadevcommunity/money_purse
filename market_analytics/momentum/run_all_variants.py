#!/usr/bin/env python3
import argparse, json, sqlite3, sys, time
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "market_analytics" / "momentum"))
from generate_variant_signals import VARIANTS, HOLD_PARAMS
import backtest_growth_reversal_experiment as exp

DB = ROOT / "nse_stock_prices.sqlite3"
OUT = ROOT / "docs" / "strategy-trades"

def args_for(v):
    key = v["key"]
    mn, mx = HOLD_PARAMS.get(key, (0, None))
    early = "none"
    if v.get("trend_exit"):
        early = "sma200"
    elif v.get("bad_mom_exit"):
        early = "mom_bad"
    stop_loss = None
    if "stoploss20" in key:
        stop_loss = -20.0
    ns = argparse.Namespace(
        label=key,
        min_listing=200,
        min_hold=mn or 0,
        max_hold=mx,
        rsi_entry=v["rsi_entry"],
        range_pos_entry=v["rp_entry"],
        mom10_entry=v["mom10_entry"],
        require_ema50=bool(v.get("require_ema50")),
        require_ema20=bool(v.get("require_ema20")),
        entry_above_sma200=bool(v.get("entry_above_sma200")),
        exit_rsi=v["sell_rsi"],
        early_exit=early,
        mom_bad_threshold=-20.0,
        stop_loss=stop_loss,
    )
    return ns

def get_symbols(conn):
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
    symbols = []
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
        rws = conn.execute("SELECT close FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
        closes = [r[0] for r in rws if r[0] is not None]
        if len(closes) < 200:
            continue
        s = pd.Series(closes, dtype=float)
        sma200 = s.rolling(200).mean().iloc[-1]
        if pd.isna(sma200) or s.iloc[-1] <= sma200:
            continue
        if len(closes) < 126:
            continue
        mom6 = s.iloc[-1] / s.iloc[-126] - 1
        if mom6 < 0.10:
            continue
        symbols.append(sym)
    return symbols

def load_frame(conn, sym):
    rows = conn.execute("SELECT trade_date, open, high, low, close, volume FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
    if not rows:
        return None
    frame = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
    frame["Date"] = pd.to_datetime(frame["Date"])
    frame = frame.set_index("Date")
    for c in ("Open", "High", "Low", "Close"):
        frame[c] = pd.to_numeric(frame[c], errors="coerce")
    frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce").fillna(0)
    frame = frame[frame["Volume"] > 0]
    if len(frame) < 60:
        return None
    return frame

def run_variant(v, symbols, conn):
    key = v["key"]
    args = args_for(v)
    cap_cats = {r[0]: r[1] for r in conn.execute("SELECT symbol, category FROM market_cap_categories").fetchall()}
    all_trades = []
    for idx, sym in enumerate(symbols, 1):
        frame = load_frame(conn, sym)
        if frame is None:
            continue
        eligible = exp.pit_eligible_dates(conn, sym, frame, cap_cats)
        ts = exp.backtest_symbol(frame, args, eligible_entry_dates=eligible)
        for t in ts:
            t["symbol"] = sym
        all_trades.extend(ts)
        if idx % 20 == 0:
            print(f"  {key}: processed {idx}/{len(symbols)}", flush=True)
    # normalize
    for t in all_trades:
        t["win"] = "WIN" if t.get("win") == "WIN" or t.get("win") is True else "LOSS"
        if isinstance(t.get("win"), bool):
            t["win"] = "WIN" if t["win"] else "LOSS"
    wins = sum(1 for t in all_trades if t.get("win") == "WIN")
    total = len(all_trades)
    wr = round(wins / total * 100, 1) if total else 0.0
    returns = [t["return_pct"] for t in all_trades]
    holds = [t["days_held"] for t in all_trades]
    summary = {
        "trades": total,
        "win_rate": wr,
        "avg_return": round(sum(returns) / len(returns), 2) if returns else 0,
        "median_return": round(sorted(returns)[len(returns)//2], 2) if returns else 0,
        "avg_hold_days": round(sum(holds) / len(holds), 1) if holds else 0,
        "best": round(max(returns), 2) if returns else 0,
        "worst": round(min(returns), 2) if returns else 0,
        "start": min((t["entry_date"] for t in all_trades), default=None),
        "end": max((t["exit_date"] for t in all_trades), default=None),
    }
    all_trades.sort(key=lambda t: t.get("entry_date") or "")
    data = {"variant": key + "_trades", "trades": all_trades, "summary": summary}
    outpath = OUT / f"{key}_trades.json"
    outpath.write_text(json.dumps(data, indent=2))
    print(f"{key}: trades={total} win={wr}% (saved {outpath.name})", flush=True)
    return wr

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keys", nargs="*", default=None)
    args = parser.parse_args()
    selected = VARIANTS
    if args.keys:
        selected = [v for v in VARIANTS if v["key"] in set(args.keys)]
    conn = sqlite3.connect(DB, timeout=30)
    try:
        symbols = get_symbols(conn)
        print(f"Screened symbols: {len(symbols)}", flush=True)
        for v in selected:
            print(f"\n=== {v['key']} ===", flush=True)
            t0 = time.time()
            wr = run_variant(v, symbols, conn)
            print(f"  done in {time.time()-t0:.1f}s", flush=True)
    finally:
        conn.close()

if __name__ == "__main__":
    main()
