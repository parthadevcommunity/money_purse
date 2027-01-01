"""Fetch corporate announcements from NSE and BSE and store them as news.

These exchange filings are the earliest public source for company news. They
arrive before aggregators such as Trendlyne. Each row keeps the filing
subject, summary, symbol, company, URL, and publish time, so the existing
news alert pipeline can score and deliver them.

Tables
------
``exchange_announcements``
    One row per filing from NSE or BSE.

Run:

    python3 -m market_analytics.tools.exchange_announcements
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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
IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc

NSE_BASE = "https://www.nseindia.com"
NSE_API = NSE_BASE + "/api/corporate-announcements"
BSE_XML = "https://bseindia.com/data/xml/announcements.xml"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_BASE + "/companies-listing/corporate-filings-announcements",
}


def _nse_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    try:
        session.get(NSE_BASE, timeout=20)
    except requests.RequestException:
        pass
    return session


def _parse_ist(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=IST).astimezone(UTC).isoformat(timespec="seconds")
        except ValueError:
            continue
    return to_utc_iso(text)


def fetch_nse_range(start: datetime, end: datetime,
                    delay: float = 0.2) -> list[dict[str, Any]]:
    """Fetch NSE corporate announcements for a date range (day by day)."""
    session = _nse_session()
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = start.date() if isinstance(start, datetime) else start
    last = end.date() if isinstance(end, datetime) else end
    while cursor <= last:
        stamp = cursor.strftime("%d-%m-%Y")
        try:
            response = session.get(
                NSE_API,
                params={"index": "equities", "from_date": stamp, "to_date": stamp},
                timeout=40,
            )
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as error:
            print(f"[nse] fetch failed for {stamp}: {error}", flush=True)
            cursor += timedelta(days=1)
            continue
        if isinstance(data, list):
            for item in data:
                seq = item.get("seq_id") or item.get("dt")
                symbol = (item.get("symbol") or "").strip().upper()
                company = (item.get("sm_name") or "").strip()
                subject = (item.get("desc") or "").strip()
                detail = (item.get("attchmntText") or "").strip()
                url = (item.get("attchmntFile") or "").strip() or None
                published = item.get("an_dt") or item.get("exchdisstime")
                post_id = f"nse:{seq}" if seq else f"nse:{symbol}:{published}"
                if post_id in seen:
                    continue
                seen.add(post_id)
                rows.append(
                    {
                        "post_id": post_id,
                        "exchange": "NSE",
                        "symbol": symbol or None,
                        "company": company or None,
                        "title": subject or detail or company,
                        "text": " ".join(part for part in (subject, detail) if part),
                        "url": url,
                        "category": (item.get("smIndustry") or "").strip() or None,
                        "published_at": published,
                        "published_at_utc": _parse_ist(published),
                    }
                )
        cursor += timedelta(days=1)
        if delay:
            import time as _t
            _t.sleep(delay)
    return rows


def fetch_nse(days: int = 2) -> list[dict[str, Any]]:
    """Fetch NSE corporate announcements for the last ``days`` days."""
    end = datetime.now(IST)
    start = end - timedelta(days=days - 1)
    return fetch_nse_range(start, end, delay=0.0)


def fetch_bse() -> list[dict[str, Any]]:
    """Fetch today's BSE corporate announcements from the public RSS feed."""
    try:
        response = requests.get(BSE_XML, timeout=40, headers={"User-Agent": HEADERS["User-Agent"]})
        response.raise_for_status()
    except requests.RequestException as error:
        print(f"[bse] fetch failed: {error}", flush=True)
        return []
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as error:
        print(f"[bse] parse failed: {error}", flush=True)
        return []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip() or None
        desc = (item.findtext("description") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        scrip = (item.findtext("scripcode") or "").strip()
        # title like "Icodex Ltd (544483)"
        company = title
        if "(" in title:
            company = title.split("(")[0].strip()
        # Dedup key ignores scrip code: the same announcement can arrive
        # once per scrip code (e.g. mutual fund schemes), so scrip code
        # must not be part of the identity.
        dedup_key = (company.strip().lower(), (desc or title).strip().lower(), pub.strip())
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        post_id = f"bse:{scrip}:{pub}" if scrip and pub else (link or title)
        rows.append(
            {
                "post_id": post_id,
                "exchange": "BSE",
                "symbol": None,
                "company": company or None,
                "scripcode": scrip or None,
                "title": desc or title,
                "text": desc or title,
                "url": link,
                "category": None,
                "published_at": pub,
                "published_at_utc": _parse_ist(pub),
            }
        )
    return rows


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS exchange_announcements (
            post_id TEXT PRIMARY KEY,
            exchange TEXT,
            symbol TEXT,
            company TEXT,
            scripcode TEXT,
            title TEXT,
            text TEXT,
            url TEXT,
            category TEXT,
            published_at TEXT,
            published_at_utc TEXT,
            scraped_at TEXT NOT NULL,
            symbols TEXT,
            summary TEXT,
            source TEXT,
            fetch_status TEXT,
            fetch_error TEXT
        )"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_exch_pub ON exchange_announcements(published_at_utc)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_exch_symbols ON exchange_announcements(symbols)"
    )
    # Prevent future BSE duplicates that share company, title and publish time
    # but arrive under different scrip codes.
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_exch_bse_dedup "
        "ON exchange_announcements(COALESCE(company, ''), title, COALESCE(published_at_utc, '')) "
        "WHERE exchange = 'BSE'"
    )
    cols = {r[1] for r in db.execute("PRAGMA table_info(exchange_announcements)")}
    if "scripcode" not in cols:
        db.execute("ALTER TABLE exchange_announcements ADD COLUMN scripcode TEXT")
    ensure_news_columns(db, "exchange_announcements")
    db.commit()


