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
from datetime import datetime, timedelta
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

from market_analytics import PROJECT_ROOT
from market_analytics.tools.news_schema import (
    SymbolTagger,
    _is_market_wrap,
    ensure_news_columns,
    make_summary,
    to_utc_iso,
)

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
MARKETS_TODAY_URL = "https://trendlyne.com/markets-today/"
NEWS_BY_TRENDLYNE_URL = "https://trendlyne.com/api/stock/news-by-trendlyne/"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _get_with_retry(session: requests.Session, url: str, *,
                    params: dict[str, Any] | None = None,
                    headers: dict[str, str] | None = None,
                    timeout: float = 60, attempts: int = 2) -> requests.Response:
    """GET with one retry, so a short network timeout does not fail a run."""
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = session.get(url, params=params, headers=headers,
                                   timeout=timeout)
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(1.5)
    raise last_error  # type: ignore[misc]


def _ist_day(value: object) -> str | None:
    """Return the IST calendar date (YYYY-MM-DD) for a timeline string."""
    utc = to_utc_iso(value)
    if not utc:
        return None
    try:
        return (datetime.fromisoformat(utc) + timedelta(hours=5, minutes=30)).date().isoformat()
    except ValueError:
        return None


def _dedupe_same_day_duplicates(db: sqlite3.Connection) -> None:
    """Remove rows that repeat the same URL, IST day and title.

    Keeps the row with the exact time, and copies content when the kept row
    has none. Same URL on the same day with a different title stays separate.
    """
    groups = db.execute(
        "SELECT url, date(published_at_utc, '+330 minutes') AS day, title "
        "FROM trendlyne_news WHERE url IS NOT NULL AND url <> '' "
        "GROUP BY url, day, title HAVING COUNT(*) > 1"
    ).fetchall()
    for url, day, title in groups:
        rows = db.execute(
            "SELECT post_id, content, summary, symbols FROM trendlyne_news "
            "WHERE url=? AND date(published_at_utc, '+330 minutes')=? "
            "AND title IS ? ORDER BY (published_at LIKE '%:%') DESC, rowid ASC",
            (url, day, title),
        ).fetchall()
        if len(rows) < 2:
            continue
        keep = rows[0]
        content, summary, symbols = keep[1], keep[2], keep[3]
        for dup in rows[1:]:
            if not content and dup[1]:
                content = dup[1]
            if not summary and dup[2]:
                summary = dup[2]
            if not symbols and dup[3]:
                symbols = dup[3]
            db.execute("DELETE FROM trendlyne_news WHERE post_id=?", (dup[0],))
        db.execute(
            "UPDATE trendlyne_news SET content=?, summary=?, symbols=? "
            "WHERE post_id=?",
            (content, summary, symbols, keep[0]),
        )


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS trendlyne_news (
            post_id TEXT PRIMARY KEY,
            title TEXT,
            url TEXT,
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
    ensure_news_columns(db, "trendlyne_news")
    _dedupe_same_day_duplicates(db)
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_trendlyne_news_url_day_title "
        "ON trendlyne_news(url, date(published_at_utc, '+330 minutes'), title) "
        "WHERE url IS NOT NULL AND url <> ''"
    )
    db.commit()


