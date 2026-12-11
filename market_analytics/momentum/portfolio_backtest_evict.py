#!/usr/bin/env python3
"""Portfolio backtest where, when full, the oldest position is evicted to make room."""
import csv, sqlite3, argparse
from collections import defaultdict, OrderedDict
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
TRADES_CSV = ROOT / "outputs" / "momentum" / "growth_reversal_trades.csv"
DB = ROOT / "nse_stock_prices.sqlite3"
INITIAL_CAPITAL = 1000000.0

def load_prices():
    conn = sqlite3.connect(DB)
    px = defaultdict(dict)
    for sym, d, c in conn.execute("SELECT symbol, trade_date, close FROM daily_prices"):
        if c is not None:
            px[sym][d] = c
    conn.close()
    return px

def price_on(px, sym, d):
    # exact or nearest previous
    if d in px[sym]:
        return px[sym][d]
    # fallback: last known <= d
    ds = sorted(px[sym])
    cand = [x for x in ds if x <= d]
    if cand:
        return px[sym][cand[-1]]
    return None

def run(max_concurrent):
    trades = sorted(csv.DictReader(open(TRADES_CSV)), key=lambda t: t["entry_date"])
    px = load_prices()
    cash = INITIAL_CAPITAL
    open_pos = OrderedDict()
    equity_curve=[]  # key id -> dict
    executed = []
    skipped = 0
    pid = 0
    for t in trades:
        ed = t["entry_date"]
        # close natural exits
        to_close = [k for k,p in open_pos.items() if p["exit_date"] <= ed]
        for k in to_close:
            p = open_pos.pop(k)
            proceeds = p["shares"] * float(p["exit_price"])
            cash += proceeds
            executed.append(p["record"])
        # if full, evict oldest
        if len(open_pos) >= max_concurrent:
            # evict oldest by entry_date
            oldest_key = min(open_pos, key=lambda k: open_pos[k]["entry_date"])
            p = open_pos.pop(oldest_key)
            ep = price_on(px, p["symbol"], ed)
            if ep is None:
                ep = float(p["entry_price"])
            proceeds = p["shares"] * ep
            cash += proceeds
            ret = (ep / float(p["entry_price"]) - 1) * 100
            rec = dict(p["record"])
            rec["exit_date"] = ed
            rec["exit_price"] = round(ep, 2)
            rec["return_pct"] = round(ret, 2)
            rec["exit_reason"] = "evicted"
            rec["win"] = ret > 0
            executed.append(rec)
        # open new
        if len(open_pos) < max_concurrent:
            budget = INITIAL_CAPITAL / max_concurrent
            if budget > cash:
                budget = cash * 0.99
            ep = float(t["entry_price"])
            xp = float(t["exit_price"])
            shares = int(budget // ep)
            if shares > 0:
                cost = shares * ep
                cash -= cost
                pid += 1
                rec = {
                    "symbol": t["symbol"],
                    "entry_date": ed,
                    "exit_date": t["exit_date"],
                    "entry_price": float(t["entry_price"]),
                    "exit_price": xp,
                    "return_pct": float(t["return_pct"]),
                    "days_held": int(t["days_held"]),
                    "exit_reason": t["exit_reason"],
                    "win": float(t["return_pct"]) > 0,
                }
                open_pos[pid] = {
                    "symbol": t["symbol"], "entry_date": ed, "exit_date": t["exit_date"],
                    "entry_price": ep, "exit_price": xp, "shares": shares, "record": rec,
                }
            else:
                skipped += 1
        else:
            skipped += 1
        open_val = sum(p["shares"]*p["entry_price"] for p in open_pos.values())
        equity_curve.append(cash+open_val)
    # close remaining at natural exit
    for k, p in list(open_pos.items()):
        proceeds = p["shares"] * float(p["exit_price"])
        cash += proceeds
        executed.append(p["record"])
    open_pos.clear()
    # max drawdown
    peak=equity_curve[0] if equity_curve else INITIAL_CAPITAL
    maxdd=0.0
    for e in equity_curve:
        if e>peak: peak=e
        dd=(peak-e)/peak*100
        if dd>maxdd: maxdd=dd
    final = cash
    total_ret = (final / INITIAL_CAPITAL - 1) * 100
    # drawdown using executed equity? approximate with running cash not tracked; use trade-level cumulative not meaningful. Skip DD.
    wins = sum(1 for r in executed if r["return_pct"] > 0 or r.get("win"))
    print(f"Max concurrent: {max_concurrent}")
    print(f"Trades executed: {len(executed)} (skipped {skipped})")
    print(f"Final equity: Rs {final:,.2f} -> total return {total_ret:.2f}%")
    print(f"CAGR: {((1+total_ret/100)**(1/10)-1)*100:.2f}%")
    print(f"Win rate: {wins/len(executed)*100:.1f}%")
    print(f"Max drawdown (cost-proxy): {maxdd:.2f}%")
    evicted = sum(1 for r in executed if r["exit_reason"]=="evicted")
    print(f"Evicted: {evicted}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-concurrent", type=int, default=11)
    args = ap.parse_args()
    run(args.max_concurrent)

if __name__ == "__main__":
    main()
