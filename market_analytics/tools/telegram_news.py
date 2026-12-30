"""Capture public posts from Telegram channels using their public preview pages.

Telegram exposes a server-rendered preview at https://t.me/s/<channel>. This
module parses those pages, stores the posts in the ``telegram_news`` table of
the local SQLite database, and keeps the newest posts per channel.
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
from urllib.parse import urljoin

import io
import re

import requests
from bs4 import BeautifulSoup

try:
    from PIL import Image
    import pytesseract

    OCR_AVAILABLE = True
except Exception:  # noqa: BLE001 - OCR is optional
    Image = None  # type: ignore[assignment]
    pytesseract = None  # type: ignore[assignment]
    OCR_AVAILABLE = False

from market_analytics import PROJECT_ROOT
from market_analytics.tools.news_schema import (
    SymbolTagger,
    ensure_news_columns,
    make_summary,
    to_utc_iso,
)

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
PREVIEW_URL = "https://t.me/s/{channel}"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "text/html"})
    return session


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS telegram_news (
            post_id TEXT PRIMARY KEY,
            channel TEXT,
            author TEXT,
            text TEXT,
            url TEXT,
            published_at TEXT,
            scraped_at TEXT NOT NULL
        )"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_telegram_news_channel ON telegram_news(channel)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_telegram_news_published_at "
        "ON telegram_news(published_at)"
    )
    ensure_news_columns(db, "telegram_news")
    db.commit()


def _clean_channel(channel: str) -> str:
    channel = channel.strip()
    if channel.startswith("@"):
        channel = channel[1:]
    channel = channel.rstrip("/")
    if "/" in channel:
        channel = channel.split("/")[-1]
    # Accept t.me/<channel> style input.
    if channel.startswith("t.me"):
        channel = channel.split("/")[-1]
    return channel


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())


def _is_redbox_post(text: str | None) -> bool:
    low = (text or "").lower()
    return "redbox" in low


def _twitter_duplicate(db: sqlite3.Connection, text: str | None) -> bool:
    """Return True when a Telegram post also exists in twitter_news."""
    if not _is_redbox_post(text):
        return False
    needle = _normalize_text(text)
    if len(needle) < 30:
        return False
    try:
        rows = db.execute("SELECT text FROM twitter_news").fetchall()
    except sqlite3.Error:
        return False
    for (twitter_text,) in rows:
        hay = _normalize_text(twitter_text)
        if len(hay) < 30:
            continue
        if hay in needle or needle in hay:
            return True
        # OCR can change digits or spacing. Match a stable leading phrase.
        phrase = hay[:50]
        if len(phrase) >= 30 and phrase in needle:
            return True
    return False


def cleanup_duplicates(db: sqlite3.Connection) -> int:
    """Remove Telegram rows that duplicate a Twitter post."""
    deleted = 0
    try:
        rows = db.execute(
            "SELECT post_id, text FROM telegram_news"
        ).fetchall()
    except sqlite3.Error:
        return 0
    for post_id, text in rows:
        if not _is_redbox_post(text):
            continue
        if _twitter_duplicate(db, text):
            db.execute("DELETE FROM telegram_news WHERE post_id=?", (post_id,))
            deleted += 1
    if deleted:
        db.commit()
    return deleted


def _photo_url(wrap: Any) -> str | None:
    photo = wrap.select_one(".tgme_widget_message_photo_wrap")
    if not photo:
        return None
    style = photo.get("style") or ""
    match = re.search(r"background-image:\s*url\(['\"]?([^'\")]+)['\"]?\)", style)
    if not match:
        return None
    return match.group(1).strip()


def _ocr_image_url(url: str | None) -> str | None:
    if not url or not OCR_AVAILABLE:
        return None
    try:
        response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
        if not response.ok:
            return None
        image = Image.open(io.BytesIO(response.content))
        text = pytesseract.image_to_string(image, lang="eng")
        text = " ".join(text.split())
        return text or None
    except Exception:  # noqa: BLE001 - OCR failure is not fatal
        return None


def _parse_page(soup: BeautifulSoup, channel: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for wrap in soup.select(".tgme_widget_message_wrap"):
        msg = wrap.select_one(".tgme_widget_message")
        if not msg:
            continue
        data_post = (msg.get("data-post") or "").strip()
        if not data_post or "/" not in data_post:
            continue
        post_channel, message_id = data_post.split("/", 1)
        post_channel = post_channel or channel
        post_id = f"{post_channel}/{message_id}".strip("/")
        if not message_id or post_id in seen:
            continue
        seen.add(post_id)

        owner_el = wrap.select_one(".tgme_widget_message_owner_name")
        author = owner_el.get_text(" ", strip=True) if owner_el else post_channel
        if not author:
            author = post_channel

        content_el = wrap.select_one(".tgme_widget_message_text")
        text = content_el.get_text(" ", strip=True) if content_el else ""

        image_url = _photo_url(wrap)
        # Some posts are image-only. Try to read their text with OCR.
        if not text and image_url:
            text = _ocr_image_url(image_url) or ""

        date_link = wrap.select_one(".tgme_widget_message_date")
        href = date_link.get("href", "") if date_link else ""
        url = urljoin("https://t.me/", href) if href else f"https://t.me/{post_channel}/{message_id}"

        time_el = wrap.select_one(".tgme_widget_message_date time.time")
        published_at = time_el.get("datetime") if time_el else None
        if not published_at:
            # Fall back to any time element with a datetime attribute.
            for candidate in wrap.select("time"):
                value = candidate.get("datetime")
                if value:
                    published_at = value
                    break

        # Skip service-only messages with no useful content.
        if not text and not url:
            continue

        rows.append(
            {
                "post_id": post_id,
                "channel": post_channel,
                "author": author,
                "text": text or None,
                "url": url,
                "published_at": published_at,
                "image_url": image_url,
            }
        )
    return rows


def _fetch_channel(
    session: requests.Session, channel: str, pages: int
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    before: str | None = None
    for _ in range(max(1, pages)):
        url = PREVIEW_URL.format(channel=channel)
        if before:
            url = f"{url}?before={before}"
        try:
            response = session.get(url, timeout=30)
        except requests.RequestException:
            break
        if not response.ok:
            break
        soup = BeautifulSoup(response.text, "html.parser")
        page_rows = _parse_page(soup, channel)
        new_rows = [row for row in page_rows if row["post_id"] not in seen_ids]
        if not new_rows:
            break
        for row in new_rows:
            seen_ids.add(row["post_id"])
            rows.append(row)
        # Prepare next page using the smallest message id on this page.
        ids = []
        for row in page_rows:
            try:
                ids.append(int(row["post_id"].split("/")[-1]))
            except ValueError:
                pass
        if not ids:
            break
        before = str(min(ids))
    return rows


def scrape(channels: list[str], delay: float = 1.0, pages: int = 1) -> list[dict[str, Any]]:
    session = _session()
    collected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_channel in channels:
        channel = _clean_channel(raw_channel)
        if not channel:
            continue
        rows = _fetch_channel(session, channel, pages)
        for row in rows:
            if not row.get("post_id") or row["post_id"] in seen:
                continue
            seen.add(row["post_id"])
            collected.append(row)
        if delay:
            time.sleep(delay)
    return collected


def save(db: sqlite3.Connection, rows: list[dict[str, Any]]) -> int:
    _ensure_schema(db)
    tagger = SymbolTagger(db)
    scraped_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = 0
    skipped_duplicates = 0
    for row in rows:
        existing = db.execute(
            "SELECT 1 FROM telegram_news WHERE post_id=?", (row["post_id"],)
        ).fetchone()
        if existing:
            continue
        text = row.get("text")
        if _twitter_duplicate(db, text):
            skipped_duplicates += 1
            continue
        db.execute(
            """INSERT INTO telegram_news(
                post_id, channel, author, text, url, published_at, scraped_at,
                published_at_utc, symbols, summary, source, fetch_status,
                fetch_error
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row["post_id"],
                row.get("channel"),
                row.get("author"),
                text,
                row.get("url"),
                row.get("published_at"),
                scraped_at,
                to_utc_iso(row.get("published_at")),
                tagger.tag(text, row.get("author") or row.get("channel")) or None,
                make_summary(text), "telegram",
                "ok" if text else "partial", None,
            ),
        )
        count += 1
    db.commit()
    return count


