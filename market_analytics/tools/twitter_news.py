"""Capture public posts from a list of X/Twitter channels using free methods.

This module tries X's undocumented syndication timeline endpoint first. That
endpoint is not guaranteed to return posts (it is client-rendered as of late
2026), so the module also keeps a fallback HTML parser and records how many
posts were captured. Results are stored in the ``twitter_news`` table of the
local SQLite database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

from market_analytics import PROJECT_ROOT
from market_analytics.tools.news_schema import (
    SymbolTagger,
    ensure_news_columns,
    make_summary,
    to_utc_iso,
)

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
SYNDICATION_URL = "https://syndication.twitter.com/srv/timeline-profile/screen-name/{handle}"
NITTER_INSTANCES = [
    "xcopy.uk",
    "xitter.cf",
    "nitter.cf",
    "teapawt.org",
    "nitter.netbub.com",
]
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Indian Standard Time (UTC+05:30), used for display instead of UTC.
IST = timezone(timedelta(hours=5, minutes=30))


def _parse_published_dt(value: str):
    """Parse a published_at string into an aware UTC datetime, or None."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if s.upper().endswith("IST"):
        return None
    # Nitter title format: "Dec 24, 2026 · 3:15 AM UTC"
    m = re.match(
        r"(\w{3})\s+(\d{1,2}),?\s+(\d{4})\s*·\s*"
        r"(\d{1,2}):(\d{2})\s*(AM|PM)\s*UTC\s*$",
        s,
        re.I,
    )
    if m:
        mon, day, year, hh, mm, ap = m.groups()
        try:
            dt = datetime.strptime(
                f"{day} {mon} {year} {hh}:{mm} {ap}", "%d %b %Y %I:%M %p"
            )
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    # Twitter created_at format: "Wed Oct 10 20:19:21 +0000 2018"
    for fmt in ("%a %b %d %H:%M:%S %z %Y",):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    # ISO 8601
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        pass
    return None


def _to_ist(published_at: Any) -> Any:
    """Convert a published_at value from UTC to IST for display."""
    if not isinstance(published_at, str):
        return published_at
    s = published_at.strip()
    if not s or s.upper().endswith("IST"):
        return published_at
    dt = _parse_published_dt(s)
    if dt is None:
        return published_at
    local = dt.astimezone(IST)
    # Format without leading zeros on day/hour, matching Nitter style.
    return (
        f"{local.strftime('%b')} {local.day}, {local.year} · "
        f"{local.strftime('%-I:%M %p')} IST"
    )


def to_ist(published_at: Any) -> Any:
    """Public alias for _to_ist."""
    return _to_ist(published_at)


def _session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "text/html"})
    return session


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS twitter_news (
            post_id TEXT PRIMARY KEY,
            handle TEXT,
            author TEXT,
            text TEXT,
            url TEXT,
            published_at TEXT,
            scraped_at TEXT NOT NULL
        )"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_twitter_news_handle ON twitter_news(handle)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_twitter_news_published_at "
        "ON twitter_news(published_at)"
    )
    ensure_news_columns(db, "twitter_news")
    db.commit()


def _clean_handle(handle: str) -> str:
    handle = handle.strip()
    if handle.startswith("@"):
        handle = handle[1:]
    # Drop URL prefixes if a full profile URL was passed.
    handle = handle.rstrip("/")
    if "/" in handle:
        handle = handle.split("/")[-1]
    return handle


def _extract_next_data(html: str) -> dict[str, Any] | None:
    match = re.search(
        r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S
    )
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def _tweets_from_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in entries or []:
        content = entry.get("content") or {}
        tweet = content.get("tweet")
        if not isinstance(tweet, dict):
            continue
        tweet_id = str(tweet.get("id_str") or tweet.get("id") or "").strip()
        if not tweet_id:
            continue
        user = tweet.get("user") or {}
        screen_name = (
            user.get("screen_name") or user.get("screenName") or ""
        ).strip()
        author = (user.get("name") or screen_name or "").strip() or None
        text = tweet.get("full_text") or tweet.get("text") or ""
        text = text.strip() if isinstance(text, str) else ""
        created_at = tweet.get("created_at") or tweet.get("createdAt")
        created_at = _to_ist(created_at)
        url = None
        if screen_name and tweet_id:
            url = f"https://x.com/{screen_name}/status/{tweet_id}"
        rows.append(
            {
                "post_id": tweet_id,
                "handle": screen_name or None,
                "author": author,
                "text": text or None,
                "url": url,
                "published_at": created_at,
            }
        )
    return rows


def _fetch_syndication(
    session: requests.Session, handle: str, delay: float
) -> list[dict[str, Any]]:
    url = SYNDICATION_URL.format(handle=handle)
    params = {
        "lang": "en",
        "showReplies": "true",
        "showHeader": "false",
        "transparent": "false",
    }
    for attempt in range(2):
        try:
            response = session.get(url, params=params, timeout=30)
        except requests.RequestException:
            return []
        if response.status_code == 429:
            # Avoid long blocking runs; caller can retry later.
            return []
        if not response.ok:
            return []
        data = _extract_next_data(response.text)
        if not data:
            return []
        page_props = (data.get("props") or {}).get("pageProps") or {}
        timeline = page_props.get("timeline") or {}
        entries = timeline.get("entries") if isinstance(timeline, dict) else None
        rows = _tweets_from_entries(entries or [])
        if rows:
            return rows
        # Client-rendered page: fall through to HTML fallback below.
        break
    return []


