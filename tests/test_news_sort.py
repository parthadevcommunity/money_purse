import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from market_analytics.tools import trendlyne_news as tn
from market_analytics.tools.nse_search_app import NseSearchHandler


class QuietHandler(NseSearchHandler):
    def log_message(self, format, *args):
        pass


class NewsApiSortTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.sqlite3"
        db = sqlite3.connect(self.db_path)
        db.execute(
            """CREATE TABLE trendlyne_news (
                post_id TEXT PRIMARY KEY, title TEXT, url TEXT, image_url TEXT,
                author TEXT, published_at TEXT, category TEXT, content TEXT,
                scraped_at TEXT NOT NULL, published_at_utc TEXT, symbols TEXT,
                summary TEXT, source TEXT, fetch_status TEXT, fetch_error TEXT
            )"""
        )
        rows = [
            ("u1|a", "Old story", "https://x/1", None, "A", "30 Dec 2026",
             None, None, "2026-12-31T01:00:00+00:00",
             "2026-12-29T18:30:00+00:00", None, None, "trendlyne", "partial", None),
            ("u2|b", "Newest story", "https://x/2", None, "B",
             "30 Dec, 2026  3:37 PM (IST)", None, None,
             "2026-12-31T01:00:00+00:00", "2026-12-30T10:07:00+00:00",
             None, None, "trendlyne", "partial", None),
            ("u3|c", "Mid story", "https://x/3", None, "C",
             "30 Dec, 2026 11:50 AM (IST)", None, None,
             "2026-12-31T01:00:00+00:00", "2026-12-30T06:20:00+00:00",
             None, None, "trendlyne", "partial", None),
        ]
        db.executemany(
            "INSERT INTO trendlyne_news VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        db.commit()
        db.close()
        QuietHandler.database_path = self.db_path
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as response:
            return json.loads(response.read().decode())

    def test_news_sorted_latest_first(self):
        rows = self._get("/api/news?limit=10")["results"]
        self.assertEqual(
            [r["title"] for r in rows],
            ["Newest story", "Mid story", "Old story"],
        )
        self.assertNotIn("_sort_rowid", rows[0])

    def test_news_date_filter_uses_ist_day(self):
        url = "/api/news?" + urllib.parse.urlencode({"date": "30 Dec 2026"})
        self.assertEqual(len(self._get(url)["results"]), 3)
        url = "/api/news?" + urllib.parse.urlencode({"date": "29 Dec 2026"})
        self.assertEqual(self._get(url)["results"], [])

    def test_news_dates_endpoint(self):
        self.assertEqual(self._get("/api/news/dates")["dates"], ["30 Dec 2026"])


class TrendlyneSaveTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        tn._ensure_schema(self.db)

    def tearDown(self):
        self.db.close()

    def _row(self, post_id, title, published_at, url="https://x/1"):
        return {
            "post_id": post_id, "title": title, "url": url,
            "published_at": published_at, "content": None,
        }

    def test_carousel_row_gets_exact_time_and_no_duplicate(self):
        carousel = self._row("https://x/1|30 Dec 2026", "Deal wins",
                             "30 Dec 2026")
        api = self._row("https://x/1|30 Dec, 2026  3:37 PM (IST)", "Deal wins",
                        "30 Dec, 2026  3:37 PM (IST)")
        self.assertEqual(tn.save(self.db, [carousel]), 1)
        self.assertEqual(tn.save(self.db, [api]), 0)
        rows = self.db.execute(
            "SELECT COUNT(*), MAX(published_at) FROM trendlyne_news"
        ).fetchone()
        self.assertEqual(rows[0], 1)
        self.assertEqual(rows[1], "30 Dec, 2026  3:37 PM (IST)")

    def test_same_url_different_title_same_day_stays_separate(self):
        first = self._row("https://x/1|a", "Story A", "30 Dec 2026")
        second = self._row("https://x/1|b", "Story B", "31 Dec 2026")
        self.assertEqual(tn.save(self.db, [first, second]), 2)
        count = self.db.execute("SELECT COUNT(*) FROM trendlyne_news").fetchone()[0]
        self.assertEqual(count, 2)

    def test_schema_removes_exact_duplicates(self):
        self.db.execute("DROP INDEX idx_trendlyne_news_url_day_title")
        rows = [
            ("https://x/1|30 Dec 2026", "Deal wins", "https://x/1",
             "30 Dec 2026", None, "2026-12-29T18:30:00+00:00"),
            ("https://x/1|30 Dec, 2026  3:37 PM (IST)", "Deal wins",
             "https://x/1", "30 Dec, 2026  3:37 PM (IST)", "body",
             "2026-12-30T10:07:00+00:00"),
        ]
        for post_id, title, url, published, content, utc in rows:
            self.db.execute(
                "INSERT INTO trendlyne_news(post_id, title, url, published_at, "
                "content, scraped_at, published_at_utc, source) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (post_id, title, url, published, content,
                 "2026-12-31T01:00:00+00:00", utc, "trendlyne"),
            )
        tn._ensure_schema(self.db)
        kept = self.db.execute(
            "SELECT post_id, content FROM trendlyne_news"
        ).fetchall()
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0][0], "https://x/1|30 Dec, 2026  3:37 PM (IST)")
        self.assertEqual(kept[0][1], "body")


if __name__ == "__main__":
    unittest.main()
