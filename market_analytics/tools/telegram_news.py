"""Capture public posts from Telegram channels using their public preview pages.

Telegram exposes a server-rendered preview at https://t.me/s/<channel>. This
module parses those pages, stores the posts in the ``telegram_news`` table of
the local SQLite database, and keeps the newest posts per channel.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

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


def _months_delta(months: float):
    from datetime import timedelta

    return timedelta(days=months * 30.44)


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


OCR_THREADS = max(1, int(os.environ.get("TELEGRAM_OCR_THREADS", "4")))
_OCR_LANG_CACHE: str | None = None


def _ocr_langs() -> str:
    """Pick the OCR language set. Use English plus Telugu when installed.

    Override with TELEGRAM_OCR_LANGS, e.g. "eng" or "eng+tel".
    """
    global _OCR_LANG_CACHE
    if _OCR_LANG_CACHE is not None:
        return _OCR_LANG_CACHE
    override = os.environ.get("TELEGRAM_OCR_LANGS", "").strip()
    if override:
        _OCR_LANG_CACHE = override
        return _OCR_LANG_CACHE
    langs = "eng"
    if OCR_AVAILABLE:
        try:
            available = set(pytesseract.get_languages(config=""))
            if "tel" in available:
                langs = "eng+tel"
        except Exception:  # noqa: BLE001 - keep English fallback
            pass
    _OCR_LANG_CACHE = langs
    return _OCR_LANG_CACHE


def _ocr_image_url(url: str | None) -> str | None:
    if not url or not OCR_AVAILABLE:
        return None
    try:
        response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
        if not response.ok:
            return None
        image = Image.open(io.BytesIO(response.content))
        lang = _ocr_langs()
        text = pytesseract.image_to_string(image, lang=lang)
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

    # Some posts are image-only. Read their text with OCR in parallel.
    pending = [
        row for row in rows if not row.get("text") and row.get("image_url")
    ]
    if pending and OCR_AVAILABLE and OCR_THREADS > 1:
        with ThreadPoolExecutor(max_workers=OCR_THREADS) as pool:
            texts = list(pool.map(_ocr_image_url, [r["image_url"] for r in pending]))
        for row, text in zip(pending, texts):
            if text:
                row["text"] = text
    elif pending:
        for row in pending:
            text = _ocr_image_url(row["image_url"])
            if text:
                row["text"] = text
    return rows


def _fetch_channel(
    session: requests.Session, channel: str, pages: int = 1
) -> list[dict[str, Any]]:
    """Fetch the newest posts of a channel.

    The first page is the newest screen. Following pages use Telegram's
    ``before`` parameter to ask for posts older than the last message id.
    """
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    before: str | None = None
    pages = max(1, pages)
    while before is None and pages > 0:
        pages -= 1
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


def _fetch_channel_pages(
    session: requests.Session,
    channel: str,
    pages: int,
    cutoff: datetime | None = None,
    on_page: Any = None,
) -> list[dict[str, Any]]:
    """Fetch up to ``pages`` older screens of a channel.

    Telegram's preview shows the newest screen. The ``before`` query asks
    for posts older than a message id, so the walk goes back in time. When
    ``on_page`` is given, each screen is passed to it at once; this keeps
    saved data when a long backfill stops early.
    """
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    before: str | None = None
    remaining = max(1, pages)
    reached_cutoff = False
    while remaining > 0:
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
        ids = []
        for row in page_rows:
            try:
                ids.append(int(row["post_id"].split("/")[-1]))
            except ValueError:
                pass
        if not ids:
            break
        new_rows = []
        for row in page_rows:
            if row["post_id"] in seen_ids:
                continue
            seen_ids.add(row["post_id"])
            new_rows.append(row)
            if cutoff is not None:
                stamp = _row_time(row)
                if stamp is None or stamp < cutoff:
                    reached_cutoff = True
        if not new_rows:
            break
        batch = []
        for row in new_rows:
            if cutoff is not None:
                stamp = _row_time(row)
                if stamp is None or stamp < cutoff:
                    continue
            batch.append(row)
        rows.extend(batch)
        if on_page is not None and batch:
            on_page(batch)
        remaining -= 1
        before = str(min(ids))
        if reached_cutoff:
            break
    return rows


def _row_time(row: dict[str, Any]) -> datetime | None:
    published = row.get("published_at")
    if not published:
        return None
    try:
        stamp = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def _crawl_channel(
    raw_channel: str,
    pages: int,
    months: float | None,
    on_page: Any = None,
) -> list[dict[str, Any]]:
    channel = _clean_channel(raw_channel)
    if not channel:
        return []
    cutoff = None
    if months is not None and months > 0:
        cutoff = datetime.now(timezone.utc) - _months_delta(months)
    session = _session()
    return _fetch_channel_pages(
        session, channel, pages, cutoff=cutoff, on_page=on_page
    )


def scrape(
    channels: list[str],
    delay: float = 1.0,
    pages: int = 1,
    months: float | None = None,
    workers: int = 1,
    on_rows: Any = None,
) -> list[dict[str, Any]]:
    """Crawl channels, in parallel when workers > 1.

    When ``on_rows`` is given, new rows are passed to it page by page on a
    single channel, and per channel when channels run in parallel.
    """
    channels = [c for c in channels if _clean_channel(c)]
    if not channels:
        return []
    results: list[list[dict[str, Any]]] = []
    if workers and workers > 1 and len(channels) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_crawl_channel, raw, pages, months, None)
                for raw in channels
            ]
            for future in futures:
                rows = future.result()
                results.append(rows)
                if on_rows is not None and rows:
                    on_rows(rows)
    else:
        for raw in channels:
            rows = _crawl_channel(raw, pages, months, on_rows)
            results.append(rows)
            if delay:
                time.sleep(delay)
    collected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rows in results:
        for row in rows:
            post_id = row.get("post_id")
            if not post_id or post_id in seen:
                continue
            seen.add(post_id)
            collected.append(row)
    return collected


def save(db: sqlite3.Connection, rows: list[dict[str, Any]]) -> int:
    _ensure_schema(db)
    tagger = SymbolTagger(db)
    scraped_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = 0
    skipped_duplicates = 0
    for row in rows:
        existing = db.execute(
            "SELECT symbols FROM telegram_news WHERE post_id=?", (row["post_id"],)
        ).fetchone()
        if existing:
            if not str(existing[0] or "").strip():
                tagged = (
                    tagger.tag(row.get("text"),
                               row.get("author") or row.get("channel"))
                    or None
                )
                if tagged:
                    db.execute(
                        "UPDATE telegram_news SET symbols=? WHERE post_id=?",
                        (tagged, row["post_id"]),
                    )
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
    months: float | None = None,
    workers: int = 1,
) -> dict[str, Any]:
    collected_channels: list[str] = []
    if channels:
        collected_channels.extend(channels)
    if channels_file and channels_file.exists():
        for line in channels_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                collected_channels.append(line)
    db = sqlite3.connect(database, timeout=60)
    saved_total = 0
    try:
        db.row_factory = sqlite3.Row
        _ensure_schema(db)

        def _save_batch(batch: list[dict[str, Any]]) -> None:
            nonlocal saved_total
            count = save(db, batch)
            saved_total += count
            newest = max(
                (r.get("published_at") or "" for r in batch), default=""
            )
            oldest = min(
                (r.get("published_at") or "" for r in batch), default=""
            )
            print(
                f"[telegram] page rows={len(batch)} saved={count} "
                f"total_saved={saved_total} range={oldest}..{newest}",
                flush=True,
            )

        rows = scrape(
            collected_channels,
            delay=delay,
            pages=pages,
            months=months,
            workers=workers,
            on_rows=_save_batch,
        )
        saved = saved_total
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
    parser.add_argument(
        "--months",
        type=float,
        default=None,
        help="Stop when posts are older than this many months",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Channels to crawl in parallel (1 = one by one)",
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
        months=args.months,
        workers=args.workers,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
