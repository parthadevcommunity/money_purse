#!/usr/bin/env python3
"""Buy and sell on a MegaBull paper account. Delivery (CNC) orders only.

Setup:
  pip install requests
  export MEGABULL_API_KEY=your_key      # from the profile at trade.megabull.in

Commands:
  python megabull_trade.py cash
  python megabull_trade.py holdings
  python megabull_trade.py orders
  python megabull_trade.py price RELIANCE
  python megabull_trade.py buy RELIANCE 5               # dry run
  python megabull_trade.py buy RELIANCE 5 --execute     # sends the order
  python megabull_trade.py sell RELIANCE 5 --execute
  python megabull_trade.py buy RELIANCE 5 --limit 1200 --execute

To add your own rules, import MegaBull and call buy() or sell().
"""

import argparse
import csv
import io
import os
import sys

import requests

BASE = "https://api.megabull.in"


class MegaBull:
    def __init__(self, api_key=None):
        key = api_key or os.environ.get("MEGABULL_API_KEY")
        if not key:
            raise RuntimeError("Set MEGABULL_API_KEY first")
        self.headers = {"api-key": key}
        self._tokens = None

    def _call(self, method, path, **kwargs):
        resp = requests.request(method, BASE + path, headers=self.headers, timeout=20, **kwargs)
        if not resp.ok:
            raise RuntimeError(f"{method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    def cash(self):
        user = self._call("GET", "/api/user/my")
        return float(user.get("data", user)["virtualMoneyLeft"])

    def holdings(self):
        """Symbol to quantity. Sold rows stay in the API with quantity 0."""
        rows = self._call("GET", "/api/holding/my")
        return {r["instrumentName"]: int(r["qty"]) for r in rows if int(r["qty"]) > 0}

    def orders(self):
        """Today's orders."""
        data = self._call("GET", "/api/order/my")
        return data.get("open", []) + data.get("executed", [])

    def token(self, symbol):
        if self._tokens is None:
            url = self._call("GET", "/api/marketwatch/instruments")["downloadUrl"]
            resp = requests.get(url, timeout=60)  # public file: do not send the key
            resp.raise_for_status()
            rows = csv.DictReader(io.StringIO(resp.text))
            self._tokens = {r["tradingSymbol"]: r["instrumentToken"] for r in rows}
        if symbol not in self._tokens:
            raise RuntimeError(f"Unknown symbol: {symbol}")
        return self._tokens[symbol]

    def price(self, symbol):
        return float(self._call("GET", f"/api/marketwatch/ltp/{self.token(symbol)}")["ltp"])

    def buy(self, symbol, qty, limit=None, force=False):
        return self._order("BUY", symbol, qty, limit, force)

    def sell(self, symbol, qty, limit=None, force=False):
        held = self.holdings().get(symbol, 0)
        if qty > held:
            raise RuntimeError(f"You hold {held} {symbol}. Cannot sell {qty}.")
        return self._order("SELL", symbol, qty, limit, force)

    def _order(self, side, symbol, qty, limit, force):
        if qty <= 0:
            raise RuntimeError("Quantity must be above 0")
        # Stops a repeat order when a script runs twice. Cancelled orders do not count.
        repeat = any(o["instrumentName"] == symbol and o["type"] == side
                     and o["status"] != "CANCELLED" for o in self.orders())
        if repeat and not force:
            raise RuntimeError(f"A {side} order for {symbol} exists today. Use --force to repeat.")
        body = {"instrumentToken": str(self.token(symbol)), "qty": int(qty), "type": side,
                "duration": "CNC", "orderType": "LIMIT" if limit else "MKT",
                "price": limit or 0}
        return self._call("POST", "/api/order/buysell", json=body)


def main():
    parser = argparse.ArgumentParser(description="MegaBull paper trading")
    parser.add_argument("command", choices=["cash", "holdings", "orders", "price", "buy", "sell"])
    parser.add_argument("symbol", nargs="?", type=str.upper)
    parser.add_argument("qty", nargs="?", type=int)
    parser.add_argument("--limit", type=float, help="limit price; default is a market order")
    parser.add_argument("--execute", action="store_true", help="send the order")
    parser.add_argument("--force", action="store_true", help="allow a repeat order today")
    args = parser.parse_args()
    if args.command in ("price", "buy", "sell") and not args.symbol:
        parser.error("give a symbol")
    if args.command in ("buy", "sell") and args.qty is None:
        parser.error("give a quantity")

    api = MegaBull()
    if args.command == "cash":
        print(f"{api.cash():,.2f}")
    elif args.command == "holdings":
        for symbol, qty in api.holdings().items():
            print(f"{symbol:<14}{qty:>6}")
    elif args.command == "orders":
        for o in api.orders():
            print(o["createdTimestamp"][:19], o["type"], o["instrumentName"], o["qty"],
                  o["price"], o["status"])
    elif args.command == "price":
        print(api.price(args.symbol))
    elif not args.execute:
        price = args.limit or api.price(args.symbol)
        print(f"DRY RUN: {args.command} {args.qty} {args.symbol} @ ~{price} "
              f"= {args.qty * price:,.0f}. Add --execute to send.")
    else:
        send = api.buy if args.command == "buy" else api.sell
        o = send(args.symbol, args.qty, args.limit, args.force)
        print(o["status"], o["type"], o["instrumentName"], o["qty"], o["price"])


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, requests.RequestException) as err:
        sys.exit(f"Error: {err}")
