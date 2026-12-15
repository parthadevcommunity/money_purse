"""Serve a page listing stocks breaking out to multi-year highs."""

from __future__ import annotations

import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from market_analytics import PROJECT_ROOT
from market_analytics.momentum.breakout_stocks import find_breakouts

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
HTML = ROOT / "web" / "breakout.html"

_CACHE: dict[int, list[dict]] = {}


def get_breakouts(database: Path, lookback_years: int) -> list[dict]:
    if lookback_years not in _CACHE:
        _CACHE[lookback_years] = find_breakouts(database, lookback_years=lookback_years)
    return _CACHE[lookback_years]


class BreakoutHandler(BaseHTTPRequestHandler):
    database_path: Path

    def do_GET(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)

        if route == "/api/breakouts":
            try:
                lookback_years = int(query.get("lookback_years", ["3"])[0])
            except ValueError:
                lookback_years = 3
            if lookback_years < 1:
                lookback_years = 1
            if lookback_years > 10:
                lookback_years = 10
            try:
                min_volume_ratio = float(query.get("min_volume_ratio", ["0"])[0])
            except ValueError:
                min_volume_ratio = 0.0
            q = (query.get("q", [""])[0] or "").strip().lower()
            sector = (query.get("sector", [""])[0] or "").strip()
            cap = (query.get("market_cap", [""])[0] or "").strip()

            rows = get_breakouts(self.database_path, lookback_years)
            filtered = []
            for row in rows:
                if min_volume_ratio and (row.get("volume_ratio") or 0) < min_volume_ratio:
                    continue
                if sector and row.get("sector") != sector:
                    continue
                if cap and row.get("market_cap") != cap:
                    continue
                if q:
                    haystack = " ".join(
                        str(row.get(key, "") or "")
                        for key in ("symbol", "company", "sector", "market_cap")
                    ).lower()
                    if q not in haystack:
                        continue
                filtered.append(row)
            body = json.dumps({"rows": filtered, "count": len(filtered)}).encode()
            self._respond_json(body)
            return

        if route == "/api/filters":
            rows = get_breakouts(self.database_path, 3)
            sectors = sorted({r.get("sector") for r in rows if r.get("sector")})
            caps = sorted({r.get("market_cap") for r in rows if r.get("market_cap")})
            body = json.dumps({"sectors": sectors, "market_caps": caps}).encode()
            self._respond_json(body)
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
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument("--database", type=Path, default=DATABASE)
    args = parser.parse_args()
    BreakoutHandler.database_path = args.database
    server = ThreadingHTTPServer(("127.0.0.1", args.port), BreakoutHandler)
    print(f"Breakout stocks: {args.database}\nOpen http://127.0.0.1:{args.port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
