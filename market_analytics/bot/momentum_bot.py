"""Monthly momentum rotation with a weekly trailing stop.

    python3 -m market_analytics.bot.momentum_bot preview
    python3 -m market_analytics.bot.momentum_bot paper
    python3 -m market_analytics.bot.momentum_bot send

preview prints the orders and writes nothing.
paper fills the orders at the last close in a local ledger.
send places MegaBull paper orders. Run it while the market is open.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from market_analytics import PROJECT_ROOT
from market_analytics.bot import megabull

DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
STATE_DIR = PROJECT_ROOT / "data" / "bot"
IST = ZoneInfo("Asia/Kolkata")

BUY_COST = 0.0012
SELL_COST = 0.00104
SELL_FLAT_INR = 16.0
SLIPPAGE = 0.002


@dataclass
class Config:
    capital_inr: float = 500_000.0
    positions: int = 10
    stop_pct: float = 20.0
    entry_top_pct: float = 20.0
    keep_top_pct: float = 40.0
    min_traded_value_inr: float = 5e7
    jump_pct: float = 35.0
    bad_news_days: int = 5
    max_data_age_days: int = 5
    min_ranked: int = 1000


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class Market:
    """Read-only view of ranks, prices and alerts."""

    def __init__(self, database: Path, config: Config) -> None:
        self.config = config
        self.db = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=120)
        self.day = self.db.execute(
            "SELECT MAX(snapshot_date) FROM momentum_rank_history WHERE model='V2'"
        ).fetchone()[0]
        if not self.day:
            raise SystemExit("No V2 ranks found. Run the scanner first.")
        self.jumps = self._jumps()
        self.ranked = self._ranked()

    def _jumps(self) -> dict[str, str]:
        """Map symbols to the last date of a price change above the limit.

        Such a change is usually a split that the data does not adjust.
        """
        start = (date.fromisoformat(self.day) - timedelta(days=3 * 365)).isoformat()
        found: dict[str, str] = {}
        previous: dict[str, float] = {}
        for symbol, day, close in self.db.execute(
            "SELECT symbol, trade_date, close FROM daily_prices "
            "WHERE trade_date BETWEEN ? AND ? ORDER BY symbol, trade_date",
            (start, self.day),
        ):
            if not close:
                continue
            last = previous.get(symbol)
            if last and abs(close / last - 1) > self.config.jump_pct / 100:
                found[symbol] = day
            previous[symbol] = close
        return found

    def _ranked(self) -> list[dict]:
        """Order by V2 score, then by weighted 1, 3 and 6 month return."""
        rows = []
        for symbol, score, close, raw in self.db.execute(
            "SELECT symbol, score, close, metrics_json FROM momentum_rank_history "
            "WHERE model='V2' AND snapshot_date=?",
            (self.day,),
        ):
            metrics = json.loads(raw or "{}")
            returns = [_num(metrics.get(f"Return_{m}M_%")) for m in (1, 3, 6)]
            if symbol in self.jumps or score is None or None in returns:
                continue
            strength = 0.2 * returns[0] + 0.4 * returns[1] + 0.4 * returns[2]
            rows.append({"symbol": symbol, "score": score, "strength": strength,
                         "close": close, "sma50": _num(metrics.get("SMA_50"))})
        rows.sort(key=lambda r: (-r["score"], -r["strength"], r["symbol"]))
        return rows

    def _top(self, pct: float) -> list[dict]:
        return self.ranked[: round(len(self.ranked) * pct / 100)]

    def keep_set(self) -> set[str]:
        return {r["symbol"] for r in self._top(self.config.keep_top_pct)}

    def price(self, symbol: str) -> float | None:
        row = self.db.execute(
            "SELECT close FROM daily_prices WHERE symbol=? AND trade_date<=? "
            "AND close IS NOT NULL ORDER BY trade_date DESC LIMIT 1",
            (symbol, self.day),
        ).fetchone()
        return float(row[0]) if row else None

    def peak(self, symbol: str, since: str) -> float | None:
        return self.db.execute(
            "SELECT MAX(close) FROM daily_prices WHERE symbol=? AND trade_date BETWEEN ? AND ?",
            (symbol, since, self.day),
        ).fetchone()[0]

    def _traded_value(self, symbol: str) -> float:
        rows = self.db.execute(
            "SELECT close, volume FROM daily_prices WHERE symbol=? AND trade_date<=? "
            "ORDER BY trade_date DESC LIMIT 20",
            (symbol, self.day),
        ).fetchall()
        return statistics.median((c or 0) * (v or 0) for c, v in rows) if rows else 0

    def _bad_news(self, symbol: str) -> bool:
        first = (date.fromisoformat(self.day) - timedelta(days=self.config.bad_news_days))
        return self.db.execute(
            "SELECT 1 FROM news_alerts WHERE symbol=? AND severity='worst' "
            "AND substr(published_at_utc, 1, 10) BETWEEN ? AND ? LIMIT 1",
            (symbol, first.isoformat(), self.day),
        ).fetchone() is not None

    def candidates(self):
        """Yield buy candidates in rank order."""
        for row in self._top(self.config.entry_top_pct):
            if row["sma50"] is not None and row["close"] <= row["sma50"]:
                continue
            if self._bad_news(row["symbol"]):
                continue
            if self._traded_value(row["symbol"]) < self.config.min_traded_value_inr:
                continue
            yield row


def new_ledger(config: Config) -> dict:
    return {"cash_inr": config.capital_inr, "holdings": {}, "trades": [],
            "last_rebalance": None, "unconfirmed": None}


def load_ledger(path: Path, config: Config) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return new_ledger(config)


def save_ledger(path: Path, ledger: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(ledger, indent=2), encoding="utf-8")
    temporary.replace(path)


def rebalance_due(ledger: dict, today: date) -> bool:
    """True on the first run, and on the last weekly run of a month."""
    last = ledger["last_rebalance"]
    if last is None:
        return True
    last_week = (today + timedelta(days=7)).month != today.month
    return last_week and last[:7] != today.isoformat()[:7]


def sell_list(market: Market, ledger: dict, rebalance: bool) -> list[tuple[str, str]]:
    sells = []
    keep = market.keep_set()
    for symbol, held in ledger["holdings"].items():
        if market.jumps.get(symbol, "") > held["entry_date"]:
            print(f"REVIEW {symbol}: large price change after entry. No automatic action.")
            continue
        close = market.price(symbol)
        peak = max(held["entry_price"], market.peak(symbol, held["entry_date"]) or 0)
        if close is None:
            print(f"REVIEW {symbol}: no price. No automatic action.")
        elif close <= peak * (1 - market.config.stop_pct / 100):
            sells.append((symbol, "trailing stop"))
        elif rebalance and symbol not in keep:
            sells.append((symbol, "rank"))
    return sells


class Trader:
    """Apply orders to a ledger. A broker is set only in send mode."""

    def __init__(self, ledger: dict, path: Path | None, broker=None) -> None:
        self.ledger, self.path, self.broker = ledger, path, broker
        self.rejected = 0

    def _save(self) -> None:
        if self.path:
            save_ledger(self.path, self.ledger)

    def order(self, side: str, symbol: str, qty: int, close: float, today: date) -> bool:
        """Return True when the order filled. Unknown results stop the run."""
        price = close * (1 + SLIPPAGE if side == "BUY" else 1 - SLIPPAGE)
        if self.broker:
            try:
                token = self.broker.token(symbol)
                # Save the intent first, so a lost reply blocks the next run.
                self.ledger["unconfirmed"] = {"side": side, "symbol": symbol, "qty": qty}
                self._save()
                reply = self.broker.market_order(side, token, qty)
            except megabull.Rejected as error:
                self.ledger["unconfirmed"] = None
                self._save()
                self.rejected += 1
                print(f"REJECTED {side} {symbol}: {error}")
                return False
            if reply.get("status") != "COMPLETE" or not reply.get("price"):
                raise SystemExit(f"Order not complete: {reply}. Check MegaBull.")
            price = float(reply["price"])
            self.ledger["unconfirmed"] = None
        value = qty * price
        holdings = self.ledger["holdings"]
        if side == "BUY":
            cost = value * (1 + BUY_COST)
            self.ledger["cash_inr"] -= cost
            holdings[symbol] = {"qty": qty, "entry_price": price,
                                "entry_date": today.isoformat(), "cost_inr": cost}
        else:
            proceeds = value * (1 - SELL_COST) - SELL_FLAT_INR
            self.ledger["cash_inr"] += proceeds
            held = holdings.pop(symbol)
            self.ledger["trades"].append(
                {"symbol": symbol, "entry_date": held["entry_date"],
                 "exit_date": today.isoformat(),
                 "pnl_inr": round(proceeds - held["cost_inr"], 2)}
            )
        self._save()
        return True


def run(market: Market, trader: Trader, today: date, rebalance: bool) -> None:
    config, ledger = market.config, trader.ledger
    sold = set()
    for symbol, reason in sell_list(market, ledger, rebalance):
        sold.add(symbol)
        qty, close = ledger["holdings"][symbol]["qty"], market.price(symbol)
        print(f"SELL {symbol:12} qty {qty:5} near {close:10.2f}  {reason}")
        trader.order("SELL", symbol, qty, close, today)
    if not rebalance:
        return

    holdings = ledger["holdings"]
    equity = ledger["cash_inr"] + sum(
        h["qty"] * (market.price(s) or h["entry_price"]) for s, h in holdings.items()
    )
    target = equity / config.positions
    for row in market.candidates():
        if len(holdings) >= config.positions:
            break
        symbol, close = row["symbol"], row["close"]
        # A stock sold in this run is not bought back.
        if symbol in holdings or symbol in sold:
            continue
        unit = close * (1 + SLIPPAGE) * (1 + BUY_COST)
        qty = int(min(ledger["cash_inr"], target) // unit)
        # Skip a stock whose price does not fit the slot.
        if qty < 1 or qty * unit < target / 2:
            continue
        print(f"BUY  {symbol:12} qty {qty:5} near {close:10.2f}  score {row['score']:.0f}")
        trader.order("BUY", symbol, qty, close, today)
    # A rejected order leaves the rebalance open for the next run.
    if not trader.rejected:
        ledger["last_rebalance"] = today.isoformat()
    trader._save()


def report(ledger: dict, market: Market) -> None:
    trades = ledger["trades"]
    value = ledger["cash_inr"] + sum(
        h["qty"] * (market.price(s) or h["entry_price"])
        for s, h in ledger["holdings"].items()
    )
    print(f"Holdings {len(ledger['holdings'])}  cash ₹{ledger['cash_inr']:,.0f}  value ₹{value:,.0f}")
    if trades:
        wins = sum(t["pnl_inr"] > 0 for t in trades)
        average = sum(t["pnl_inr"] for t in trades) / len(trades)
        print(f"Sold trades {len(trades)}  wins {wins}  EV per trade ₹{average:,.0f} before tax")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["preview", "paper", "send"])
    parser.add_argument("--capital", type=float, default=Config.capital_inr)
    parser.add_argument("--rebalance", action="store_true", help="Rebalance now")
    parser.add_argument("--database", type=Path, default=DATABASE)
    args = parser.parse_args()

    config = Config(capital_inr=args.capital)
    market = Market(args.database, config)
    today = datetime.now(IST).date()
    age = (today - date.fromisoformat(market.day)).days
    if age > config.max_data_age_days:
        raise SystemExit(f"Ranks are {age} days old. Run the scanner first.")
    if len(market.ranked) < config.min_ranked:
        raise SystemExit(f"Only {len(market.ranked)} ranked stocks. The scan is not complete.")

    # paper and send keep separate ledgers. preview reads the send ledger first.
    send_path, paper_path = STATE_DIR / "megabull.json", STATE_DIR / "paper.json"
    if args.mode == "send":
        path = send_path
    elif args.mode == "paper" or not send_path.exists():
        path = paper_path
    else:
        path = send_path
    ledger = load_ledger(path, config)
    if ledger["unconfirmed"]:
        raise SystemExit(f"Unconfirmed order {ledger['unconfirmed']}. Check MegaBull, "
                         f"then fix {path}.")

    broker = megabull.MegaBull(megabull.load_api_key()) if args.mode == "send" else None
    rebalance = args.rebalance or rebalance_due(ledger, today)
    print(f"{args.mode}: ranks of {market.day}, rebalance {'yes' if rebalance else 'no'}, "
          f"ledger {path.name}")
    trader = Trader(ledger, None if args.mode == "preview" else path, broker)
    run(market, trader, today, rebalance)
    report(trader.ledger, market)


if __name__ == "__main__":
    main()
