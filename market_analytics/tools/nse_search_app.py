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

        if route == "/api/news/dates":
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                rows = db.execute(
                    "SELECT published_at FROM trendlyne_news ORDER BY rowid DESC"
                ).fetchall()
            finally:
                db.close()
            import re as _re
            seen = set()
            dates = []
            for r in rows:
                pa = r["published_at"] or ""
                m = _re.search(r"\d{1,2} \w{3},? \d{4}", pa)
                date_part = m.group(0) if m else pa.strip()
                if date_part and date_part not in seen:
                    seen.add(date_part)
                    dates.append(date_part)
            import re as _re
            from datetime import datetime as _dt
            def _dkey(x):
                m = _re.search(r"(\d{1,2}) (\w{3}),? (\d{4})", x)
                if m:
                    try:
                        return _dt.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%d %b %Y")
                    except ValueError:
                        pass
                return _dt.min
            dates.sort(key=_dkey, reverse=True)
            body = json.dumps({"dates": dates}).encode()
            self._respond_json(body)
            return

        if route == "/api/news":
            q = query.get("q", [""])[0].strip()
            date = query.get("date", [""])[0].strip()
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                where = []
                params = []
                if q:
                    where.append("(title LIKE ? OR content LIKE ? OR category LIKE ? OR author LIKE ? OR published_at LIKE ?)")
                    params += [f"%{q}%"] * 5
                if date:
                    where.append("published_at LIKE ?")
                    params.append(date + "%")
                sql = "SELECT post_id, title, url, image_url, author, published_at, category, content FROM trendlyne_news"
                if where:
                    sql += " WHERE " + " AND ".join(where)
                sql += " ORDER BY rowid ASC"
                # limit applied after Python sort for news
                _limit = limit
                rows = db.execute(sql, params).fetchall()
                results = [dict(r) for r in rows]
                for r in results:
                    c = r.get("content")
                    if c and len(c) > 300:
                        r["content"] = c[:300] + "…"
                # Sort by published date/time descending (latest first).
                import re as _re
                from datetime import datetime as _dt
                def _key(r):
                    pa = r.get("published_at") or ""
                    m = _re.search(r"(\d{1,2}) (\w{3}),? (\d{4}).*?(\d{1,2}):(\d{2}) (AM|PM)", pa)
                    if m:
                        day, mon, year, hh, mm, ap = m.groups()
                        try:
                            base = _dt.strptime(f"{day} {mon} {year}", "%d %b %Y")
                            h = int(hh); mnt = int(mm)
                            if ap == "PM" and h != 12:
                                h += 12
                            if ap == "AM" and h == 12:
                                h = 0
                            return base.replace(hour=h, minute=mnt)
                        except ValueError:
                            pass
                    m2 = _re.search(r"(\d{1,2}) (\w{3}),? (\d{4})", pa)
                    if m2:
                        try:
                            return _dt.strptime(f"{m2.group(1)} {m2.group(2)} {m2.group(3)}", "%d %b %Y")
                        except ValueError:
                            pass
                    return _dt.min
                results.sort(key=_key, reverse=True)
                results = results[:_limit]
            finally:
                db.close()
            body = json.dumps({"results": results}).encode()
            self._respond_json(body)
            return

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
