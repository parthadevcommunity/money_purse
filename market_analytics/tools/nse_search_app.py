"""Local web app for fast search over the NSE ticker/company index."""

from __future__ import annotations

import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from market_analytics import PROJECT_ROOT
from market_analytics.tools.nse_search_index import ensure_schema, build_index, search

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
HTML = ROOT / "web" / "nse_search.html"


class NseSearchHandler(BaseHTTPRequestHandler):
    database_path: Path

    def do_GET(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)

        if route == "/api/search":
            q = query.get("q", [""])[0]
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                ensure_schema(db)
                rows = search(db, q, limit)
            finally:
                db.close()
            body = json.dumps({"results": rows}).encode()
            self._respond_json(body)
            return

        if route == "/api/rebuild":
            db = sqlite3.connect(self.database_path, timeout=60)
            db.row_factory = sqlite3.Row
            try:
                ensure_schema(db)
                result = build_index(db)
            finally:
                db.close()
            body = json.dumps(result).encode()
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
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--database", type=Path, default=DATABASE)
    args = parser.parse_args()
    NseSearchHandler.database_path = args.database
    server = ThreadingHTTPServer(("127.0.0.1", args.port), NseSearchHandler)
    print(f"NSE search index: {args.database}\nOpen http://127.0.0.1:{args.port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSearch app stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