def _fetch_profile_html(
    session: requests.Session, handle: str
) -> list[dict[str, Any]]:
    """Best-effort fallback that parses any server-rendered tweet text."""
    url = f"https://x.com/{handle}"
    try:
        response = session.get(url, timeout=30)
    except requests.RequestException:
        return []
    if not response.ok:
        return []
    rows: list[dict[str, Any]] = []
    # Look for article blocks containing tweet text.
    for match in re.finditer(
        r"<article[^>]*>(.*?)</article>", response.text, re.S | re.I
    ):
        block = match.group(1)
        text_match = re.search(
            r'data-testid="tweetText"[^>]*>(.*?)</div>', block, re.S | re.I
        )
        if not text_match:
            continue
        text = re.sub(r"<[^>]+>", " ", text_match.group(1))
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        rows.append(
            {
                "post_id": hashlib.sha256(text.encode()).hexdigest()[:16],
                "handle": handle,
                "author": handle,
                "text": text,
                "url": url,
                "published_at": None,
            }
        )
    return rows


def _fetch_nitter(
    session: requests.Session, handle: str
) -> list[dict[str, Any]]:
    """Fetch a profile via all working Nitter mirrors and merge unique posts.

    Different mirrors keep different subsets of a profile, so results from
    every mirror are merged by post id instead of stopping at the first one.
    """
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for host in NITTER_INSTANCES:
        url = f"https://{host}/{handle}"
        try:
            response = session.get(url, timeout=30)
        except requests.RequestException:
            continue
        if not response.ok:
            continue
        soup = BeautifulSoup(response.text, "html.parser")
        items = soup.select(".timeline-item")
        if not items:
            continue
        for item in items:
            link = item.select_one("a.tweet-link") or item.select_one(
                ".tweet-date a"
            )
            href = link.get("href", "") if link else ""
            match = re.search(r"/status/(\d+)", href)
            tweet_id = match.group(1) if match else None
            if not tweet_id or tweet_id in seen_ids:
                continue
            seen_ids.add(tweet_id)
            username_el = item.select_one(".username")
            row_handle = handle
            if username_el:
                row_handle = username_el.get_text(strip=True).lstrip("@").strip() or handle
            fullname_el = item.select_one(".fullname")
            author = (
                fullname_el.get_text(strip=True) if fullname_el else row_handle
            ) or row_handle
            content_el = item.select_one(".tweet-content")
            text = (
                content_el.get_text(" ", strip=True) if content_el else ""
            )
            date_el = item.select_one(".tweet-date a")
            published_at = date_el.get("title") if date_el else None
            rows.append(
                {
                    "post_id": tweet_id,
                    "handle": row_handle,
                    "author": author,
                    "text": text or None,
                    "url": f"https://x.com/{row_handle}/status/{tweet_id}",
                    "published_at": _to_ist(published_at),
                }
            )
    return rows


def scrape(handles: list[str], delay: float = 1.0) -> list[dict[str, Any]]:
    session = _session()
    collected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_handle in handles:
        handle = _clean_handle(raw_handle)
        if not handle:
            continue
        rows = _fetch_nitter(session, handle)
        if not rows:
            rows = _fetch_syndication(session, handle, delay)
        if not rows:
            rows = _fetch_profile_html(session, handle)
        for row in rows:
            if not row.get("post_id") or row["post_id"] in seen:
                continue
            row["published_at"] = _to_ist(row.get("published_at"))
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
    for row in rows:
        existing = db.execute(
            "SELECT symbols FROM twitter_news WHERE post_id=?", (row["post_id"],)
        ).fetchone()
        if existing:
            if not str(existing[0] or "").strip():
                tagged = (
                    tagger.tag(row.get("text"),
                               row.get("author") or row.get("handle"))
                    or None
                )
                if tagged:
                    db.execute(
                        "UPDATE twitter_news SET symbols=? WHERE post_id=?",
                        (tagged, row["post_id"]),
                    )
            continue
        text = row.get("text")
        db.execute(
            """INSERT INTO twitter_news(
                post_id, handle, author, text, url, published_at, scraped_at,
                published_at_utc, symbols, summary, source, fetch_status,
                fetch_error
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row["post_id"],
                row.get("handle"),
                row.get("author"),
                text,
                row.get("url"),
                row.get("published_at"),
                scraped_at,
                to_utc_iso(row.get("published_at")),
                tagger.tag(text, row.get("author") or row.get("handle")) or None,
                make_summary(text), "twitter",
                "ok" if text else "partial", None,
            ),
        )
        count += 1
    db.commit()
    return count


def run(
    database: Path = DEFAULT_DATABASE,
    handles: list[str] | None = None,
    handles_file: Path | None = None,
    delay: float = 1.0,
) -> dict[str, Any]:
    collected_handles: list[str] = []
    if handles:
        collected_handles.extend(handles)
    if handles_file and handles_file.exists():
        for line in handles_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                collected_handles.append(line)
    if not collected_handles:
        collected_handles = ["REDBOXINDIA"]
    rows = scrape(collected_handles, delay=delay)
    db = sqlite3.connect(database, timeout=60)
    try:
        db.row_factory = sqlite3.Row
        saved = save(db, rows)
    finally:
        db.close()
    return {
        "handles": collected_handles,
        "fetched": len(rows),
        "saved": saved,
        "database": str(database),
        "note": (
            "Posts are fetched through public Nitter mirrors; 0 results can "
            "happen if every mirror is blocked or the handle has no posts."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument(
        "--handles",
        help="Comma-separated X handles (with or without @)",
    )
    parser.add_argument(
        "--handles-file",
        type=Path,
        help="File with one handle per line",
    )
    parser.add_argument(
        "--delay", type=float, default=1.0, help="Delay between handles (seconds)"
    )
    args = parser.parse_args()
    handles = None
    if args.handles:
        handles = [h.strip() for h in args.handles.split(",") if h.strip()]
    result = run(
        args.database,
        handles=handles,
        handles_file=args.handles_file,
        delay=args.delay,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
