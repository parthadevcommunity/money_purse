"""Local paper trading helpers (MegaBull-style, multi-account, backtest dates)."""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from market_analytics.tools.live_price import get_price as _live_price

STARTING_CASH = 500000.0


def _conn(db_path):
    c = sqlite3.connect(db_path, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def ensure_schema(db_path):
    c = _conn(db_path)
    try:
        # Migrate: drop old-schema tables if they lack account_id
        try:
            cols = [r[1] for r in c.execute("PRAGMA table_info(paper_orders)").fetchall()]
            if cols and "account_id" not in cols:
                c.execute("DROP TABLE IF EXISTS paper_orders")
                c.execute("DROP TABLE IF EXISTS paper_holdings")
                c.execute("DROP TABLE IF EXISTS paper_account")
                c.commit()
        except Exception:
            pass
        # Migrate: add mode column to paper_accounts if missing
        try:
            cols = [r[1] for r in c.execute("PRAGMA table_info(paper_accounts)").fetchall()]
            if cols and "mode" not in cols:
                c.execute("ALTER TABLE paper_accounts ADD COLUMN mode TEXT NOT NULL DEFAULT 'paper'")
                c.commit()
            if cols and "start_date" not in cols:
                c.execute("ALTER TABLE paper_accounts ADD COLUMN start_date TEXT")
                c.commit()
            if cols and "end_date" not in cols:
                c.execute("ALTER TABLE paper_accounts ADD COLUMN end_date TEXT")
                c.commit()
        except Exception:
            pass
        # Migrate: add strategy column to paper_orders if missing
        try:
            cols = [r[1] for r in c.execute("PRAGMA table_info(paper_orders)").fetchall()]
            if cols and "strategy" not in cols:
                c.execute("ALTER TABLE paper_orders ADD COLUMN strategy TEXT")
                c.commit()
            if cols and "filter_desc" not in cols:
                c.execute("ALTER TABLE paper_orders ADD COLUMN filter_desc TEXT")
                c.commit()
        except Exception:
            pass
        c.executescript("""
        CREATE TABLE IF NOT EXISTS paper_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            virtual_money REAL NOT NULL DEFAULT 500000.0,
            mode TEXT NOT NULL DEFAULT 'paper',
            start_date TEXT,
            end_date TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS paper_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            price REAL NOT NULL,
            order_type TEXT NOT NULL DEFAULT 'MKT',
            status TEXT NOT NULL DEFAULT 'EXECUTED',
            trade_date TEXT,
            strategy TEXT,
            filter_desc TEXT,
            created_at TEXT NOT NULL,
            executed_at TEXT,
            FOREIGN KEY (account_id) REFERENCES paper_accounts(id)
        );
        CREATE TABLE IF NOT EXISTS paper_holdings (
            account_id INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            qty INTEGER NOT NULL DEFAULT 0,
            avg_price REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (account_id, symbol),
            FOREIGN KEY (account_id) REFERENCES paper_accounts(id)
        );
        """)
        # Migrate old single-account data if exists
        try:
            old = c.execute("SELECT COUNT(*) FROM paper_account").fetchone()[0]
            if old > 0:
                row = c.execute("SELECT virtual_money, created_at FROM paper_account WHERE id=1").fetchone()
                exists = c.execute("SELECT COUNT(*) FROM paper_accounts WHERE name='default'").fetchone()[0]
                if exists == 0:
                    c.execute(
                        "INSERT INTO paper_accounts (name, virtual_money, created_at) VALUES (?,?,?)",
                        ("default", row["virtual_money"], row["created_at"]),
                    )
        except sqlite3.OperationalError:
            pass
        # Ensure at least one account exists
        cnt = c.execute("SELECT COUNT(*) FROM paper_accounts").fetchone()[0]
        if cnt == 0:
            c.execute(
                "INSERT INTO paper_accounts (name, virtual_money, created_at) VALUES (?,?,?)",
                ("default", STARTING_CASH, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
        c.commit()
    finally:
        c.close()


def _price_on_date(db_path, symbol, trade_date=None):
    """Get price for symbol. Uses live price if no trade_date, else historical close."""
    if not trade_date:
        lp = _live_price(symbol)
        if lp is not None:
            return lp
    c = _conn(db_path)
    try:
        if trade_date:
            row = c.execute(
                "SELECT close FROM daily_prices WHERE symbol=? AND trade_date<=? ORDER BY trade_date DESC LIMIT 1",
                (symbol.upper(), trade_date),
            ).fetchone()
        else:
            row = c.execute(
                "SELECT close FROM daily_prices WHERE symbol=? ORDER BY trade_date DESC LIMIT 1",
                (symbol.upper(),),
            ).fetchone()
        if row is None:
            return None
        return float(row["close"])
    finally:
        c.close()


def _latest_close(db_path, symbol):
    return _price_on_date(db_path, symbol, None)


# --- Accounts ---

def list_accounts(db_path):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        rows = c.execute("SELECT id, name, virtual_money, mode, start_date, end_date, created_at FROM paper_accounts ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def delete_account(db_path, account_id):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        c.execute("DELETE FROM paper_orders WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM paper_holdings WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM paper_accounts WHERE id=?", (account_id,))
        c.commit()
        return {"deleted": account_id}
    finally:
        c.close()

def create_account(db_path, name, starting_cash=STARTING_CASH, mode="paper", start_date=None, end_date=None):
    ensure_schema(db_path)
    mode = "backtest" if str(mode).lower() == "backtest" else "paper"
    if mode == "backtest":
        if not start_date or not end_date:
            raise ValueError("start_date and end_date required for backtest mode")
    else:
        start_date = None
        end_date = None
    c = _conn(db_path)
    try:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        c.execute(
            "INSERT INTO paper_accounts (name, virtual_money, mode, start_date, end_date, created_at) VALUES (?,?,?,?,?,?)",
            (name, starting_cash, mode, start_date, end_date, now),
        )
        c.commit()
        row = c.execute("SELECT id, name, virtual_money, mode, start_date, end_date, created_at FROM paper_accounts WHERE name=?", (name,)).fetchone()
        return dict(row)
    finally:
        c.close()


def get_account(db_path, account_id):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT id, name, virtual_money, mode, start_date, end_date, created_at FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        c.close()

def ranks(db_path, symbol, as_of_date=None):
    """Return momentum, value, and growth ranks for a symbol as of a date."""
    symbol = (symbol or "").strip().upper()
    if not symbol:
        raise ValueError("symbol required")
    if not as_of_date:
        as_of_date = datetime.now(timezone.utc).date().isoformat()
    c = _conn(db_path)
    try:
        # Momentum: latest snapshot on or before as_of_date.
        mom = {"snapshot_date": None, "v1": None, "v2": None}
        row = c.execute(
            "SELECT MAX(snapshot_date) AS d FROM momentum_rank_history WHERE symbol=? AND snapshot_date<=?",
            (symbol, as_of_date),
        ).fetchone()
        snap = row["d"] if row else None
        if snap:
            mom["snapshot_date"] = snap
            for r in c.execute(
                "SELECT model, rank, score, momentum_status FROM momentum_rank_history WHERE symbol=? AND snapshot_date=?",
                (symbol, snap),
            ).fetchall():
                key = "v1" if r["model"] == "V1" else "v2"
                mom[key] = {"rank": r["rank"], "score": r["score"], "status": r["momentum_status"]}
        # Value: latest snapshot on or before as_of_date.
        vrow = c.execute(
            "SELECT snapshot_date, value_rank, value_score, score_status FROM value_factor_scores WHERE symbol=? AND snapshot_date<=? ORDER BY snapshot_date DESC LIMIT 1",
            (symbol, as_of_date),
        ).fetchone()
        value = None
        if vrow:
            value = {
                "snapshot_date": vrow["snapshot_date"],
                "rank": vrow["value_rank"],
                "score": vrow["value_score"],
                "status": vrow["score_status"],
            }
        # Growth: latest snapshot on or before as_of_date; rank computed by final_score.
        grow = None
        grow_snap = c.execute(
            "SELECT MAX(snapshot_date) AS d FROM growth_scores WHERE symbol=? AND snapshot_date<=? AND eligible=1",
            (symbol, as_of_date),
        ).fetchone()
        gsnap = grow_snap["d"] if grow_snap else None
        if gsnap:
            grow_row = c.execute(
                "SELECT final_score, data_coverage FROM growth_scores WHERE symbol=? AND snapshot_date=?",
                (symbol, gsnap),
            ).fetchone()
            if grow_row:
                higher = c.execute(
                    "SELECT COUNT(*) AS n FROM growth_scores WHERE snapshot_date=? AND eligible=1 AND final_score>?",
                    (gsnap, grow_row["final_score"]),
                ).fetchone()["n"]
                grow = {
                    "snapshot_date": gsnap,
                    "rank": int(higher) + 1,
                    "score": grow_row["final_score"],
                    "coverage": grow_row["data_coverage"],
                }
        return {"symbol": symbol, "as_of": as_of_date, "momentum": mom, "value": value, "growth": grow}
    finally:
        c.close()


def _account_mode_dates(db_path, account_id):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT mode, start_date, end_date FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            return "paper", None, None
        return (row["mode"] or "paper", row["start_date"], row["end_date"])
    finally:
        c.close()


def _default_account_id(db_path):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT id FROM paper_accounts ORDER BY id LIMIT 1").fetchone()
        return row["id"]
    finally:
        c.close()


# --- Trading ---

def account_summary(db_path, account_id=None):
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT virtual_money, mode, start_date, end_date FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        cash = row["virtual_money"] if row else 0.0
        mode = row["mode"] if row and row["mode"] else "paper"
        start_date = row["start_date"] if row else None
        end_date = row["end_date"] if row else None
        return {"accountId": account_id, "cash": cash, "mode": mode, "start_date": start_date, "end_date": end_date}
    finally:
        c.close()


def holdings(db_path, account_id=None):
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        rows = c.execute(
            "SELECT symbol, qty, avg_price, updated_at FROM paper_holdings WHERE account_id=? AND qty>0",
            (account_id,),
        ).fetchall()
        return {r["symbol"]: {"qty": r["qty"], "avgPrice": r["avg_price"], "updatedAt": r["updated_at"]} for r in rows}
    finally:
        c.close()


def orders(db_path, account_id=None, limit=100):
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        rows = c.execute(
            "SELECT * FROM paper_orders WHERE account_id=? ORDER BY created_at DESC LIMIT ?",
            (account_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def price(db_path, symbol, trade_date=None):
    p = _price_on_date(db_path, symbol, trade_date)
    if p is None:
        raise ValueError(f"No price data for {symbol}")
    return p


def buy(db_path, symbol, qty, account_id=None, limit=None, trade_date=None, force=False, strategy=None, filter_desc=None):
    symbol = symbol.upper()
    if qty <= 0:
        raise ValueError("Quantity must be above 0")
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    mode, start_date, end_date = _account_mode_dates(db_path, account_id)
    if mode == "backtest" and start_date and end_date:
        if not trade_date:
            raise ValueError(f"Trade date required for backtest account ({start_date} to {end_date})")
        if trade_date < start_date or trade_date > end_date:
            raise ValueError(f"Trade date must be between {start_date} and {end_date}")
    exec_price = _price_on_date(db_path, symbol, trade_date)
    if exec_price is None:
        raise ValueError(f"No price data for {symbol}")
    if limit:
        exec_price = float(limit)
    total = qty * exec_price
    c = _conn(db_path)
    try:
        row = c.execute("SELECT virtual_money FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        cash = row["virtual_money"] if row else 0.0
        if total > cash:
            raise ValueError(f"Not enough cash: need {total:.2f}, have {cash:.2f}")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        td = trade_date or datetime.now(timezone.utc).date().isoformat()
        c.execute("UPDATE paper_accounts SET virtual_money = virtual_money - ? WHERE id=?", (total, account_id))
        row = c.execute("SELECT qty, avg_price FROM paper_holdings WHERE account_id=? AND symbol=?", (account_id, symbol)).fetchone()
        if row:
            old_qty = row["qty"]
            old_avg = row["avg_price"]
            new_qty = old_qty + qty
            new_avg = (old_qty * old_avg + qty * exec_price) / new_qty if new_qty > 0 else 0
            c.execute(
                "UPDATE paper_holdings SET qty=?, avg_price=?, updated_at=? WHERE account_id=? AND symbol=?",
                (new_qty, new_avg, now, account_id, symbol),
            )
        else:
            c.execute(
                "INSERT INTO paper_holdings (account_id, symbol, qty, avg_price, updated_at) VALUES (?,?,?,?,?)",
                (account_id, symbol, qty, exec_price, now),
            )
        c.execute(
            "INSERT INTO paper_orders (account_id, symbol, side, qty, price, order_type, status, trade_date, strategy, filter_desc, created_at, executed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (account_id, symbol, "BUY", qty, exec_price, "LIMIT" if limit else "MKT", "EXECUTED", td, strategy, filter_desc, now, now),
        )
        c.commit()
        return {"status": "EXECUTED", "side": "BUY", "symbol": symbol, "qty": qty, "price": exec_price, "tradeDate": td, "accountId": account_id}
    finally:
        c.close()


def sell(db_path, symbol, qty, account_id=None, limit=None, trade_date=None, force=False, strategy=None, filter_desc=None):
    symbol = symbol.upper()
    if qty <= 0:
        raise ValueError("Quantity must be above 0")
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    exec_price = _price_on_date(db_path, symbol, trade_date)
    if exec_price is None:
        raise ValueError(f"No price data for {symbol}")
    if limit:
        exec_price = float(limit)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT qty FROM paper_holdings WHERE account_id=? AND symbol=?", (account_id, symbol)).fetchone()
        held = row["qty"] if row else 0
        if qty > held:
            raise ValueError(f"You hold {held} {symbol}. Cannot sell {qty}.")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        td = trade_date or datetime.now(timezone.utc).date().isoformat()
        total = qty * exec_price
        c.execute("UPDATE paper_accounts SET virtual_money = virtual_money + ? WHERE id=?", (total, account_id))
        new_qty = held - qty
        if new_qty > 0:
            c.execute("UPDATE paper_holdings SET qty=?, updated_at=? WHERE account_id=? AND symbol=?", (new_qty, now, account_id, symbol))
        else:
            c.execute("DELETE FROM paper_holdings WHERE account_id=? AND symbol=?", (account_id, symbol))
        c.execute(
            "INSERT INTO paper_orders (account_id, symbol, side, qty, price, order_type, status, trade_date, strategy, filter_desc, created_at, executed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (account_id, symbol, "SELL", qty, exec_price, "LIMIT" if limit else "MKT", "EXECUTED", td, strategy, filter_desc, now, now),
        )
        c.commit()
        return {"status": "EXECUTED", "side": "SELL", "symbol": symbol, "qty": qty, "price": exec_price, "tradeDate": td, "accountId": account_id}
    finally:
        c.close()


def realized_pnl(db_path, account_id=None):
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        rows = c.execute(
            "SELECT symbol, side, qty, price, trade_date, created_at FROM paper_orders WHERE account_id=? ORDER BY created_at",
            (account_id,),
        ).fetchall()
    finally:
        c.close()
    # Match buys and sells per symbol in chronological order.
    lots = {}
    realized = 0.0
    for r in rows:
        sym = r["symbol"]
        qty = r["qty"]
        price = r["price"]
        side = r["side"]
        if side == "BUY":
            lots.setdefault(sym, []).append([qty, price])
        elif side == "SELL":
            remaining = qty
            while remaining > 0 and lots.get(sym):
                lot = lots[sym][0]
                take = min(remaining, lot[0])
                realized += take * (price - lot[1])
                lot[0] -= take
                remaining -= take
                if lot[0] <= 0:
                    lots[sym].pop(0)
    return {"accountId": account_id, "realizedPnl": round(realized, 2)}


def pnl(db_path, account_id=None, as_of_date=None):
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    h = holdings(db_path, account_id)
    total_value = 0.0
    total_cost = 0.0
    for sym, info in h.items():
        try:
            ltp = _price_on_date(db_path, sym, as_of_date)
            if ltp is None:
                ltp = info["avgPrice"]
        except Exception:
            ltp = info["avgPrice"]
        total_value += info["qty"] * ltp
        total_cost += info["qty"] * info["avgPrice"]
    c = _conn(db_path)
    try:
        row = c.execute("SELECT virtual_money FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        cash = row["virtual_money"] if row else 0.0
    finally:
        c.close()
    return {
        "accountId": account_id,
        "cash": cash,
        "holdingsValue": total_value,
        "totalValue": cash + total_value,
        "unrealizedPnl": total_value - total_cost,
    }


def reset(db_path, account_id=None):
    if account_id is None:
        account_id = _default_account_id(db_path)
    c = _conn(db_path)
    try:
        c.execute("DELETE FROM paper_orders WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM paper_holdings WHERE account_id=?", (account_id,))
        c.execute("UPDATE paper_accounts SET virtual_money=? WHERE id=?", (STARTING_CASH, account_id))
        c.commit()
    finally:
        c.close()
    return {"ok": True, "accountId": account_id, "virtualMoneyLeft": STARTING_CASH}


def run_scenario(db_path, trades, account_name=None, starting_cash=STARTING_CASH):
    """Execute a list of trades and return performance. For LLM batch testing.

    trades: list of dicts with keys: symbol, side, qty, trade_date (optional), limit (optional)
    Returns: {accountId, results: [...], finalPnl: {...}}
    """
    if account_name is None:
        account_name = f"scenario_{datetime.now(timezone.utc).timestamp():.0f}"
    acc = create_account(db_path, account_name, starting_cash)
    aid = acc["id"]
    results = []
    for t in trades:
        sym = t["symbol"]
        side = t.get("side", "BUY").upper()
        qty = int(t.get("qty", 0))
        td = t.get("trade_date")
        limit = t.get("limit")
        try:
            if side == "BUY":
                r = buy(db_path, sym, qty, account_id=aid, limit=limit, trade_date=td)
            else:
                r = sell(db_path, sym, qty, account_id=aid, limit=limit, trade_date=td)
            results.append({"ok": True, **r})
        except Exception as e:
            results.append({"ok": False, "symbol": sym, "side": side, "qty": qty, "error": str(e)})
    final = pnl(db_path, account_id=aid)
    return {"accountId": aid, "accountName": account_name, "results": results, "finalPnl": final}


# --- Strategy scanner (growth-reversal, no-lookahead) ---


def _closes_up_to(db_path, symbol, as_of_date, limit=400):
    c = _conn(db_path)
    try:
        rows = c.execute(
            "SELECT trade_date, close FROM daily_prices WHERE symbol=? AND trade_date<=? ORDER BY trade_date ASC",
            (symbol.upper(), as_of_date),
        ).fetchall()
    finally:
        c.close()
    closes = [(r["trade_date"], float(r["close"])) for r in rows if r["close"] is not None]
    if limit and len(closes) > limit:
        closes = closes[-limit:]
    return closes


def _rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    avg_gain = gains / period
    avg_loss = losses / period
    for i in range(period + 1, len(closes)):
        diff = closes[i] - closes[i - 1]
        g = diff if diff > 0 else 0.0
        l = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _ema(values, span):
    if len(values) < span:
        return None
    alpha = 2.0 / (span + 1)
    ema = sum(values[:span]) / span
    for v in values[span:]:
        ema = alpha * v + (1 - alpha) * ema
    return ema


def _indicators(db_path, symbol, as_of_date):
    closes = _closes_up_to(db_path, symbol, as_of_date, limit=400)
    if len(closes) < 200:
        return None
    prices = [c for (_, c) in closes]
    dates = [d for (d, _) in closes]
    rsi = _rsi(prices, 14)
    if rsi is None:
        return None
    window20 = prices[-20:]
    hi = max(window20)
    lo = min(window20)
    if hi == lo:
        range_pos = 50.0
    else:
        range_pos = (prices[-1] - lo) / (hi - lo) * 100.0
    mom10 = (prices[-1] / prices[-11] - 1.0) if len(prices) >= 11 else None
    mom5 = (prices[-1] / prices[-6] - 1.0) if len(prices) >= 6 else None
    ema50 = _ema(prices, 50)
    sma200 = sum(prices[-200:]) / 200.0
    if len(prices) >= 127:
        mom6m = prices[-1] / prices[-127] - 1.0
    else:
        mom6m = None
    # volume (last 20 days)
    c = _conn(db_path)
    try:
        vrows = c.execute(
            "SELECT volume FROM daily_prices WHERE symbol=? AND trade_date<=? ORDER BY trade_date DESC LIMIT 20",
            (symbol.upper(), as_of_date),
        ).fetchall()
        vols = [r["volume"] for r in vrows if r["volume"] is not None]
        last_volume = vols[0] if vols else None
        avg_volume20 = (sum(vols) / len(vols)) if vols else None
        mc_row = c.execute(
            "SELECT average_market_cap, category FROM market_cap_categories WHERE symbol=? AND as_of<=? ORDER BY as_of DESC LIMIT 1",
            (symbol.upper(), as_of_date),
        ).fetchone()
        market_cap = float(mc_row["average_market_cap"]) if (mc_row and mc_row["average_market_cap"] is not None) else None
        market_cap_category = mc_row["category"] if mc_row else None
        sec_row = c.execute(
            "SELECT sector FROM stock_classifications WHERE symbol=?",
            (symbol.upper(),),
        ).fetchone()
        sector = sec_row["sector"] if (sec_row and sec_row["sector"]) else None
    finally:
        c.close()
    return {
        "symbol": symbol.upper(),
        "as_of": as_of_date,
        "last_date": dates[-1],
        "close": round(prices[-1], 2),
        "rsi14": round(rsi, 2),
        "range_pos20": round(range_pos, 2),
        "mom10": round(mom10 * 100, 2) if mom10 is not None else None,
        "mom5": round(mom5 * 100, 2) if mom5 is not None else None,
        "ema50": round(ema50, 2) if ema50 is not None else None,
        "sma200": round(sma200, 2),
        "mom6m_pct": round(mom6m * 100, 2) if mom6m is not None else None,
        "volume": last_volume,
        "avg_volume20": round(avg_volume20, 0) if avg_volume20 is not None else None,
        "market_cap": round(market_cap, 2) if market_cap is not None else None,
        "market_cap_category": market_cap_category,
        "sector": sector,
    }


def _growth_ok(db_path, symbol, as_of_date, filters=None):
    filters = filters or {}
    c = _conn(db_path)
    try:
        row = c.execute(
            "SELECT revenue_growth, eps_growth, roe, eligible FROM growth_scores WHERE symbol=? AND snapshot_date<=? ORDER BY snapshot_date DESC LIMIT 1",
            (symbol.upper(), as_of_date),
        ).fetchone()
        if row is None:
            return False, "no growth score"
        rg, eg, roe, eligible = row["revenue_growth"], row["eps_growth"], row["roe"], row["eligible"]
        if eligible != 1:
            return False, "not eligible"
        if filters.get("require_revenue_growth", True):
            if rg is None or rg < 15:
                return False, "revenue growth < 15"
        if filters.get("require_eps_growth", True):
            if eg is None or eg < 10:
                return False, "eps growth < 10"
        if filters.get("require_roe", True):
            if roe is None or roe < 15:
                return False, "roe < 15"
        if filters.get("require_market_cap", True):
            mc = c.execute(
                "SELECT average_market_cap FROM market_cap_categories WHERE symbol=? AND as_of<=? ORDER BY as_of DESC LIMIT 1",
                (symbol.upper(), as_of_date),
            ).fetchone()
            if mc is None or mc["average_market_cap"] is None or mc["average_market_cap"] < 5000:
                return False, "market cap < 5000 Cr"
        if filters.get("require_fii", True):
            fii_rows = c.execute(
                "SELECT fii_pct FROM fii_holdings WHERE symbol=? AND period_end<=? ORDER BY period_end DESC LIMIT 2",
                (symbol.upper(), as_of_date),
            ).fetchall()
            if len(fii_rows) >= 2:
                latest = fii_rows[0]["fii_pct"]
                prev = fii_rows[1]["fii_pct"]
                if latest is not None and prev is not None and latest < prev:
                    return False, "fii falling"
        return True, "ok"
    finally:
        c.close()


def _load_rank_map(db_path, as_of_date):
    """Bulk-load momentum/value/growth ranks for all symbols as of a date."""
    c = _conn(db_path)
    out = {}
    try:
        mom_snap = c.execute(
            "SELECT MAX(snapshot_date) AS d FROM momentum_rank_history WHERE snapshot_date<=?",
            (as_of_date,),
        ).fetchone()["d"]
        if mom_snap:
            for r in c.execute(
                "SELECT symbol, rank, score, momentum_status FROM momentum_rank_history WHERE snapshot_date=? AND model='V2'",
                (mom_snap,),
            ).fetchall():
                out.setdefault(r["symbol"].upper(), {})["mom_rank"] = r["rank"]
                out[r["symbol"].upper()]["mom_score"] = r["score"]
                out[r["symbol"].upper()]["mom_status"] = r["momentum_status"]
                out[r["symbol"].upper()]["mom_snap"] = mom_snap
        val_snap = c.execute(
            "SELECT MAX(snapshot_date) AS d FROM value_factor_scores WHERE snapshot_date<=?",
            (as_of_date,),
        ).fetchone()["d"]
        if val_snap:
            for r in c.execute(
                "SELECT symbol, value_rank, value_score, score_status FROM value_factor_scores WHERE snapshot_date=?",
                (val_snap,),
            ).fetchall():
                out.setdefault(r["symbol"].upper(), {})["value_rank"] = r["value_rank"]
                out[r["symbol"].upper()]["value_score"] = r["value_score"]
                out[r["symbol"].upper()]["value_status"] = r["score_status"]
                out[r["symbol"].upper()]["value_snap"] = val_snap
        grow_snap = c.execute(
            "SELECT MAX(snapshot_date) AS d FROM growth_scores WHERE snapshot_date<=? AND eligible=1",
            (as_of_date,),
        ).fetchone()["d"]
        if grow_snap:
            rows = c.execute(
                "SELECT symbol, final_score FROM growth_scores WHERE snapshot_date=? AND eligible=1",
                (grow_snap,),
            ).fetchall()
            ordered = sorted(rows, key=lambda r: r["final_score"], reverse=True)
            for i, r in enumerate(ordered, 1):
                out.setdefault(r["symbol"].upper(), {})["growth_rank"] = i
                out[r["symbol"].upper()]["growth_score"] = r["final_score"]
                out[r["symbol"].upper()]["growth_snap"] = grow_snap
    finally:
        c.close()
    return out


def scan_entry_signals(db_path, as_of_date, filters=None):
    filters = filters or {}
    rsi_max = float(filters.get("rsi_max", 100))
    range_pos_max = float(filters.get("range_pos_max", 100))
    mom10_max = float(filters.get("mom10_max", 999))
    require_ema50 = bool(filters.get("require_ema50", False))
    require_sma200 = bool(filters.get("require_sma200", False))
    mom6m_min = float(filters.get("mom6m_min", -999))
    start_date = filters.get("start_date")
    market_cap_category = filters.get("market_cap_category")
    market_cap_min = filters.get("market_cap_min")
    market_cap_max = filters.get("market_cap_max")
    sector = filters.get("sector")
    volume_min = filters.get("volume_min")
    avg_volume_min = filters.get("avg_volume_min")
    growth_screen = filters.get("growth_screen")
    if isinstance(growth_screen, str):
        growth_screen = growth_screen.lower() in ("1", "true", "yes")
    else:
        growth_screen = bool(growth_screen)
    mom_rank_max = filters.get("mom_rank_max")
    value_rank_max = filters.get("value_rank_max")
    growth_rank_max = filters.get("growth_rank_max")
    rank_date = filters.get("rank_date") or filters.get("rank_as_of") or as_of_date
    try:
        mom_rank_max = int(mom_rank_max) if mom_rank_max not in (None, "") else None
    except (TypeError, ValueError):
        mom_rank_max = None
    try:
        value_rank_max = int(value_rank_max) if value_rank_max not in (None, "") else None
    except (TypeError, ValueError):
        value_rank_max = None
    try:
        growth_rank_max = int(growth_rank_max) if growth_rank_max not in (None, "") else None
    except (TypeError, ValueError):
        growth_rank_max = None
    ensure_schema(db_path)
    rank_map = _load_rank_map(db_path, rank_date)
    c = _conn(db_path)
    try:
        if start_date:
            symbols = [r[0] for r in c.execute(
                "SELECT DISTINCT symbol FROM daily_prices WHERE trade_date>=? AND trade_date<=? ORDER BY symbol",
                (start_date, as_of_date)).fetchall()]
        else:
            symbols = [r[0] for r in c.execute("SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol").fetchall()]
    finally:
        c.close()
    out = []
    for sym in symbols:
        ind = _indicators(db_path, sym, as_of_date)
        if ind is None:
            continue
        if require_sma200:
            if ind["sma200"] is None or ind["close"] <= ind["sma200"]:
                continue
        if ind["mom6m_pct"] is None or ind["mom6m_pct"] < mom6m_min:
            continue
        if ind["rsi14"] is None or ind["rsi14"] >= rsi_max:
            continue
        if ind["range_pos20"] is None or ind["range_pos20"] >= range_pos_max:
            continue
        if ind["mom10"] is None or ind["mom10"] >= mom10_max:
            continue
        if require_ema50:
            if ind["ema50"] is None or ind["close"] <= ind["ema50"]:
                continue
        if market_cap_category:
            if ind.get("market_cap_category") != market_cap_category:
                continue
        if market_cap_min is not None:
            if ind.get("market_cap") is None or ind["market_cap"] < market_cap_min:
                continue
        if market_cap_max is not None:
            if ind.get("market_cap") is None or ind["market_cap"] > market_cap_max:
                continue
        if sector:
            if ind.get("sector") != sector:
                continue
        if volume_min is not None:
            if ind.get("volume") is None or ind["volume"] < volume_min:
                continue
        if avg_volume_min is not None:
            if ind.get("avg_volume20") is None or ind["avg_volume20"] < avg_volume_min:
                continue
        if growth_screen:
            if ind.get("market_cap_category") in (None, "", "Small Cap"):
                continue
            c2 = _conn(db_path)
            try:
                grow = c2.execute(
                    "SELECT revenue_growth, eps_growth, roe, eligible FROM growth_scores WHERE symbol=? AND snapshot_date<=? ORDER BY snapshot_date DESC LIMIT 1",
                    (ind["symbol"].upper(), as_of_date),
                ).fetchone()
                if grow is None or grow["eligible"] != 1:
                    continue
                if grow["revenue_growth"] is None or grow["revenue_growth"] < 15:
                    continue
                if grow["eps_growth"] is None or grow["eps_growth"] < 10:
                    continue
                if grow["roe"] is None or grow["roe"] < 15:
                    continue
                n = c2.execute(
                    "SELECT COUNT(*) n FROM daily_prices WHERE symbol=? AND trade_date<=?",
                    (ind["symbol"].upper(), as_of_date),
                ).fetchone()["n"]
                if n < 252:
                    continue
                if ind.get("sma200") is None or ind["close"] <= ind["sma200"]:
                    continue
                if ind.get("mom6m_pct") is None or ind["mom6m_pct"] < 10:
                    continue
            finally:
                c2.close()
        r = rank_map.get(ind["symbol"].upper(), {})
        ind["mom_rank"] = r.get("mom_rank")
        ind["mom_score"] = r.get("mom_score")
        ind["value_rank"] = r.get("value_rank")
        ind["value_score"] = r.get("value_score")
        ind["growth_rank"] = r.get("growth_rank")
        ind["growth_score"] = r.get("growth_score")
        ind["rank_as_of"] = rank_date
        if mom_rank_max is not None:
            if ind["mom_rank"] is None or ind["mom_rank"] > mom_rank_max:
                continue
        if value_rank_max is not None:
            if ind["value_rank"] is None or ind["value_rank"] > value_rank_max:
                continue
        if growth_rank_max is not None:
            if ind["growth_rank"] is None or ind["growth_rank"] > growth_rank_max:
                continue
        out.append(ind)
    return out


def sell_signals(db_path, as_of_date, account_id=None):
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    mode, start_date, end_date = _account_mode_dates(db_path, account_id)
    if mode == "backtest" and start_date and end_date:
        if not as_of_date or as_of_date < start_date or as_of_date > end_date:
            raise ValueError(f"as_of date must be between {start_date} and {end_date}")
    h = holdings(db_path, account_id)
    out = []
    for sym, info in h.items():
        ind = _indicators(db_path, sym, as_of_date)
        if ind is None:
            out.append({"symbol": sym, "signal": False, "reasons": ["no indicators"], "held_days": 0, "indicators": None})
            continue
        c = _conn(db_path)
        try:
            row = c.execute(
                "SELECT trade_date FROM paper_orders WHERE account_id=? AND symbol=? AND side='BUY' ORDER BY trade_date ASC LIMIT 1",
                (account_id, sym),
            ).fetchone()
            buy_date = row["trade_date"] if (row and row["trade_date"]) else (info.get("updatedAt", "")[:10])
        finally:
            c.close()
        held_days = 0
        try:
            from datetime import date
            d0 = date.fromisoformat(buy_date)
            d1 = date.fromisoformat(as_of_date)
            held_days = (d1 - d0).days
        except Exception:
            held_days = 0
        sell = False
        reasons = []
        if ind["rsi14"] > 50 and ind["range_pos20"] > 55 and ind["mom5"] is not None and ind["mom5"] > 0:
            sell = True
            reasons.append("overbought signal")
        if held_days >= 756:
            sell = True
            reasons.append("min hold 756d reached")
        if held_days >= 1095:
            sell = True
            reasons.append("max hold 1095d reached")
        out.append({
            "symbol": sym,
            "signal": sell,
            "reasons": reasons,
            "held_days": held_days,
            "indicators": ind,
        })
    return out


def account_filter(db_path, account_id=None):
    if account_id is None:
        account_id = _default_account_id(db_path)
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT name FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
    finally:
        c.close()
    name = row["name"] if row else ""
    key = name.replace("_2", "")
    variants = {}
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "market_analytics" / "momentum"))
        import generate_variant_signals as gvs
        variants = {v["key"]: v for v in gvs.VARIANTS}
    except Exception:
        pass
    v = variants.get(key, {})
    return {
        "accountId": account_id,
        "name": name,
        "rsi_entry": v.get("rsi_entry"),
        "rp_entry": v.get("rp_entry"),
        "mom10_entry": v.get("mom10_entry"),
        "require_ema50": v.get("require_ema50"),
        "sell_rsi": v.get("sell_rsi"),
        "bad_mom_exit": v.get("bad_mom_exit"),
        "trend_exit": v.get("trend_exit"),
        "entry_above_sma200": v.get("entry_above_sma200"),
    }


def run_backtest(db_path, start_date, end_date, filters=None, account_name="backtest_run", qty=1):
    filters = filters or {}
    ensure_schema(db_path)
    # unique account name
    base_name = account_name
    c = _conn(db_path)
    try:
        existing = [r[0] for r in c.execute("SELECT name FROM paper_accounts WHERE name LIKE ?", (base_name + "%",)).fetchall()]
    finally:
        c.close()
    if base_name in existing:
        i = 2
        while f"{base_name}_{i}" in existing:
            i += 1
        base_name = f"{base_name}_{i}"
    aid = create_account(db_path, base_name, mode="backtest", start_date=start_date, end_date=end_date)["id"]
    filter_desc = ", ".join(f"{k}={v}" for k, v in (filters or {}).items())
    # trading dates
    c = _conn(db_path)
    try:
        dates = [r[0] for r in c.execute(
            "SELECT DISTINCT trade_date FROM daily_prices WHERE trade_date>=? AND trade_date<=? ORDER BY trade_date",
            (start_date, end_date)).fetchall()]
    finally:
        c.close()
    for d in dates:
        # exits first
        try:
            ss = sell_signals(db_path, d, aid)
        except Exception:
            ss = []
        for s in ss:
            if s.get("signal"):
                h = holdings(db_path, aid)
                q = h.get(s["symbol"], {}).get("qty", 0)
                if q and q > 0:
                    try:
                        sell(db_path, s["symbol"], q, account_id=aid, trade_date=d, strategy=base_name, filter_desc=filter_desc)
                    except Exception:
                        pass
        # entries
        try:
            rows = scan_entry_signals(db_path, d, filters)
        except Exception:
            rows = []
        h = holdings(db_path, aid)
        for r in rows:
            sym = r["symbol"]
            if sym in h:
                continue
            try:
                buy(db_path, sym, qty, account_id=aid, trade_date=d, strategy=base_name, filter_desc=filter_desc)
            except Exception:
                pass
            h = holdings(db_path, aid)
    # compute win rate from orders
    orders = _conn(db_path)
    try:
        rows = orders.execute(
            "SELECT symbol, side, qty, price, trade_date FROM paper_orders WHERE account_id=? ORDER BY trade_date, id",
            (aid,)).fetchall()
    finally:
        orders.close()
    lots = {}
    closed = 0
    wins = 0
    for r in rows:
        sym = r["symbol"]
        if r["side"] == "BUY":
            lots.setdefault(sym, []).append([r["qty"], r["price"]])
        else:
            remaining = r["qty"]
            while remaining > 0 and lots.get(sym):
                lot = lots[sym][0]
                take = min(remaining, lot[0])
                closed += take
                if r["price"] > lot[1]:
                    wins += take
                lot[0] -= take
                remaining -= take
                if lot[0] <= 0:
                    lots[sym].pop(0)
    rp = realized_pnl(db_path, aid)
    win_rate = round(wins / closed * 100, 1) if closed else 0.0
    return {"accountId": aid, "name": base_name, "trades": closed, "winRate": win_rate, "realizedPnl": rp.get("realizedPnl", 0)}
