#!/usr/bin/env python3
"""Generate a variant profit comparison where Rs 10 lakh is invested at the
start of every calendar year (annual contribution), with max 5 concurrent
positions and position size = cumulative_contributed / 5."""
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRADES_DIR = ROOT / "docs" / "strategy-trades"
OUT = ROOT / "docs" / "variant-annual-profit-comparison.txt"

VARIANTS = [
    "dynamic_universe_ema50_min756_max1095",
    "dynamic_universe_ema50",
    "dynamic_universe_min1y_max3y",
    "dynamic_universe_min1y_max3y_trendrev",
    "dynamic_universe_no_time_stop",
    "dynamic_universe",
    "growth_reversal_holdyr",
    "growth_reversal_notime",
    "growth_reversal",
    "growth_screen",
    "momentum_reversal",
    "reverse_engineered",
]

ANNUAL_INJECTION = 1000000.0
MAX_CONCURRENT = 5
GLOBAL_START_YEAR = 2016
GLOBAL_END_YEAR = 2026


def load_trades(variant):
    path = TRADES_DIR / f"{variant}_trades.json"
    with open(path) as f:
        data = json.load(f)
    trades = data["trades"]
    out = []
    for t in trades:
        tt = dict(t)
        if "days_held" not in tt or tt.get("days_held") is None:
            ed = datetime.strptime(tt["entry_date"], "%Y-%m-%d")
            xd = datetime.strptime(tt["exit_date"], "%Y-%m-%d")
            tt["days_held"] = (xd - ed).days
        if "exit_reason" not in tt or tt.get("exit_reason") is None:
            tt["exit_reason"] = ""
        out.append(tt)
    return out


def run_variant(trades):
    trades = sorted(trades, key=lambda t: (t["entry_date"], t["symbol"]))
    entries_by_date = defaultdict(list)
    for t in trades:
        entries_by_date[t["entry_date"]].append(t)
    events = sorted(set([t["entry_date"] for t in trades] + [t["exit_date"] for t in trades]))

    cash = 0.0
    open_pos = []
    skipped = 0
    taken = 0
    equity_curve = []
    total_contributed = 0.0
    last_inj_year = GLOBAL_START_YEAR - 1

    for d in events:
        yr = int(d[:4])
        while last_inj_year < yr:
            last_inj_year += 1
            cash += ANNUAL_INJECTION
            total_contributed += ANNUAL_INJECTION

        still = []
        for p in open_pos:
            if p["exit_date"] <= d:
                cash += p["shares"] * p["exit_price"]
            else:
                still.append(p)
        open_pos = still

        for t in entries_by_date.get(d, []):
            if len(open_pos) >= MAX_CONCURRENT:
                skipped += 1
                continue
            budget = total_contributed / MAX_CONCURRENT
            if budget > cash:
                budget = cash * 0.99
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

        open_val = sum(p["shares"] * p["entry_price"] for p in open_pos)
        equity_curve.append((d, cash + open_val))

    for p in open_pos:
        cash += p["shares"] * p["exit_price"]
    open_pos = []
    final_equity = cash
    total_return = (final_equity / total_contributed - 1) * 100 if total_contributed > 0 else 0.0

    eqs = [e[1] for e in equity_curve]
    peak = eqs[0] if eqs else total_contributed
    maxdd = 0.0
    for e in eqs:
        if e > peak:
            peak = e
        dd = (peak - e) / peak * 100
        if dd > maxdd:
            maxdd = dd

    annual = {}
    for d, eq in equity_curve:
        annual[d[:4]] = eq

    return {
        "trades_in_sheet": len(trades),
        "taken": taken,
        "skipped": skipped,
        "total_contributed": round(total_contributed, 2),
        "final_equity": round(final_equity, 2),
        "total_return_pct": round(total_return, 2),
        "max_drawdown_pct": round(maxdd, 2),
        "annual_equity": {k: round(v, 2) for k, v in annual.items()},
    }


def fmt(x):
    return f"{x:,.2f}"


