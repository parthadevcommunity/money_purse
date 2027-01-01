"""Local paper trading helpers (MegaBull-style, multi-account, backtest dates)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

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
        c.executescript("""
        CREATE TABLE IF NOT EXISTS paper_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            virtual_money REAL NOT NULL DEFAULT 500000.0,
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
        rows = c.execute("SELECT id, name, virtual_money, created_at FROM paper_accounts ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def create_account(db_path, name, starting_cash=STARTING_CASH):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        c.execute(
            "INSERT INTO paper_accounts (name, virtual_money, created_at) VALUES (?,?,?)",
            (name, starting_cash, now),
        )
        c.commit()
        row = c.execute("SELECT id, name, virtual_money, created_at FROM paper_accounts WHERE name=?", (name,)).fetchone()
        return dict(row)
    finally:
        c.close()


def get_account(db_path, account_id):
    ensure_schema(db_path)
    c = _conn(db_path)
    try:
        row = c.execute("SELECT id, name, virtual_money, created_at FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            return None
        return dict(row)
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
        row = c.execute("SELECT virtual_money FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        cash = row["virtual_money"] if row else 0.0
        return {"accountId": account_id, "cash": cash}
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


def buy(db_path, symbol, qty, account_id=None, limit=None, trade_date=None, force=False):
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
            "INSERT INTO paper_orders (account_id, symbol, side, qty, price, order_type, status, trade_date, created_at, executed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (account_id, symbol, "BUY", qty, exec_price, "LIMIT" if limit else "MKT", "EXECUTED", td, now, now),
        )
        c.commit()
        return {"status": "EXECUTED", "side": "BUY", "symbol": symbol, "qty": qty, "price": exec_price, "tradeDate": td, "accountId": account_id}
    finally:
        c.close()


def sell(db_path, symbol, qty, account_id=None, limit=None, trade_date=None, force=False):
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
            "INSERT INTO paper_orders (account_id, symbol, side, qty, price, order_type, status, trade_date, created_at, executed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (account_id, symbol, "SELL", qty, exec_price, "LIMIT" if limit else "MKT", "EXECUTED", td, now, now),
        )
        c.commit()
        return {"status": "EXECUTED", "side": "SELL", "symbol": symbol, "qty": qty, "price": exec_price, "tradeDate": td, "accountId": account_id}
    finally:
        c.close()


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