def _parse_insights(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    # Find the "What's Happening" section container.
    container = None
    for el in soup.find_all(string=lambda s: s and "What's Happening" in s):
        container = el.find_parent("div", class_="stock-insights-container")
        if container:
            break
    if container is None:
        return []
    boxes = container.select(".insight-box")
    rows: list[dict[str, Any]] = []
    current_date: str | None = None
    for box in boxes:
        ts = box.select_one(".insight-timestamp")
        if ts:
            current_date = ts.get_text(strip=True) or current_date
        stock_link = box.select_one(".stock-name a")
        stock = stock_link.get_text(strip=True) if stock_link else None
        label_el = box.select_one(".stock-insight-label")
        category = label_el.get_text(strip=True) if label_el else None
        notif_el = box.select_one(".insight-notification")
        title = notif_el.get_text(strip=True) if notif_el else None
        if not title:
            continue
        # The main link wraps the notification box.
        link = None
        for a in box.find_all("a"):
            if a.select_one(".insight-notification-box") or a.select_one(".insight-notification"):
                link = a.get("href", "").strip()
                break
        if not link:
            # fallback: label link
            label_link = label_el.find_parent("a") if label_el else None
            link = (label_link.get("href", "").strip() if label_link else "")
        rows.append({
            "post_id": f"{link}|{current_date}" if link else title,
            "title": title,
            "url": link,
            "image_url": None,
            "author": stock,
            "published_at": current_date,
            "category": category,
        })
    return rows


def _parse_api_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for it in items or []:
        title = (it.get("notification") or "").strip()
        if not title:
            continue
        url = (it.get("screenRedirectUrl") or it.get("completeUrl")
               or it.get("url") or "").strip()
        stock = (it.get("stockName") or it.get("stockCode") or "").strip()
        category = (it.get("label") or "").strip() or None
        published_at = (it.get("timeStamp") or "").strip() or None
        rows.append({
            "post_id": f"{url}|{published_at}" if url else title,
            "title": title,
            "url": url or None,
            "image_url": None,
            "author": stock or None,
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


def fetch_editorial(session: requests.Session | None = None,
                    max_pages: int = 2) -> list[dict[str, Any]]:
    """Fetch the "News By Trendlyne" editorial feed (20 items per page)."""
    session = session or _session()
    rows: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        response = _get_with_retry(
            session, NEWS_BY_TRENDLYNE_URL,
            params={"pageNumber": page},
            headers={
                "X-Requested-With": "XMLHttpRequest",
                "Referer": "https://trendlyne.com/news-by-trendlyne/",
            },
        )
        data = response.json()
        body = data.get("body", {}) if isinstance(data, dict) else {}
        items = body.get("newsList") or []
        if not items:
            break
        for item in items:
            title = (item.get("title") or "").strip()
            if not title:
                continue
            url = (item.get("url") or "").strip()
            published = (item.get("pubDate") or "").strip()
            rows.append({
                "post_id": f"{url}|{published}" if url else title,
                "title": title,
                "url": url or None,
                "image_url": item.get("imageUrl") or None,
                "author": (item.get("stockName") or "").strip() or None,
                "published_at": published or None,
                "category": "Editorial",
                "content": (item.get("description") or "").strip() or None,
            })
        head = data.get("head", {}) if isinstance(data, dict) else {}
        if not head.get("isNextPage"):
            break
        time.sleep(0.3)
    return rows


def scrape(limit: int | None = None, fetch_content: bool = False,
           delay: float = 0.5) -> list[dict[str, Any]]:
    session = _session()
    response = _get_with_retry(session, MARKETS_TODAY_URL, timeout=60)
    rows = _parse_insights(response.text)
    if limit is not None:
        rows = rows[:max(0, limit)]
    for row in rows:
        row["content"] = None
    return rows


def _fetch_api_range(session: requests.Session, start: datetime,
                     end: datetime) -> tuple[list[dict[str, Any]], bool]:
    """Fetch one date range from the market-insight API.

    Returns (rows, curtailed)."""
    params = {
        "startDate": start.strftime("%d-%m-%Y"),
        "endDate": end.strftime("%d-%m-%Y"),
    }
    url = "https://trendlyne.com/equity/api/market-insight/"
    response = _get_with_retry(session, url, params=params,
                               headers={"X-Requested-With": "XMLHttpRequest"})
    data = response.json()
    body = data.get("body", {}) if isinstance(data, dict) else {}
    items = body.get("marketInsights", []) or []
    curtailed = bool(body.get("curtailMessage"))
    rows = _parse_api_items(items)
    for row in rows:
        row["content"] = None
    return rows, curtailed


def scrape_range(start: datetime | None = None, end: datetime | None = None,
                months: int = 6, chunk_days: int = 4,
                delay: float = 0.5) -> list[dict[str, Any]]:
    """Fetch market insights for a date range, chunked to avoid the 200 cap."""
    session = _session()
    if end is None:
        end = datetime.now()
    if start is None:
        start = end - timedelta(days=months * 30)
    # Normalise to dates (drop time).
    start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    end = end.replace(hour=0, minute=0, second=0, microsecond=0)

    collected: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_rows(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            key = row.get("post_id") or row.get("title")
            if key in seen:
                continue
            seen.add(key)
            collected.append(row)

    def fetch_span(s: datetime, e: datetime) -> None:
        # Recursively split if curtailed.
        rows, curtailed = _fetch_api_range(session, s, e)
        if curtailed and (e - s).days >= 1:
            mid = s + (e - s) / 2
            mid = mid.replace(hour=0, minute=0, second=0, microsecond=0)
            if mid < s:
                mid = s
            if mid >= e:
                mid = s
            fetch_span(s, mid)
            fetch_span(mid + timedelta(days=1), e)
            return
        add_rows(rows)
        if delay:
            time.sleep(delay)

    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=chunk_days), end)
        fetch_span(cursor, chunk_end)
        cursor = chunk_end + timedelta(days=1)

    return collected


def save(db: sqlite3.Connection, rows: list[dict[str, Any]]) -> int:
    _ensure_schema(db)
    tagger = SymbolTagger(db)
    scraped_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = 0
    for row in rows:
        title = row.get("title")
        content = row.get("content")
        published_at = row.get("published_at")
        precise = bool(published_at and ":" in str(published_at))
        # Update already-stored items so scrape time and content stay current.
        existing = db.execute(
            "SELECT post_id, published_at, symbols FROM trendlyne_news "
            "WHERE post_id=?",
            (row["post_id"],),
        ).fetchone()
        # Match by URL, same IST day and same title, so API rows and carousel
        # rows never duplicate, and recurring URL pages stay separate.
        if existing is None and row.get("url"):
            candidates = db.execute(
                "SELECT post_id, published_at, title, symbols FROM "
                "trendlyne_news WHERE url=?",
                (row["url"],),
            ).fetchall()
            day = _ist_day(published_at)
            title_key = (title or "").strip().lower()
            for candidate in candidates:
                if (day and _ist_day(candidate[1]) == day
                        and (candidate[2] or "").strip().lower() == title_key):
                    existing = candidate[:3]
                    break
        if existing:
            existing_id = existing[0]
            old_published = str(existing[1] or "")
            old_symbols = str(existing[2] or "").strip()
            new_symbols = (
                (
                        tagger.tag(title or "", row.get("author"))
                        if _is_market_wrap(title)
                        else tagger.tag(f"{title or ''} {content or ''}", row.get("author"))
                    )
                or None
            )
            fill_time = precise and ":" not in old_published
            # Keep the row current on every run. Fill content only when we
            # fetched it; otherwise leave the stored value in place.
            if content and fill_time:
                db.execute(
                    """UPDATE trendlyne_news
                       SET scraped_at=?, content=?, summary=?, symbols=?,
                           published_at=?, published_at_utc=?,
                           fetch_status='ok', fetch_error=NULL
                     WHERE post_id=?""",
                    (scraped_at, content, make_summary(content, title),
                     new_symbols, published_at, to_utc_iso(published_at),
                     existing_id),
                )
            elif content:
                db.execute(
                    """UPDATE trendlyne_news
                       SET scraped_at=?, content=?, summary=?, symbols=?,
                           fetch_status='ok', fetch_error=NULL
                     WHERE post_id=?""",
                    (scraped_at, content, make_summary(content, title),
                     new_symbols, existing_id),
                )
            elif fill_time:
                if old_symbols:
                    db.execute(
                        """UPDATE trendlyne_news
                           SET scraped_at=?, published_at=?, published_at_utc=?
                         WHERE post_id=?""",
                        (scraped_at, published_at, to_utc_iso(published_at),
                         existing_id),
                    )
                else:
                    db.execute(
                        """UPDATE trendlyne_news
                           SET scraped_at=?, published_at=?, published_at_utc=?,
                               symbols=?
                         WHERE post_id=?""",
                        (scraped_at, published_at, to_utc_iso(published_at),
                         new_symbols, existing_id),
                    )
            elif old_symbols:
                db.execute(
                    "UPDATE trendlyne_news SET scraped_at=? WHERE post_id=?",
                    (scraped_at, existing_id),
                )
            else:
                db.execute(
                    """UPDATE trendlyne_news
                       SET scraped_at=?, symbols=COALESCE(?, symbols)
                     WHERE post_id=?""",
                    (scraped_at, new_symbols, existing_id),
                )
            continue
        cursor = db.execute(
            """INSERT OR IGNORE INTO trendlyne_news(
                post_id, title, url, image_url, author, published_at,
                category, content, scraped_at, published_at_utc, symbols,
                summary, source, fetch_status, fetch_error
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row["post_id"], title, row.get("url"),
                row.get("image_url"), row.get("author"), row.get("published_at"),
                row.get("category"), content, scraped_at,
                to_utc_iso(row.get("published_at")),
                (
                        tagger.tag(title or "", row.get("author"))
                        if _is_market_wrap(title)
                        else tagger.tag(f"{title or ''} {content or ''}", row.get("author"))
                    ) or None,
                make_summary(content, title), "trendlyne",
                "ok" if content else "partial", None,
            ),
        )
        if cursor.rowcount > 0:
            count += 1
    db.commit()
    return count


def run(database: Path = DEFAULT_DATABASE, *, limit: int | None = None,
        fetch_content: bool = True, delay: float = 0.5,
        months: int | None = None, chunk_days: int = 4,
        start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    if months is not None or start_date or end_date:
        start = None
        end = None
        if start_date:
            start = datetime.strptime(start_date, "%Y-%m-%d")
        if end_date:
            end = datetime.strptime(end_date, "%Y-%m-%d")
        rows = scrape_range(start=start, end=end, months=months or 6,
                            chunk_days=chunk_days, delay=delay)
    else:
        # The hourly run uses the market-insight API for the last 3 days so
        # each item gets its exact publish time. Fall back to the carousel.
        rows = []
        try:
            end = datetime.now()
            start = end - timedelta(days=2)
            rows = scrape_range(start=start, end=end, chunk_days=chunk_days,
                                delay=delay)
        except Exception:  # noqa: BLE001 - fallback keeps the job alive
            rows = []
        if not rows:
            rows = scrape(limit=limit, fetch_content=fetch_content, delay=delay)
        try:
            rows = rows + fetch_editorial(_session(), max_pages=2)
        except Exception:  # noqa: BLE001 - editorial feed is best effort
            pass
    if limit is not None:
        rows = rows[:max(0, limit)]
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
    parser.add_argument("--months", type=int,
                        help="Fetch last N months of market insights via API")
    parser.add_argument("--chunk-days", type=int, default=4,
                        help="Days per API chunk when fetching history")
    parser.add_argument("--start-date", help="Start date YYYY-MM-DD (with --end-date)")
    parser.add_argument("--end-date", help="End date YYYY-MM-DD (with --start-date)")
    args = parser.parse_args()
    result = run(args.database, limit=args.limit,
                 fetch_content=not args.no_content, delay=args.delay,
                 months=args.months, chunk_days=args.chunk_days,
                 start_date=args.start_date, end_date=args.end_date)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
