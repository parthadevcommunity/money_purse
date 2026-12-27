"""Swing trade simulation on the point-in-time momentum snapshots.

Rules
-----
Entry, on a momentum snapshot date:

- the symbol is in the top ``--top-pct`` percent of the model rank;
- the close is above the 50 day average (unless ``--no-trend-filter``);
- the score is at least ``--min-score`` (0 means no limit);
- there is no ``worst`` news alert for the symbol in the last
  ``--bad-news-days`` days (unless ``--no-news-filter``);
- a free slot exists (``--max-positions``).

The entry fills at the open of the next trading day.

Exit, checked every trading day from the day after entry:

- the open is at or below the stop, or the low touches the stop;
- the open is at or above the target, or the high touches the target;
- the position has been held for ``--max-hold`` trading days.

Costs: ``--cost-pct`` per side covers brokerage, taxes, and slippage.

Every input is point in time: the rank comes from that snapshot, the
news comes from alerts published on or before that day, and prices come
from the days after the entry.

    python3 -m market_analytics.momentum.swing_backtest
    python3 -m market_analytics.momentum.swing_backtest --start 2026-09-01
    python3 -m market_analytics.momentum.swing_backtest --json
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
DEFAULT_OUTPUT = ROOT / "docs" / "swing-backtest.json"
IST = ZoneInfo("Asia/Kolkata")


@dataclass
class Config:
    model: str = "V2"
    start: str | None = None
    end: str | None = None
    top_pct: float = 20.0
    min_score: float = 0.0
    max_hold: int = 20
    stop_pct: float = 5.0
    target_pct: float = 10.0
    bad_news_days: int = 5
    max_positions: int = 10
    capital: float = 1_000_000.0
    cost_pct: float = 0.12  # one side: brokerage, tax, slippage
    trend_filter: bool = True
    news_filter: bool = True


@dataclass
class Position:
    symbol: str
    qty: int
    entry_price: float
    entry_date: str
    stop: float
    target: float
    held: int = 0


@dataclass
class Result:
    config: Config
    trades: list[dict[str, Any]] = field(default_factory=list)
    equity_curve: list[tuple[str, float]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _load_snapshots(
    db: sqlite3.Connection, config: Config
) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    where = ["model=?"]
    params: list[Any] = [config.model]
    if config.start:
        where.append("snapshot_date>=?")
        params.append(config.start)
    if config.end:
        where.append("snapshot_date<=?")
        params.append(config.end)
    rows = db.execute(
        "SELECT snapshot_date, symbol, rank, score, close, metrics_json "
        f"FROM momentum_rank_history WHERE {' AND '.join(where)}",
        params,
    ).fetchall()

    grouped: dict[str, list[dict[str, Any]]] = {}
    for snapshot, symbol, rank, score, close, metrics_json in rows:
        sma50 = None
        if metrics_json:
            try:
                sma50 = json.loads(metrics_json).get("SMA_50")
            except ValueError:
                sma50 = None
        try:
            sma50_value = float(sma50) if sma50 is not None else None
        except (TypeError, ValueError):
            sma50_value = None
        grouped.setdefault(snapshot, []).append(
            {
                "symbol": symbol,
                "rank": rank,
                "score": score,
                "close": close,
                "sma50": sma50_value,
            }
        )
    for items in grouped.values():
        items.sort(key=lambda item: item["rank"])
    return grouped, sorted(grouped)


def _load_prices(
    db: sqlite3.Connection, start: str, end: str
) -> tuple[dict[str, dict[str, tuple[float, float, float, float]]], list[str]]:
    rows = db.execute(
        "SELECT symbol, trade_date, open, high, low, close FROM daily_prices "
        "WHERE trade_date>=? AND trade_date<=? AND close IS NOT NULL",
        (start, end),
    ).fetchall()
    prices: dict[str, dict[str, tuple[float, float, float, float]]] = {}
    days: set[str] = set()
    for symbol, trade_date, open_, high, low, close in rows:
        prices.setdefault(symbol, {})[trade_date] = (
            float(open_ or close),
            float(high or close),
            float(low or close),
            float(close),
        )
        days.add(trade_date)
    return prices, sorted(days)


def _load_bad_news(db: sqlite3.Connection) -> dict[str, list[date]]:
    bad: dict[str, list[date]] = {}
    try:
        rows = db.execute(
            "SELECT symbol, published_at_utc FROM news_alerts "
            "WHERE severity='worst' AND published_at_utc IS NOT NULL"
        ).fetchall()
    except sqlite3.Error:
        return bad
    for symbol, published in rows:
        try:
            day = date.fromisoformat(str(published)[:10])
        except ValueError:
            continue
        bad.setdefault(symbol, []).append(day)
    for values in bad.values():
        values.sort()
    return bad


def _has_bad_news(bad: dict[str, list[date]], symbol: str, day: date, window: int) -> bool:
    if window <= 0:
        return False
    first = day - timedelta(days=window)
    for item in bad.get(symbol, []):
        if first <= item <= day:
            return True
    return False


def simulate(
    db: sqlite3.Connection, config: Config
) -> Result:
    snapshots, snapshot_days = _load_snapshots(db, config)
    if not snapshot_days:
        result = Result(config)
        result.warnings.append("no momentum snapshots in the given range")
        return result

    first_day = config.start or snapshot_days[0]
    last_day = config.end or snapshot_days[-1]
    # The simulation cannot start before the first snapshot exists.
    if last_day > snapshot_days[-1]:
        last_day = snapshot_days[-1]

    prices, trading_days = _load_prices(db, first_day, last_day)
    trading_days = [d for d in trading_days if first_day <= d <= last_day]
    bad = _load_bad_news(db) if config.news_filter else {}

    result = Result(config)
    if first_day != snapshot_days[0]:
        result.warnings.append(
            f"price window starts {first_day}; first snapshot is {snapshot_days[0]}"
        )

    cash = config.capital
    positions: dict[str, Position] = {}
    pending: list[str] = []
    last_close: dict[str, float] = {}

    for day in trading_days:
        day_date = date.fromisoformat(day)

        # 1. Fill entries that were chosen on the previous snapshot date.
        if pending:
            # Equal weight across the free slots.
            slots = max(config.max_positions - len(positions), 0)
            for symbol in pending:
                bar = prices.get(symbol, {}).get(day)
                if bar is None or symbol in positions:
                    continue
                open_price = bar[0]
                if open_price <= 0:
                    continue
                if slots <= 0:
                    break
                budget = cash / slots
                unit_cost = open_price * (1 + config.cost_pct / 100.0)
                qty = int(budget // unit_cost)
                if qty < 1:
                    continue
                spend = qty * unit_cost
                if spend > cash:
                    continue
                cash -= spend
                positions[symbol] = Position(
                    symbol=symbol,
                    qty=qty,
                    entry_price=open_price,
                    entry_date=day,
                    stop=open_price * (1 - config.stop_pct / 100.0),
                    target=open_price * (1 + config.target_pct / 100.0),
                )
            pending = []

        # 2. Manage exits. A position is checked from the day after entry.
        for symbol in list(positions):
            position = positions[symbol]
            bar = prices.get(symbol, {}).get(day)
            if bar is None:
                continue
            if day <= position.entry_date:
                continue
            open_price, high, low, close = bar
            position.held += 1
            exit_price: float | None = None
            reason = ""
            if open_price <= position.stop:
                exit_price, reason = open_price, "stop_gap"
            elif open_price >= position.target:
                exit_price, reason = open_price, "target_gap"
            elif low <= position.stop:
                exit_price, reason = position.stop, "stop"
            elif high >= position.target:
                exit_price, reason = position.target, "target"
            elif position.held >= config.max_hold:
                exit_price, reason = close, "days"
            if exit_price is None:
                continue
            proceeds = position.qty * exit_price * (1 - config.cost_pct / 100.0)
            cash += proceeds
            gross = (exit_price / position.entry_price - 1.0) * 100.0
            net = gross - 2 * config.cost_pct
            result.trades.append(
                {
                    "symbol": symbol,
                    "entry_date": position.entry_date,
                    "exit_date": day,
                    "entry_price": round(position.entry_price, 2),
                    "exit_price": round(exit_price, 2),
                    "qty": position.qty,
                    "days_held": position.held,
                    "reason": reason,
                    "gross_pct": round(gross, 2),
                    "net_pct": round(net, 2),
                }
            )
            del positions[symbol]

        # 3. Choose new entries from this day's snapshot.
        if day in snapshots:
            items = snapshots[day]
            universe = len(items)
            cutoff = max(1, int(round(universe * config.top_pct / 100.0)))
            picked: list[str] = []
            for item in items[: max(cutoff * 2, cutoff)]:
                if len(picked) >= config.max_positions:
                    break
                if item["rank"] > cutoff:
                    break
                if item["symbol"] in positions or item["symbol"] in pending:
                    continue
                if config.news_filter and _has_bad_news(
                    bad, item["symbol"], day_date, config.bad_news_days
                ):
                    continue
                if config.min_score and (item["score"] or 0) < config.min_score:
                    continue
                if config.trend_filter:
                    sma50 = item["sma50"]
                    close = item["close"]
                    if sma50 is not None and close is not None and close <= sma50:
                        continue
                picked.append(item["symbol"])
            pending = picked

        # 4. Mark the equity for the day.
        for symbol, position in positions.items():
            bar = prices.get(symbol, {}).get(day)
            if bar:
                last_close[symbol] = bar[3]
        value = cash + sum(
            position.qty * last_close.get(symbol, position.entry_price)
            for symbol, position in positions.items()
        )
        result.equity_curve.append((day, round(value, 2)))

    # Close open positions at the last known close.
    for symbol, position in list(positions.items()):
        price = last_close.get(symbol, position.entry_price)
        proceeds = position.qty * price * (1 - config.cost_pct / 100.0)
        cash += proceeds
        gross = (price / position.entry_price - 1.0) * 100.0
        result.trades.append(
            {
                "symbol": symbol,
                "entry_date": position.entry_date,
                "exit_date": trading_days[-1] if trading_days else position.entry_date,
                "entry_price": round(position.entry_price, 2),
                "exit_price": round(price, 2),
                "qty": position.qty,
                "days_held": position.held,
                "reason": "session_end",
                "gross_pct": round(gross, 2),
                "net_pct": round(gross - 2 * config.cost_pct, 2),
            }
        )
    if result.equity_curve:
        result.equity_curve[-1] = (result.equity_curve[-1][0], round(cash, 2))
    return result


def summarize(result: Result) -> dict[str, Any]:
    trades = result.trades
    finals = [value for _, value in result.equity_curve]
    start_value = result.config.capital
    years = 0.0
    if result.equity_curve:
        d0 = date.fromisoformat(result.equity_curve[0][0])
        d1 = date.fromisoformat(result.equity_curve[-1][0])
        years = max((d1 - d0).days, 1) / 365.25
    peak = start_value
    max_dd = 0.0
    for value in finals:
        peak = max(peak, value)
        if peak:
            max_dd = max(max_dd, (peak - value) / peak * 100.0)
    wins = [t for t in trades if t["net_pct"] > 0]
    losses = [t for t in trades if t["net_pct"] <= 0]
    total_return = (finals[-1] / start_value - 1) * 100.0 if finals else 0.0
    cagr = None
    if years > 0 and finals and finals[-1] > 0:
        cagr = ((finals[-1] / start_value) ** (1 / years) - 1) * 100.0

    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(len(wins) / len(trades) * 100.0, 1) if trades else None,
        "avg_net_pct": round(sum(t["net_pct"] for t in trades) / len(trades), 2) if trades else None,
        "avg_win_pct": round(sum(t["net_pct"] for t in wins) / len(wins), 2) if wins else None,
        "avg_loss_pct": round(sum(t["net_pct"] for t in losses) / len(losses), 2) if losses else None,
        "avg_days_held": round(sum(t["days_held"] for t in trades) / len(trades), 1) if trades else None,
        "best_trade_pct": max((t["net_pct"] for t in trades), default=None),
        "worst_trade_pct": min((t["net_pct"] for t in trades), default=None),
        "total_return_pct": round(total_return, 2) if finals else None,
        "cagr_pct": round(cagr, 2) if cagr is not None else None,
        "max_drawdown_pct": round(max_dd, 2) if finals else None,
        "start_date": result.equity_curve[0][0] if result.equity_curve else None,
        "end_date": result.equity_curve[-1][0] if result.equity_curve else None,
        "days": len(finals),
        "final_value": finals[-1] if finals else None,
        "exit_reasons": {
            reason: sum(1 for t in trades if t["reason"] == reason)
            for reason in sorted({t["reason"] for t in trades})
        },
    }


def benchmark(db: sqlite3.Connection, model: str, start: str, end: str) -> dict[str, Any]:
    """Top decile forward return at 20 days, for the same window."""
    try:
        row = db.execute(
            "SELECT COUNT(*) AS n, AVG(return_pct) AS avg_ret, "
            "AVG(universe_median_return) AS median_ret "
            "FROM rank_forward_outcomes "
            "WHERE model=? AND top_decile=1 AND horizon=20 "
            "AND snapshot_date>=? AND snapshot_date<=?",
            (model, start, end),
        ).fetchone()
    except sqlite3.Error:
        return {"available": False}
    if not row or not row[0]:
        return {"available": False}
    n, avg_ret, median_ret = row
    return {
        "available": True,
        "source": "rank_forward_outcomes, top decile, horizon 20",
        "observations": n,
        "avg_forward_return_pct": round(avg_ret, 2) if avg_ret is not None else None,
        "universe_median_return_pct": round(median_ret, 2) if median_ret is not None else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--model", default="V2")
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--top-pct", type=float, default=20.0)
    parser.add_argument("--min-score", type=float, default=0.0)
    parser.add_argument("--max-hold", type=int, default=20)
    parser.add_argument("--stop-pct", type=float, default=5.0)
    parser.add_argument("--target-pct", type=float, default=10.0)
    parser.add_argument("--bad-news-days", type=int, default=5)
    parser.add_argument("--max-positions", type=int, default=10)
    parser.add_argument("--capital", type=float, default=1_000_000.0)
    parser.add_argument("--cost-pct", type=float, default=0.12)
    parser.add_argument("--no-trend-filter", action="store_true")
    parser.add_argument("--no-news-filter", action="store_true")
    parser.add_argument("--json", action="store_true", help="Print the full result as JSON")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    config = Config(
        model=args.model,
        start=args.start,
        end=args.end,
        top_pct=args.top_pct,
        min_score=args.min_score,
        max_hold=args.max_hold,
        stop_pct=args.stop_pct,
        target_pct=args.target_pct,
        bad_news_days=args.bad_news_days,
        max_positions=args.max_positions,
        capital=args.capital,
        cost_pct=args.cost_pct,
        trend_filter=not args.no_trend_filter,
        news_filter=not args.no_news_filter,
    )

    db = sqlite3.connect(args.database, timeout=120)
    try:
        result = simulate(db, config)
        summary = summarize(result)
        start = summary.get("start_date") or config.start or ""
        end = summary.get("end_date") or config.end or ""
        summary["benchmark"] = benchmark(db, config.model, start, end) if start else {"available": False}
    finally:
        db.close()

    payload = {
        "generated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "config": {
            "model": config.model,
            "top_pct": config.top_pct,
            "min_score": config.min_score,
            "max_hold": config.max_hold,
            "stop_pct": config.stop_pct,
            "target_pct": config.target_pct,
            "bad_news_days": config.bad_news_days,
            "max_positions": config.max_positions,
            "capital": config.capital,
            "cost_pct_per_side": config.cost_pct,
            "trend_filter": config.trend_filter,
            "news_filter": config.news_filter,
        },
        "summary": summary,
        "warnings": result.warnings,
        "trades": result.trades,
        "equity_curve": result.equity_curve,
    }

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2) + "\n")

    if args.json:
        print(json.dumps(payload, indent=2))
        return

    print(f"Swing backtest {summary.get('start_date')} to {summary.get('end_date')}")
    for key in (
        "trades", "wins", "losses", "win_rate_pct", "avg_net_pct",
        "avg_win_pct", "avg_loss_pct", "avg_days_held", "total_return_pct",
        "cagr_pct", "max_drawdown_pct", "final_value",
    ):
        print(f"  {key:<18} {summary.get(key)}")
    print(f"  exit reasons       {summary.get('exit_reasons')}")
    bench = summary.get("benchmark") or {}
    if bench.get("available"):
        print(
            f"  benchmark          top decile 20 day forward return "
            f"{bench['avg_forward_return_pct']}% over {bench['observations']} rows"
        )
    for warning in result.warnings:
        print(f"  note: {warning}")
    if args.output:
        print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
