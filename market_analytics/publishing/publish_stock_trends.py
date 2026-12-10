#!/usr/bin/env python3
"""Export watchlisted stock trend analysis as static GitHub Pages JSON."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from market_analytics import PROJECT_ROOT
from market_analytics.momentum.stock_trend import build_payload, list_symbols

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
WATCHLIST = ROOT / "data" / "stock_watchlist.txt"
PUBLIC_DIR = ROOT / "docs" / "stock-trends"
DEFAULT_WATCHLIST = ["RELIANCE", "TCS", "INFY", "HDFCBANK"]


def _read_watchlist() -> list[str]:
    if not WATCHLIST.is_file():
        WATCHLIST.parent.mkdir(parents=True, exist_ok=True)
        WATCHLIST.write_text("\n".join(DEFAULT_WATCHLIST) + "\n", encoding="utf-8")
    symbols: list[str] = []
    seen: set[str] = set()
    for raw in WATCHLIST.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        symbol = line.split()[0].upper()
        if symbol and symbol not in seen:
            seen.add(symbol)
            symbols.append(symbol)
    return symbols


def _write_watchlist(symbols: list[str]) -> None:
    WATCHLIST.parent.mkdir(parents=True, exist_ok=True)
    WATCHLIST.write_text("\n".join(symbols) + "\n", encoding="utf-8")


def add_symbols(symbols: list[str]) -> list[str]:
    current = _read_watchlist()
    seen = set(current)
    for symbol in symbols:
        symbol = symbol.strip().upper()
        if symbol and symbol not in seen:
            seen.add(symbol)
            current.append(symbol)
    _write_watchlist(current)
    return current


def remove_symbols(symbols: list[str]) -> list[str]:
    to_remove = {s.strip().upper() for s in symbols}
    current = [s for s in _read_watchlist() if s not in to_remove]
    _write_watchlist(current)
    return current


def export_stock_trends() -> int:
    if not DATABASE.is_file():
        raise SystemExit(f"Database not found: {DATABASE}")
    symbols = _read_watchlist()
    if not symbols:
        raise SystemExit("Watchlist is empty. Add symbols first.")
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    exported = 0
    for symbol in symbols:
        try:
            payload = build_payload(DATABASE, symbol)
        except ValueError as error:
            print(f"SKIP {symbol}: {error}")
            continue
        target = PUBLIC_DIR / f"{symbol}.json"
        target.write_text(
            json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n",
            encoding="utf-8",
        )
        exported += 1
        print(f"Published {symbol} ({len(payload['rows'])} sessions).")
    index = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "symbols": symbols,
    }
    (PUBLIC_DIR / "index.json").write_text(
        json.dumps(index, separators=(",", ":"), allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(f"Exported {exported} of {len(symbols)} watchlisted symbol(s).")
    return exported


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--add", action="append", dest="add_symbols",
                        help="Add a symbol to the watchlist (repeatable)")
    parser.add_argument("--remove", action="append", dest="remove_symbols",
                        help="Remove a symbol from the watchlist (repeatable)")
    parser.add_argument("--list", action="store_true", help="Print the watchlist and exit")
    args = parser.parse_args()

    if args.add_symbols:
        current = add_symbols(args.add_symbols)
        print("Watchlist:", ", ".join(current))
    if args.remove_symbols:
        current = remove_symbols(args.remove_symbols)
        print("Watchlist:", ", ".join(current))
    if args.list:
        print("\n".join(_read_watchlist()))
        return
    if not args.add_symbols and not args.remove_symbols:
        export_stock_trends()


if __name__ == "__main__":
    main()
