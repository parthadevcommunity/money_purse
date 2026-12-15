#!/usr/bin/env python3
"""Fetch historical financial statements from the Upstox Company Fundamentals API.

Usage:
    export UPSTOX_ACCESS_TOKEN=your_token
    python3 market_analytics/upstox_fundamentals_loader.py --symbol TITAN

The script prints income statement, balance sheet, and cash flow JSON.
It needs a valid Upstox access token. Get one from the Upstox developer portal.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "nse_stock_prices.sqlite3"
BASE = "https://api.upstox.com/v2/fundamentals"


def isin_for(symbol: str) -> str:
    conn = sqlite3.connect(DB)
    row = conn.execute("SELECT isin FROM upstox_instrument_master WHERE symbol=?", (symbol.upper(),)).fetchone()
    conn.close()
    if not row or not row[0]:
        raise SystemExit(f"No ISIN found for {symbol}")
    return row[0]


def fetch(endpoint: str, isin: str, token: str, params: dict | None = None) -> dict:
    url = f"{BASE}/{isin}/{endpoint}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    r = requests.get(url, headers=headers, params=params or {}, timeout=60)
    r.raise_for_status()
    return r.json()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", help="Single NSE symbol")
    parser.add_argument("--all", action="store_true", help="Fetch all symbols in upstox_instrument_master")
    parser.add_argument("--out-dir", default="upstox_fundamentals_raw", help="Output directory for --all")
    parser.add_argument("--token", default=os.getenv("UPSTOX_ACCESS_TOKEN"))
    parser.add_argument("--type", default="consolidated", choices=["consolidated", "standalone"])
    parser.add_argument("--time-period", default="yearly", choices=["yearly", "quarterly"])
    args = parser.parse_args()
    if not args.token:
        raise SystemExit("Set UPSTOX_ACCESS_TOKEN or pass --token")
    if args.all:
        conn = sqlite3.connect(DB)
        symbols = [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM upstox_instrument_master ORDER BY symbol").fetchall()]
        conn.close()
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        for idx, sym in enumerate(symbols, 1):
            try:
                isin = isin_for(sym)
            except SystemExit:
                continue
            payload = {}
            for endpoint in ("income-statement", "balance-sheet", "cash-flow"):
                params = {"type": args.type, "fs": "true"}
                if endpoint == "income-statement":
                    params["time_period"] = args.time_period
                try:
                    payload[endpoint] = fetch(endpoint, isin, args.token, params)
                except Exception as e:
                    payload[endpoint] = {"error": str(e)}
            (out / f"{sym}.json").write_text(json.dumps(payload, indent=2))
            if idx % 25 == 0:
                print(f"Fetched {idx}/{len(symbols)}", file=sys.stderr, flush=True)
        print(f"Done. Saved {len(symbols)} files to {out}", file=sys.stderr)
        return
    if not args.symbol:
        raise SystemExit("Pass --symbol or --all")
    isin = isin_for(args.symbol)
    print(f"ISIN for {args.symbol}: {isin}", file=sys.stderr)
    for endpoint in ("income-statement", "balance-sheet", "cash-flow"):
        params = {"type": args.type, "fs": "true"}
        if endpoint == "income-statement":
            params["time_period"] = args.time_period
        data = fetch(endpoint, isin, args.token, params)
        print(f"\n===== {endpoint} =====")
        print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