def run(
    database: Path = DEFAULT_DATABASE,
    channels: list[str] | None = None,
    channels_file: Path | None = None,
    delay: float = 1.0,
    pages: int = 1,
) -> dict[str, Any]:
    collected_channels: list[str] = []
    if channels:
        collected_channels.extend(channels)
    if channels_file and channels_file.exists():
        for line in channels_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                collected_channels.append(line)
    rows = scrape(collected_channels, delay=delay, pages=pages)
    db = sqlite3.connect(database, timeout=60)
    try:
        db.row_factory = sqlite3.Row
        saved = save(db, rows)
        removed = cleanup_duplicates(db)
    finally:
        db.close()
    return {
        "channels": collected_channels,
        "fetched": len(rows),
        "saved": saved,
        "duplicates_removed": removed,
        "database": str(database),
        "note": (
            "Posts are fetched from public t.me/s preview pages; 0 results can "
            "happen if a channel is private or has no posts. Redbox posts that "
            "duplicate a Twitter post are skipped or removed."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument(
        "--channels",
        help="Comma-separated Telegram channels (with or without @)",
    )
    parser.add_argument(
        "--channels-file",
        type=Path,
        help="File with one channel per line",
    )
    parser.add_argument(
        "--delay", type=float, default=1.0, help="Delay between channels (seconds)"
    )
    parser.add_argument(
        "--pages", type=int, default=1, help="Preview pages to fetch per channel"
    )
    args = parser.parse_args()
    channels = None
    if args.channels:
        channels = [c.strip() for c in args.channels.split(",") if c.strip()]
    result = run(
        args.database,
        channels=channels,
        channels_file=args.channels_file,
        delay=args.delay,
        pages=args.pages,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
