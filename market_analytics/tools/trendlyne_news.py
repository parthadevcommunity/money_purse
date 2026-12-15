"""Fetch Trendlyne market news from the markets-today page and store it in SQLite.

The markets-today page loads its news carousel from a separate endpoint. This
module fetches that endpoint, parses the news cards, optionally fetches each
article body, and upserts the rows into a ``trendlyne_news`` table.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
MARKETS_TODAY_URL = "https://trendlyne.com/markets-today/"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS trendlyne_news (
            post_id TEXT PRIMARY KEY,
            title TEXT,
            url TEXT UNIQUE,
            image_url TEXT,
            author TEXT,
            published_at TEXT,
            category TEXT,
            content TEXT,
            scraped_at TEXT NOT NULL
        )"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_trendlyne_news_published_at "
        "ON trendlyne_news(published_at)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_trendlyne_news_category "
        "ON trendlyne_news(category)"
    )
    db.commit()


def _init_fetch_url(session: requests.Session) -> str:
    response = session.get(MARKETS_TODAY_URL, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    node = soup.select_one("[data-initfetchurl]")
    if not node or not node.get("data-initfetchurl"):
        raise RuntimeError("Could not find news carousel fetch URL on markets-today page")
    return str(node["data-initfetchurl"])


def _parse_cards(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select(".n-card")
    rows: list[dict[str, Any]] = []
    for card in cards:
        title_link = card.select_one("h5.title a")
        if not title_link:
            continue
        title = title_link.get_text(strip=True)
        url = title_link.get("href", "").strip()
        match = re.search(r"/posts/(\d+)/", url)
        post_id = match.group(1) if match else url
        image = card.select_one("img")
        image_url = image.get("src") if image else None
        author_link = card.select_one("a.floatR")
        author = author_link.get_text(strip=True) if author_link else None
        if author and author.lower().startswith("by "):
            author = author[3:].strip()
        sub = card.select_one(".sub-title")
        published_at = None
        category = None
        if sub:
            paragraphs = sub.find_all("p")
            if paragraphs:
                published_at = paragraphs[0].get_text(strip=True) or None
            if len(paragraphs) > 1:
                category_link = paragraphs[1].find("a")
                category = (category_link.get_text(strip=True) if category_link
                            else paragraphs[1].get_text(strip=True)) or None
        rows.append({
            "post_id": post_id,
            "title": title,
            "url": url,
            "image_url": image_url,
            "author": author,
            "published_at": published_at,
            "category": category,
        })
    return rows


def _fetch_article_body(session: requests.Session, url: str) -> str | None:
    try:
        response = session.get(url, timeout=30)
        response.raise_for_status()
    except requests.RequestException:
        return None
    # Prefer JSON-LD articleBody.
    for script in re.finditer(
        r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
        response.text, re.S | re.I,
    ):
        try:
            payload = json.loads(script.group(1))
        except json.JSONDecodeError:
            continue
        candidates = payload if isinstance(payload, list) else [payload]
        for item in candidates:
            if isinstance(item, dict) and item.get("articleBody"):
                body = item["articleBody"]
                if isinstance(body, str):
                    # articleBody may contain HTML; strip tags lightly.
                    text = re.sub(r"<[^>]+>", " ", body)
                    text = re.sub(r"\s+", " ", text).strip()
                    if text:
                        return text
    # Fallback: meta description.
    match = re.search(
        r'<meta[^>]+name="description"[^>]+content="([^"]*)"', response.text, re.I
    )
    if match:
        return match.group(1).strip()
    return None


def scrape(limit: int | None = None, fetch_content: bool = True,
           delay: float = 0.5) -> list[dict[str, Any]]:
    session = _session()
    fetch_url = _init_fetch_url(session)
    response = session.get(fetch_url, headers={"X-Requested-With": "XMLHttpRequest"},
                          timeout=30)
    response.raise_for_status()
    rows = _parse_cards(response.text)
    if limit is not None:
        rows = rows[:max(0, limit)]
    if fetch_content:
        for row in rows:
            row["content"] = _fetch_article_body(session, row["url"])
            if delay:
                time.sleep(delay)
    else:
        for row in rows:
            row["content"] = None
    return rows


def save(db: sqlite3.Connection, rows: list[dict[str, Any]]) -> int:
    _ensure_schema(db)
    scraped_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = 0
    for row in rows:
        db.execute(
            """INSERT INTO trendlyne_news(
                post_id, title, url, image_url, author, published_at,
                category, content, scraped_at
            ) VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(post_id) DO UPDATE SET
                title=excluded.title, url=excluded.url, image_url=excluded.image_url,
                author=excluded.author, published_at=excluded.published_at,
                category=excluded.category, content=COALESCE(excluded.content, trendlyne_news.content),
                scraped_at=excluded.scraped_at""",
            (
                row["post_id"], row.get("title"), row.get("url"),
                row.get("image_url"), row.get("author"), row.get("published_at"),
                row.get("category"), row.get("content"), scraped_at,
            ),
        )
        count += 1
    db.commit()
    return count


def run(database: Path = DEFAULT_DATABASE, *, limit: int | None = None,
        fetch_content: bool = True, delay: float = 0.5) -> dict[str, Any]:
    rows = scrape(limit=limit, fetch_content=fetch_content, delay=delay)
    db = sqlite3.connect(database, timeout=60)
    try:
        db.row_factory = sqlite3.Row
        saved = save(db, rows)
    finally:
        db.close()
    return {"fetched": len(rows), "saved": saved, "database": str(database)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--limit", type=int, help="Limit number of news items")
    parser.add_argument("--no-content", action="store_true",
                        help="Skip fetching full article bodies")
    parser.add_argument("--delay", type=float, default=0.5,
                        help="Delay between article fetches (seconds)")
    args = parser.parse_args()
    result = run(args.database, limit=args.limit,
                 fetch_content=not args.no_content, delay=args.delay)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