def save(db: sqlite3.Connection, rows: list[dict[str, Any]]) -> int:
    _ensure_schema(db)
    tagger = SymbolTagger(db)
    scraped_at = datetime.now(UTC).isoformat(timespec="seconds")
    count = 0
    for row in rows:
        text = row.get("text") or ""
        title = row.get("title") or ""
        company = row.get("company")
        # Tag from company name + text. For NSE the symbol is already known;
        # still run tagger so the symbols column stays consistent.
        hint = company or row.get("symbol")
        tagged = tagger.tag(f"{title} {text}", hint) or None
        # Fall back to the NSE symbol if tagger did not match it.
        if not tagged and row.get("symbol"):
            tagged = row["symbol"]
        # BSE: skip if a row with the same company, title and publish time
        # already exists (different scrip codes are not separate stories).
        if (row.get("exchange") or "").upper() == "BSE":
            dup = db.execute(
                """SELECT post_id FROM exchange_announcements
                   WHERE exchange='BSE'
                     AND COALESCE(company, '') = COALESCE(?, '')
                     AND title = ?
                     AND COALESCE(published_at_utc, '') = COALESCE(?, '')""",
                (company, title, row.get("published_at_utc")),
            ).fetchone()
            if dup and dup["post_id"] != row["post_id"]:
                db.execute(
                    "UPDATE exchange_announcements SET scraped_at=? WHERE post_id=?",
                    (scraped_at, dup["post_id"]),
                )
                continue
        existing = db.execute(
            "SELECT post_id, symbols FROM exchange_announcements WHERE post_id=?",
            (row["post_id"],),
        ).fetchone()
        if existing:
            if not str(existing[1] or "").strip() and tagged:
                db.execute(
                    "UPDATE exchange_announcements SET symbols=?, scraped_at=? WHERE post_id=?",
                    (tagged, scraped_at, row["post_id"]),
                )
            else:
                db.execute(
                    "UPDATE exchange_announcements SET scraped_at=? WHERE post_id=?",
                    (scraped_at, row["post_id"]),
                )
            continue
        db.execute(
            """INSERT OR IGNORE INTO exchange_announcements(
                post_id, exchange, symbol, company, scripcode, title, text, url, category,
                published_at, published_at_utc, scraped_at, symbols, summary,
                source, fetch_status, fetch_error
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row["post_id"],
                row.get("exchange"),
                row.get("symbol"),
                row.get("company"),
                row.get("scripcode"),
                title,
                text,
                row.get("url"),
                row.get("category"),
                row.get("published_at"),
                row.get("published_at_utc"),
                scraped_at,
                tagged,
                make_summary(text, title),
                (row.get("exchange") or "").lower() or "exchange",
                "ok" if text.strip() else "partial",
                None,
            ),
        )
        if db.total_changes:
            count += 1
    db.commit()
    return count


def run(database: Path = DEFAULT_DATABASE, days: int = 2,
        months: int | None = None,
        start_date: str | None = None,
        end_date: str | None = None) -> dict[str, Any]:
    if start_date or end_date or months:
        end = datetime.now(IST)
        if end_date:
            end = datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=IST)
        if months:
            start = end - timedelta(days=months * 30)
        else:
            start = end - timedelta(days=days - 1)
        if start_date:
            start = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=IST)
        nse_rows = fetch_nse_range(start, end, delay=0.2)
    else:
        nse_rows = fetch_nse(days=days)
    # BSE free feed only returns today's filings.
    bse_rows = fetch_bse()
    all_rows = nse_rows + bse_rows
    db = sqlite3.connect(database, timeout=60)
    try:
        db.row_factory = sqlite3.Row
        saved = save(db, all_rows)
    finally:
        db.close()
    return {
        "fetched": len(all_rows),
        "nse": len(nse_rows),
        "bse": len(bse_rows),
        "saved": saved,
        "database": str(database),
        "note": "BSE free feed returns only today's filings; "
                "NSE covers the requested range.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--days", type=int, default=2, help="NSE days to fetch")
    parser.add_argument("--months", type=int, help="Fetch last N months of NSE filings")
    parser.add_argument("--start-date", help="Start date YYYY-MM-DD")
    parser.add_argument("--end-date", help="End date YYYY-MM-DD")
    args = parser.parse_args()
    print(json.dumps(run(args.database, days=args.days, months=args.months,
                         start_date=args.start_date, end_date=args.end_date),
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()