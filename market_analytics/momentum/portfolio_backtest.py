#!/usr/bin/env python3
"""Portfolio-level backtest with position sizing and concurrency limits."""
import csv, sys
from datetime import datetime
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
TRADES_CSV = ROOT / "outputs" / "momentum" / "growth_reversal_trades.csv"
INITIAL_CAPITAL = 100000.0

def run(trades, max_concurrent, pos_frac=None):
    # pos_frac: fraction of capital per position; default 1/max_concurrent
    if pos_frac is None:
        pos_frac = 1.0 / max_concurrent
    trades = sorted(trades, key=lambda t: t["entry_date"])
    cash = INITIAL_CAPITAL
    open_pos = []  # list of dict: symbol, exit_date, shares, cost
    equity_curve = []
    skipped = 0
    taken = 0
    # group by date for curve
    all_dates = sorted(set([t["entry_date"] for t in trades] + [t["exit_date"] for t in trades]))
    ti = 0
    n = len(trades)
    # process events chronologically
    # We'll iterate through sorted unique dates, but trades may have same date; handle by processing all entries on a date after exits
    events = sorted(set([t["entry_date"] for t in trades] + [t["exit_date"] for t in trades]))
    trade_idx = 0
    # map date -> list of trades entering that day
    from collections import defaultdict
    entries_by_date = defaultdict(list)
    for t in trades:
        entries_by_date[t["entry_date"]].append(t)

    for d in events:
        # 1. close positions whose exit_date <= d
        still = []
        for p in open_pos:
            if p["exit_date"] <= d:
                # find the trade to get exit price (we stored exit_price & shares)
                proceeds = p["shares"] * p["exit_price"]
                cash += proceeds
            else:
                still.append(p)
        open_pos = still
        # 2. open new positions entering today
        for t in entries_by_date.get(d, []):
            if len(open_pos) >= max_concurrent:
                skipped += 1
                continue
            # position capital = current equity * pos_frac, but cap by cash
            equity_now = cash + sum(p["shares"] * p["entry_price"] for p in open_pos)  # approx
            # use cash-based sizing: allocate pos_frac of initial? Use fixed: cash available / slots
            slots = max_concurrent - len(open_pos)
            alloc = min(cash, cash / slots) if slots > 0 else 0
            # simpler: fixed per-position budget = INITIAL * pos_frac
            budget = INITIAL_CAPITAL * pos_frac
            if budget > cash:
                budget = cash * 0.99
            if budget <= 0:
                skipped += 1
                continue
            ep = float(t["entry_price"])
            xp = float(t["exit_price"])
            shares = int(budget // ep)
            if shares <= 0:
                skipped += 1
                continue
            cost = shares * ep
            cash -= cost
            open_pos.append({"symbol": t["symbol"], "exit_date": t["exit_date"],
                            "shares": shares, "entry_price": ep, "exit_price": xp})
            taken += 1
        # record equity
        open_val = sum(p["shares"] * p["entry_price"] for p in open_pos)  # approx at cost
        # better: value open positions at... we don't have current price; use entry price as proxy (conservative)
        equity_curve.append((d, cash + open_val))

    # close remaining at end
    for p in open_pos:
        cash += p["shares"] * p["exit_price"]
    open_pos = []
    final_equity = cash
    total_return = (final_equity / INITIAL_CAPITAL - 1) * 100

    # max drawdown on equity curve (using cost proxy)
    eqs = [e[1] for e in equity_curve]
    peak = eqs[0]
    maxdd = 0
    for e in eqs:
        if e > peak: peak = e
        dd = (peak - e) / peak * 100
        if dd > maxdd: maxdd = dd

    # annual breakdown: equity at year end
    annual = {}
    for d, eq in equity_curve:
        annual[d[:4]] = eq
    return {
        "max_concurrent": max_concurrent,
        "taken": taken,
        "skipped": skipped,
        "final_equity": round(final_equity, 2),
        "total_return_pct": round(total_return, 2),
        "max_drawdown_pct": round(maxdd, 2),
        "annual_equity": {k: round(v, 2) for k, v in annual.items()},
    }

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--capital", type=float, default=100000.0)
    ap.add_argument("--max-concurrent", type=int, default=15)
    ap.add_argument("--trades-csv", type=str, default=None)
    args = ap.parse_args()
    global INITIAL_CAPITAL
    INITIAL_CAPITAL = args.capital
    csv_path = args.trades_csv or str(TRADES_CSV)
    trades = list(csv.DictReader(open(csv_path)))
    print(f"Loaded {len(trades)} trades | capital Rs {INITIAL_CAPITAL:,.0f}")
    mc = args.max_concurrent
    res = run(trades, mc)
    print("\n=== Max concurrent positions:", mc, "===")
    print("Trades taken:", res["taken"], "skipped:", res["skipped"])
    print("Final equity: Rs", format(res["final_equity"], ","), "-> total return", res["total_return_pct"], "%")
    print("CAGR:", round(((1+res["total_return_pct"]/100)**(1/10)-1)*100, 2), "%")
    print("Max drawdown (cost-proxy):", res["max_drawdown_pct"], "%")
    print("Year-end equity:")
    for y in sorted(res["annual_equity"]):
        print(f"  {y}: Rs {format(res['annual_equity'][y], ',')}")

if __name__ == "__main__":
    main()
