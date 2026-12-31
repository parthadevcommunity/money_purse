"""Import the user's Upstox portfolio into the local portfolio_stocks table.

Fetches long-term holdings and short-term positions from the Upstox API
and adds their NSE trading symbols to portfolio_stocks, so portfolio news
and portfolio alerts cover the user's real holdings.

Run:

    python3 -m market_analytics.tools.upstox_portfolio_import
    python3 -m market_analytics.tools.upstox_portfolio_import --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
HOLDINGS_URL = "https://api.upstox.com/v2/portfolio/long-term-holdings"
POSITIONS_URL = "https://api.upstox.com/v2/portfolio/short-term-positions"


def load_local_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and not os.environ.get(key, "").strip():
            os.environ[key] = value.strip().strip("\"'")


def _get(url: str, token: str) -> list[dict]:
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    r = requests.get(url, headers=headers, timeout=30)
    r.raise_for_status()
    payload = r.json()
    if payload.get("status") != "success":
        raise RuntimeError(f"Upstox API error for {url}: {payload}")
    data = payload.get("data") or []
    return data if isinstance(data, list) else []


def _symbol_of(row: dict) -> str | None:
    sym = row.get("tradingsymbol") or row.get("trading_symbol")
    if not sym:
        return None
    sym = str(sym).strip().upper()
    # Upstox sometimes appends -EQ; strip it.
    if sym.endswith("-EQ"):
        sym = sym[:-3]
    ex = (row.get("exchange") or "").upper()
    # Only import NSE holdings; BSE-only symbols are not in our news index.
    if ex and ex not in ("NSE", "NSE_EQ"):
        return None
    return sym or None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--token", default=os.environ.get("UPSTOX_ACCESS_TOKEN"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-positions", action="store_true")
    args = parser.parse_args()

    load_local_env()
    token = args.token or os.environ.get("UPSTOX_ACCESS_TOKEN")
    if not token:
        raise SystemExit("Set UPSTOX_ACCESS_TOKEN in .env or pass --token")

    db = sqlite3.connect(args.database, timeout=30)
    db.execute(
        "CREATE TABLE IF NOT EXISTS portfolio_stocks ("
        "symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL)"
    )

    collected: dict[str, dict] = {}
    for url, label in ((HOLDINGS_URL, "holdings"), (POSITIONS_URL, "positions")):
        if label == "positions" and args.no_positions:
            continue
        try:
            rows = _get(url, token)
        except Exception as exc:  # noqa: BLE001
            print(f"[{label}] fetch failed: {exc}")
            continue
        print(f"[{label}] {len(rows)} rows from Upstox")
        for row in rows:
            sym = _symbol_of(row)
            if not sym:
                continue
            collected[sym] = row

    now = datetime.now(timezone.utc).isoformat()
    print(f"\nUnique NSE symbols to import: {len(collected)}")
    for sym in sorted(collected):
        row = collected[sym]
        qty = row.get("quantity")
        avg = row.get("average_price")
        print(f"  {sym:12} qty={qty} avg={avg}")

    if args.dry_run:
        db.close()
        print("\nDry run: no changes written.")
        return

    added = 0
    for sym in collected:
        cur = db.execute(
            "INSERT OR IGNORE INTO portfolio_stocks (symbol, added_at) VALUES (?, ?)",
            (sym, now),
        )
        added += cur.rowcount
    db.commit()
    db.close()
    print(f"\nImported {added} new symbols ({len(collected) - added} already present).")


if __name__ == "__main__":
    main()
    time.sleep(0)