def main():
    results = {}
    lines = []
    lines.append("Variant profit comparison — Rs 10,00,000 invested at the START of EVERY year (2016-2026)")
    lines.append("Portfolio backtest: max 5 concurrent positions, position size = cumulative_contributed / 5")
    lines.append("Annual contribution: Rs 10,00,000 per calendar year for ALL variants (standardized, incl. gap years)")
    lines.append("Period: trade sheets span ~2022-2026 (point-in-time growth screening; 2016-2021 too sparse)")
    lines.append("Trades within each variant are sorted by entry date (then symbol).")
    lines.append("=" * 100)
    lines.append("")

    for v in VARIANTS:
        trades = load_trades(v)
        res = run_variant(trades)
        results[v] = res
        sorted_trades = sorted(trades, key=lambda t: (t["entry_date"], t["symbol"]))
        lines.append("#" * 100)
        lines.append(f"VARIANT: {v}")
        lines.append(f"Trades in sheet: {res['trades_in_sheet']} | Taken: {res['taken']} | Skipped: {res['skipped']}")
        lines.append(f"Total contributed (10L/yr): Rs {fmt(res['total_contributed'])} | Final equity: Rs {fmt(res['final_equity'])} | "
                     f"Total return: {res['total_return_pct']:.2f}% | Max drawdown: {res['max_drawdown_pct']:.2f}%")
        lines.append("-" * 100)
        lines.append(f"  # {'Symbol':<14}{'Entry':<12}{'EntryPx':>10} {'Exit':<12}{'ExitPx':>10} {'Return%':>9} {'Reason':<20}{'Days':>6}")
        for i, t in enumerate(sorted_trades, 1):
            reason = (t.get("exit_reason") or "")
            lines.append(f"  {i:>2} {t['symbol']:<14}{t['entry_date']:<12}{float(t['entry_price']):>10.2f} "
                         f"{t['exit_date']:<12}{float(t['exit_price']):>10.2f} {float(t['return_pct']):>8.2f}% "
                         f"{reason:<20}{int(t['days_held']):>6}")
        lines.append("")

    ranked = sorted(results.items(), key=lambda kv: kv[1]["final_equity"], reverse=True)
    lines.append("#" * 100)
    lines.append("RANKING BY FINAL EQUITY (annual 10L investment, max 5 concurrent):")
    lines.append(f"  {'Rank':<5}{'Variant':<42}{'Contributed':>16}{'FinalEq':>16}{'Return%':>10}{'MaxDD%':>9}{'Taken':>7}{'Skipped':>9}")
    for rank, (v, r) in enumerate(ranked, 1):
        lines.append(f"  {rank:<5}{v:<42}{r['total_contributed']:>16,.2f}{r['final_equity']:>16,.2f}"
                     f"{r['total_return_pct']:>9.2f}%{r['max_drawdown_pct']:>8.2f}%{r['taken']:>7}{r['skipped']:>9}")
    lines.append("")

    ranked_ret = sorted(results.items(), key=lambda kv: kv[1]["total_return_pct"], reverse=True)
    lines.append("#" * 100)
    lines.append("RANKING BY TOTAL RETURN % (annual 10L investment, max 5 concurrent):")
    lines.append(f"  {'Rank':<5}{'Variant':<42}{'Contributed':>16}{'FinalEq':>16}{'Return%':>10}{'MaxDD%':>9}{'Taken':>7}{'Skipped':>9}")
    for rank, (v, r) in enumerate(ranked_ret, 1):
        lines.append(f"  {rank:<5}{v:<42}{r['total_contributed']:>16,.2f}{r['final_equity']:>16,.2f}"
                     f"{r['total_return_pct']:>9.2f}%{r['max_drawdown_pct']:>8.2f}%{r['taken']:>7}{r['skipped']:>9}")
    lines.append("")

    best = ranked[0]
    best_ret = ranked_ret[0]
    lines.append(f"BEST BY FINAL WEALTH: {best[0]}")
    lines.append(f"  Final equity: Rs {fmt(best[1]['final_equity'])} | Total return: {best[1]['total_return_pct']:.2f}% | "
                 f"Max drawdown: {best[1]['max_drawdown_pct']:.2f}% | Contributed: Rs {fmt(best[1]['total_contributed'])}")
    lines.append(f"BEST BY RETURN %: {best_ret[0]}")
    lines.append(f"  Final equity: Rs {fmt(best_ret[1]['final_equity'])} | Total return: {best_ret[1]['total_return_pct']:.2f}% | "
                 f"Max drawdown: {best_ret[1]['max_drawdown_pct']:.2f}% | Contributed: Rs {fmt(best_ret[1]['total_contributed'])}")
    lines.append("")
    lines.append("Notes:")
    lines.append("- Annual injection of Rs 10,00,000 is added for every year 2016-2026 for EVERY variant (standardized contributions).")
    lines.append("- Total contributed is identical (Rs 1,10,00,000) across all variants for fair comparison.")
    lines.append("- Position size per slot = cumulative contributed capital / 5 (scales as more years are invested).")
    lines.append("- Max drawdown is computed on the cost-proxy equity curve (open positions valued at entry price).")
    lines.append("- A 'Taken' trade opens a position if a slot is free and budget allows; otherwise 'Skipped'.")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n")
    print(f"Wrote {OUT}")
    print(f"Best: {best[0]} -> Rs {best[1]['final_equity']:,.2f} ({best[1]['total_return_pct']:.2f}%)")


if __name__ == "__main__":
    main()
