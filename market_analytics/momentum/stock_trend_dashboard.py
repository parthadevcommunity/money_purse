#!/usr/bin/env python3
"""Serve a stock trend analysis page backed by cached SQLite price history."""

from __future__ import annotations

import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from market_analytics import PROJECT_ROOT
from market_analytics.momentum.stock_trend import (
    build_payload,
    list_symbols,
)

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
HTML = ROOT / "web" / "stock_trend.html"


class StockTrendHandler(BaseHTTPRequestHandler):
    database_path: Path

    def do_GET(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)

        if route == "/api/symbols":
            q = query.get("q", [None])[0]
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            symbols = list_symbols(self.database_path, q, limit)
            body = json.dumps({"symbols": symbols}).encode()
            self._respond_json(body)
            return

        if route == "/api/prices":
            symbol = query.get("symbol", [None])[0]
            if not symbol:
                body = json.dumps({"error": "symbol is required"}).encode()
                self._respond_json(body, status=400)
                return
            try:
                payload = build_payload(self.database_path, symbol)
                body = json.dumps(payload, allow_nan=False).encode()
                self._respond_json(body)
            except (OSError, ValueError, sqlite3.Error, json.JSONDecodeError) as error:
                body = json.dumps({"error": str(error)}).encode()
                self._respond_json(body, status=400)
            return

        if route in ("/", "/index.html"):
            try:
                body = HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_error(404, "Not found")

    def _respond_json(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args()
    StockTrendHandler.database_path = DATABASE
    server = ThreadingHTTPServer(("127.0.0.1", args.port), StockTrendHandler)
    print(f"Reading price history from {DATABASE}\nOpen http://127.0.0.1:{args.port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
