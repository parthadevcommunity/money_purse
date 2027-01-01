"""Local paper trading helpers (MegaBull-style, 5 lakh virtual money)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

STARTING_CASH = 500000.0


def _conn(db_path):
    c = sqlite3.connect(db_path, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def ensure_schema(db_path):
    c = _conn(db_path)
    try:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS paper_account (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            virtual_money REAL NOT NULL DEFAULT 500000.0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS paper_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            price REAL NOT NULL,
            order_type TEXT NOT NULL DEFAULT 'MKT',
            status TEXT NOT NULL DEFAULT 'EXECUTED',
            created_at TEXT NOT NULL,
            executed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS paper_holdings (
            symbol TEXT PRIMARY KEY,
            qty INTEGER NOT NULL DEFAULT 0,
            avg_price REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        """)
        row = c.execute("SELECT COUNT(*) FROM paper_account").fetchone()
        if row[0] == 0:
            c.execute(
                "INSERT INTO paper_account (id, virtual_money, created_at) VALUES (1, ?, ?)",
                (STARTING_CASH, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
        c.commit()
    finally:
        c.close()


def _latest_close(db_path, symbol):
    c = _conn(db_path)
    try:
        row = c.execute(
            "SELECT close FROM daily_prices WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1",
            (symbol.upper(),),
        ).fetchone()
        if row is None:
            return None
        return float(row["close"])
    finally:
        c.close()


def account(db_path):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT virtual_money, created_at FROM paper_account WHERE id=1").fetchone()
        return {"virtualMoneyLeft": row["virtual_money"], "createdAt": row["created_at"]}
    finally:
        c.close()


def holdings(db_path):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        rows = c.execute("SELECT symbol, qty, avg_price, updated_at FROM paper_holdings WHERE qty > 0").fetchall()
        return {r["symbol"]: {"qty": r["qty"], "avgPrice": r["avg_price"], "updatedAt": r["updated_at"]} for r in rows}
    finally:
        c.close()


def orders(db_path, limit=100):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        rows = c.execute(
            "SELECT * FROM paper_orders ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def price(db_path, symbol):
    p = _latest_close(db_path, symbol)
    if p is None:
        raise ValueError(f"No price data for {symbol}")
    return p


def buy(db_path, symbol, qty, limit=None, force=False):
    symbol = symbol.upper()
    if qty <= 0:
        raise ValueError("Quantity must be above 0")
    ensure_schema(db_path)
    ltp = _latest_close(db_path, symbol)
    if ltp is None:
        raise ValueError(f"No price data for {symbol}")
    exec_price = float(limit) if limit else ltp
    total = qty * exec_price
    c = _conn(db_path)
    try:
        cash = c.execute("SELECT virtual_money FROM paper_account WHERE id=1").fetchone()["virtual_money"]
        if total > cash:
            raise ValueError(f"Not enough cash: need {total:.2f}, have {cash:.2f}")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # update cash
        c.execute("UPDATE paper_account SET virtual_money = virtual_money - ? WHERE id=1", (total,))
        # update holdings (avg price)
        row = c.execute("SELECT qty, avg_price FROM paper_holdings WHERE symbol=?", (symbol,)).fetchone()
        if row:
            old_qty = row["qty"]
            old_avg = row["avg_price"]
            new_qty = old_qty + qty
            new_avg = (old_qty * old_avg + qty * exec_price) / new_qty if new_qty > 0 else 0
            c.execute(
                "UPDATE paper_holdings SET qty=?, avg_price=?, updated_at=? WHERE symbol=?",
                (new_qty, new_avg, now, symbol),
            )
        else:
            c.execute(
                "INSERT INTO paper_holdings (symbol, qty, avg_price, updated_at) VALUES (?,?,?,?)",
                (symbol, qty, exec_price, now),
            )
        # record order
        c.execute(
            "INSERT INTO paper_orders (symbol, side, qty, price, order_type, status, created_at, executed_at) VALUES (?,?,?,?,?,?,?,?)",
            (symbol, "BUY", qty, exec_price, "LIMIT" if limit else "MKT", "EXECUTED", now, now),
        )
        c.commit()
        return {"status": "EXECUTED", "side": "BUY", "symbol": symbol, "qty": qty, "price": exec_price}
    finally:
        c.close()


def sell(db_path, symbol, qty, limit=None, force=False):
    symbol = symbol.upper()
    if qty <= 0:
        raise ValueError("Quantity must be above 0")
    ensure_schema(db_path)
    ltp = _latest_close(db_path, symbol)
    if ltp is None:
        raise ValueError(f"No price data for {symbol}")
    exec_price = float(limit) if limit else ltp
    c = _conn(db_path)
    try:
        row = c.execute("SELECT qty FROM paper_holdings WHERE symbol=?", (symbol,)).fetchone()
        held = row["qty"] if row else 0
        if qty > held:
            raise ValueError(f"You hold {held} {symbol}. Cannot sell {qty}.")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        total = qty * exec_price
        c.execute("UPDATE paper_account SET virtual_money = virtual_money + ? WHERE id=1", (total,))
        new_qty = held - qty
        if new_qty > 0:
            c.execute("UPDATE paper_holdings SET qty=?, updated_at=? WHERE symbol=?", (new_qty, now, symbol))
        else:
            c.execute("DELETE FROM paper_holdings WHERE symbol=?", (symbol,))
        c.execute(
            "INSERT INTO paper_orders (symbol, side, qty, price, order_type, status, created_at, executed_at) VALUES (?,?,?,?,?,?,?,?)",
            (symbol, "SELL", qty, exec_price, "LIMIT" if limit else "MKT", "EXECUTED", now, now),
        )
        c.commit()
        return {"status": "EXECUTED", "side": "SELL", "symbol": symbol, "qty": qty, "price": exec_price}
    finally:
        c.close()


def pnl(db_path):
    ensure_schema(db_path)
    h = holdings(db_path)
    total_value = 0.0
    total_cost = 0.0
    for sym, info in h.items():
        try:
            ltp = _latest_close(db_path, sym)
        except Exception:
            ltp = info["avgPrice"]
        total_value += info["qty"] * ltp
        total_cost += info["qty"] * info["avgPrice"]
    acc = account(db_path)
    return {
        "cash": acc["virtualMoneyLeft"],
        "holdingsValue": total_value,
        "totalValue": acc["virtualMoneyLeft"] + total_value,
        "unrealizedPnl": total_value - total_cost,
    }


def reset(db_path):
    c = _conn(db_path)
    try:
        c.execute("DELETE FROM paper_orders")
        c.execute("DELETE FROM paper_holdings")
        c.execute("UPDATE paper_account SET virtual_money = ? WHERE id = 1", (STARTING_CASH,))
        c.commit()
    finally:
        c.close()
    return {"ok": True, "virtualMoneyLeft": STARTING_CASH}
