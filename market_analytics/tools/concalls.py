"""Find, fetch, and store company concall (earnings call) transcripts.

Sources:
1. NSE corporate announcements (public API). Transcripts are filed as PDFs.
   The PDF text is saved to ``data/raw/concalls/<SYMBOL>/`` and the text is
   loaded into ``concall_transcripts``.
2. YouTube fallback. If NSE has no earnings call for a quarter in the last
   N quarters, the tool searches YouTube and tries to save the video's
   English transcript.

Dry run is the default. Add ``--apply`` to download and write rows.

    python3 -m market_analytics.tools.concalls run --symbols TCS RELIANCE INFY --quarters 8
    python3 -m market_analytics.tools.concalls run --symbols TCS --quarters 8 --apply
    python3 -m market_analytics.tools.concalls show --symbol TCS
    python3 -m market_analytics.tools.concalls search "capex" --symbol TCS
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
RAW_DIR = ROOT / "data" / "raw" / "concalls"
IST = ZoneInfo("Asia/Kolkata")

NSE_BASE = "https://www.nseindia.com"
NSE_ANNOUNCEMENTS = NSE_BASE + "/api/corporate-announcements"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_BASE + "/companies-listing/corporate-filings-announcements",
}

MONTH_NUM = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

SKIP_TITLE = re.compile(
    r"\b(analyst day|investor day|ai day|annual general meeting|agm|"
    r"investor call|postal ballot|esop|credit rating)\b",
    re.I,
)
EARNINGS_SIGNAL = re.compile(
    r"(earnings call|earnings conference call|"
    r"transcript of the (?:discussion|presentation).{0,120}financial results|"
    r"discussion on the (?:unaudited|audited|consolidated).{0,80}financial results|"
    r"conference call.{0,80}financial results|financial results.{0,80}conference call)",
    re.I,
)
QUARTER_PATTERNS = (
    re.compile(
        r"(?:quarter|period)[^.]{0,60}?ended\s+([A-Za-z]+)\s+(\d{1,2})"
        r"(?:st|nd|rd|th)?,?\s+(\d{4})",
        re.I,
    ),
    re.compile(
        r"ended\s+([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I
    ),
    re.compile(
        r"(?:quarter|period)[^.]{0,60}?ended\s+(\d{1,2})(?:st|nd|rd|th)?\s+"
        r"([A-Za-z]+),?\s+(\d{4})",
        re.I,
    ),
)


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS concall_transcripts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            quarter_end TEXT NOT NULL,
            fy TEXT,
            quarter TEXT,
            filed_date TEXT,
            title TEXT,
            source TEXT NOT NULL,
            source_url TEXT,
            local_path TEXT,
            video_id TEXT,
            transcript_text TEXT,
            transcript_chars INTEGER,
            fetched_at TEXT NOT NULL,
            fetch_status TEXT NOT NULL,
            fetch_error TEXT,
            UNIQUE(symbol, quarter_end, source)
        )"""
    )
    try:
        db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS concall_search "
            "USING fts5(symbol, quarter_end, transcript_text)"
        )
    except sqlite3.OperationalError:
        pass
    db.commit()


def last_quarter_ends(count: int, today: date | None = None) -> list[date]:
    today = today or datetime.now(IST).date()
    ends: list[date] = []
    for year in range(today.year - 6, today.year + 1):
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            value = date(year, month, day)
            if value <= today:
                ends.append(value)
    return ends[-count:]


def quarter_label(quarter_end: date) -> tuple[str, str]:
    """Return (quarter, fy) in Indian financial year terms."""
    month = quarter_end.month
    if month == 3:
        return "Q4", f"FY{quarter_end.year % 100:02d}"
    if month == 6:
        return "Q1", f"FY{(quarter_end.year + 1) % 100:02d}"
    if month == 9:
        return "Q2", f"FY{(quarter_end.year + 1) % 100:02d}"
    return "Q3", f"FY{(quarter_end.year + 1) % 100:02d}"


def _latest_quarter_before(day: date) -> date:
    for value in reversed(last_quarter_ends(24, today=day - timedelta(days=1))):
        return value
    raise ValueError("no quarter end before date")


def detect_quarter_end(text_head: str, filed: date) -> date | None:
    """Read the quarter end from the text, else infer from the filing date."""
    for pattern in QUARTER_PATTERNS:
        match = pattern.search(text_head)
        if not match:
            continue
        groups = match.groups()
        if groups[0].isdigit():
            day, month_name, year = groups
        else:
            month_name, day, year = groups
        month = MONTH_NUM.get(month_name.lower())
        if not month:
            continue
        try:
            value = date(int(year), month, int(day))
        except ValueError:
            continue
        if value.month in (3, 6, 9, 12):
            last_day = (date(value.year + value.month // 12, value.month % 12 + 1, 1)
                        - timedelta(days=1)).day
            if value.day >= last_day - 1:
                return value
    # Earnings calls happen shortly after a quarter closes.
    inferred = _latest_quarter_before(filed)
    if 0 <= (filed - inferred).days <= 110:
        return inferred
    return None


def _nse_announcements(symbol: str, session: requests.Session | None = None,
                       timeout: float = 40) -> list[dict[str, Any]]:
    client = session or requests.Session()
    response = client.get(
        NSE_ANNOUNCEMENTS,
        params={"index": "equities", "symbol": symbol.upper()},
        headers=HEADERS,
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    return data if isinstance(data, list) else []


def _parse_announcement_date(value: str | None) -> date | None:
    if not value:
        return None
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _nse_candidates(symbol: str, targets: list[date],
                    session: requests.Session | None = None) -> list[dict[str, Any]]:
    cutoff = targets[0] - timedelta(days=60)
    rows = _nse_announcements(symbol, session=session)
    found: list[dict[str, Any]] = []
    for item in rows:
        filed = _parse_announcement_date(item.get("an_dt"))
        if not filed or filed < cutoff:
            continue
        url = (item.get("attchmntFile") or "").strip()
        desc = (item.get("desc") or "").strip()
        text = (item.get("attchmntText") or "").strip()
        blob = f"{desc} {text} {url}".lower()
        if "transcript" not in blob or not url:
            continue
        if SKIP_TITLE.search(desc) or SKIP_TITLE.search(url.replace("_", " ")):
            continue
        found.append(
            {
                "symbol": symbol.upper(),
                "filed_date": filed,
                "desc": desc,
                "note": text,
                "url": url,
                "filename": url.split("/")[-1].split("?")[0],
            }
        )
    found.sort(key=lambda r: r["filed_date"], reverse=True)
    return found


def _pdf_text(path: Path) -> tuple[str, int]:
    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:  # older PyMuPDF
        import fitz  # type: ignore
    doc = fitz.open(path)
    try:
        pages = [" ".join(page.get_text().split()) for page in doc]
        return " ".join(p for p in pages if p), doc.page_count
    finally:
        doc.close()


def _extract_subject(text: str, fallback: str) -> str:
    match = re.search(r"Sub(?:ject)?\s*:\s*(.{10,220}?)(?:\s*(?:Pursuant|Dear Sir|Dear Madam|Yours|This is|Kindly|We wish)\b|$)",
                      text[:4000], re.I | re.S)
    if match:
        title = " ".join(match.group(1).split())
        if len(title) >= 10:
            return title[:220]
    fallback_match = re.search(
        r"((?:Audio\s*/\s*video recording and )?[Tt]ranscript of[^.]{10,200})",
        text[:4000],
    )
    if fallback_match:
        return " ".join(fallback_match.group(1).split())[:220]
    return fallback[:220]


def _download_pdf(url: str, target: Path, timeout: float = 90) -> None:
    response = requests.get(
        url,
        headers={"User-Agent": HEADERS["User-Agent"], "Referer": NSE_BASE + "/"},
        timeout=timeout,
    )
    response.raise_for_status()
    if response.content[:4] != b"%PDF":
        raise ValueError("response is not a PDF")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(response.content)


def _save_row(db: sqlite3.Connection, row: dict[str, Any]) -> int:
    from datetime import timezone
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO concall_transcripts(
            symbol, quarter_end, fy, quarter, filed_date, title, source,
            source_url, local_path, video_id, transcript_text,
            transcript_chars, fetched_at, fetch_status, fetch_error
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(symbol, quarter_end, source) DO UPDATE SET
            fy=excluded.fy, quarter=excluded.quarter,
            filed_date=excluded.filed_date, title=excluded.title,
            source_url=excluded.source_url, local_path=excluded.local_path,
            video_id=excluded.video_id,
            transcript_text=excluded.transcript_text,
            transcript_chars=excluded.transcript_chars,
            fetched_at=excluded.fetched_at,
            fetch_status=excluded.fetch_status,
            fetch_error=excluded.fetch_error""",
        (
            row["symbol"], row["quarter_end"], row.get("fy"), row.get("quarter"),
            row.get("filed_date"), row.get("title"), row["source"],
            row.get("source_url"), row.get("local_path"), row.get("video_id"),
            row.get("transcript_text"), row.get("transcript_chars"), now,
            row.get("fetch_status") or "ok", row.get("fetch_error"),
        ),
    )
    db.commit()
    row_id = db.execute(
        "SELECT id FROM concall_transcripts WHERE symbol=? AND quarter_end=? AND source=?",
        (row["symbol"], row["quarter_end"], row["source"]),
    ).fetchone()[0]
    try:
        db.execute("DELETE FROM concall_search WHERE rowid=?", (row_id,))
        if row.get("transcript_text"):
            db.execute(
                "INSERT INTO concall_search(rowid, symbol, quarter_end, transcript_text) "
                "VALUES(?,?,?,?)",
                (row_id, row["symbol"], row["quarter_end"], row["transcript_text"]),
            )
        db.commit()
    except sqlite3.OperationalError:
        pass
    return row_id


def _youtube_proxy() -> str | None:
    """Return a proxy URL for YouTube calls, if one is configured.

    Set YOUTUBE_PROXY (or HTTPS_PROXY/HTTP_PROXY) in the environment.
    """
    for name in ("YOUTUBE_PROXY", "HTTPS_PROXY", "https_proxy",
                 "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name)
        if value:
            return value.strip()
    return None


def _youtube_search(symbol: str, quarter: str, fy: str, limit: int = 5) -> list[dict[str, Any]]:
    try:
        import yt_dlp
    except ImportError:
        return []
    query = f"ytsearch{limit}:{symbol} {quarter} {fy} earnings call concall"
    options = {"quiet": True, "skip_download": True, "extract_flat": True,
               "noplaylist": True}
    proxy = _youtube_proxy()
    if proxy:
        options["proxy"] = proxy
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(query, download=False)
    except Exception:
        return []
    results = []
    for entry in info.get("entries") or []:
        title = entry.get("title") or ""
        duration = entry.get("duration") or 0
        if duration and duration < 240:
            continue
        if not re.search(r"earnings|concall|conference call|result", title, re.I):
            continue
        results.append(
            {
                "video_id": entry.get("id"),
                "title": title,
                "url": "https://www.youtube.com/watch?v=" + str(entry.get("id")),
                "duration": duration,
            }
        )
    return results[:1]


def _youtube_transcript(video_id: str) -> tuple[str | None, str | None]:
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return None, "youtube_transcript_api is not installed"
    try:
        proxy = _youtube_proxy()
        if proxy:
            from youtube_transcript_api.proxies import GenericProxyConfig
            api = YouTubeTranscriptApi(
                proxy_config=GenericProxyConfig(http_url=proxy, https_url=proxy)
            )
        else:
            api = YouTubeTranscriptApi()
        listing = api.list(video_id)
        listing = list(listing)
        chosen = next(
            (item for item in listing if item.language_code in ("en", "en-IN")),
            None,
        )
        if chosen is None:
            return None, "no English transcript listed"
        lines = [" ".join(item.get("text", "").split()) for item in chosen.fetch().to_raw_data()]
        text = " ".join(line for line in lines if line)
        return text, None
    except Exception as error:  # noqa: BLE001 - keep the error as data
        return None, f"{type(error).__name__}: {error}"


def run_symbol(db: sqlite3.Connection, symbol: str, targets: list[date],
               apply: bool, youtube_fallback: bool) -> dict[str, Any]:
    _ensure_schema(db)
    target_keys = {value.isoformat() for value in targets}
    candidates = _nse_candidates(symbol, targets)
    print(f"{symbol}: {len(candidates)} transcript candidates on NSE since "
          f"{targets[0].isoformat()}", flush=True)
    saved = 0
    covered: set[str] = set()
    if not apply:
        for item in candidates:
            print(f"  {item['filed_date']}  {item['filename']}")
        return {"symbol": symbol, "candidates": len(candidates), "saved": 0}

    best: dict[str, dict[str, Any]] = {}
    for item in candidates:
        filed: date = item["filed_date"]
        safe_name = f"{filed.isoformat()}_{item['filename']}"
        target = RAW_DIR / symbol.upper() / safe_name
        try:
            if not target.exists():
                _download_pdf(item["url"], target)
                time.sleep(0.3)
            text, pages = _pdf_text(target)
        except Exception as error:  # noqa: BLE001
            print(f"  FAIL {filed} {item['filename']}: {type(error).__name__}: {error}")
            continue
        head = text[:5000]
        if len(text) < 500:
            print(f"  SKIP {filed} {item['filename']}: no text ({len(text)} chars)")
            continue
        if SKIP_TITLE.search(item["desc"]) or SKIP_TITLE.search(head[:600]):
            print(f"  SKIP {filed} {item['filename']}: not an earnings call")
            continue
        if not EARNINGS_SIGNAL.search(head) and not re.search(
            r"earnings|conference call|financial results", item["desc"], re.I
        ):
            print(f"  SKIP {filed} {item['filename']}: no earnings-call wording")
            continue
        quarter_end = detect_quarter_end(head, filed)
        if quarter_end is None:
            print(f"  SKIP {filed} {item['filename']}: quarter not found")
            continue
        if quarter_end.isoformat() not in target_keys:
            continue
        title = _extract_subject(text, item["note"] or item["desc"])
        row = {
            "symbol": symbol.upper(),
            "quarter_end": quarter_end.isoformat(),
            "fy": quarter_label(quarter_end)[1],
            "quarter": quarter_label(quarter_end)[0],
            "filed_date": filed.isoformat(),
            "title": title,
            "source": "nse",
            "source_url": item["url"],
            "local_path": str(target.relative_to(ROOT)),
            "transcript_text": text,
            "transcript_chars": len(text),
            "fetch_status": "ok",
            "pages": pages,
        }
        current = best.get(row["quarter_end"])
        score = (1 if re.search(r"earnings call", head, re.I) else 0, len(text))
        if current is None or score > current["_score"]:
            row["_score"] = score
            best[row["quarter_end"]] = row

    for quarter_end, row in sorted(best.items()):
        row.pop("_score", None)
        _save_row(db, row)
        covered.add(quarter_end)
        saved += 1
        print(f"  SAVED {symbol} {row['quarter']} {row['fy']} ({quarter_end}) "
              f"{row['transcript_chars']} chars [{row['title'][:70]}]", flush=True)

    if youtube_fallback:
        for value in targets:
            key = value.isoformat()
            if key in covered:
                continue
            quarter, fy = quarter_label(value)
            print(f"  YouTube fallback for {symbol} {quarter} {fy} ...", flush=True)
            choices = _youtube_search(symbol, quarter, fy)
            if not choices:
                print("    no YouTube candidate")
                continue
            choice = choices[0]
            text, error = _youtube_transcript(choice["video_id"])
            row = {
                "symbol": symbol.upper(),
                "quarter_end": key,
                "fy": fy,
                "quarter": quarter,
                "filed_date": None,
                "title": choice["title"],
                "source": "youtube",
                "source_url": choice["url"],
                "video_id": choice["video_id"],
                "transcript_text": text,
                "transcript_chars": len(text) if text else 0,
                "fetch_status": "ok" if text else "error",
                "fetch_error": error,
            }
            _save_row(db, row)
            if text:
                saved += 1
                print(f"    SAVED YouTube {choice['video_id']} {len(text)} chars")
            else:
                print(f"    FAILED YouTube {choice['video_id']}: {error}")
    return {"symbol": symbol, "candidates": len(candidates), "saved": saved}


def show(db: sqlite3.Connection, symbol: str | None, limit: int) -> None:
    where = "WHERE symbol=?" if symbol else ""
    params: list[Any] = [symbol.upper()] if symbol else []
    rows = db.execute(
        f"SELECT symbol, quarter, fy, quarter_end, filed_date, source, "
        f"transcript_chars, fetch_status, fetch_error, title "
        f"FROM concall_transcripts {where} "
        f"ORDER BY symbol, quarter_end DESC, source LIMIT ?",
        params + [limit],
    ).fetchall()
    if not rows:
        print("No concall transcripts saved.")
        return
    for r in rows:
        print(f"{r[0]} {r[1]} {r[2]} ({r[3]}) filed {r[4] or '-'} "
              f"[{r[5]} {r[7]}] {r[6] or 0} chars | {(r[9] or '')[:90]}")
        if r[8]:
            print(f"    error: {r[8]}")


def search(db: sqlite3.Connection, query: str, symbol: str | None, limit: int) -> None:
    params: list[Any] = []
    where = ""
    if symbol:
        where = "AND symbol=?"
        params.append(symbol.upper())
    try:
        rows = db.execute(
            f"SELECT c.symbol, c.quarter, c.fy, c.quarter_end, c.source, "
            f"c.transcript_text FROM concall_search s "
            f"JOIN concall_transcripts c ON c.id=s.rowid "
            f"WHERE concall_search MATCH ? {where.replace('symbol', 'c.symbol')} "
            f"LIMIT ?",
            [query] + params + [limit],
        ).fetchall()
    except sqlite3.OperationalError:
        rows = db.execute(
            f"SELECT symbol, quarter, fy, quarter_end, source, transcript_text "
            f"FROM concall_transcripts WHERE transcript_text LIKE ? "
            f"{where.replace('symbol', 'symbol')} LIMIT ?",
            [f"%{query}%"] + params + [limit],
        ).fetchall()
    if not rows:
        print("No matches.")
        return
    for symbol_name, quarter, fy, quarter_end, source, text in rows:
        match = re.search(re.escape(query), text or "", re.I)
        start = max(0, (match.start() if match else 0) - 120)
        snippet = " ".join((text or "")[start:start + 300].split())
        print(f"{symbol_name} {quarter} {fy} ({quarter_end}) [{source}]: ...{snippet}...")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="Discover, fetch, and store transcripts")
    run.add_argument("--symbols", nargs="+", default=["TCS", "RELIANCE", "INFY"])
    run.add_argument("--quarters", type=int, default=8)
    run.add_argument("--apply", action="store_true")
    run.add_argument("--no-youtube", action="store_true")
    show_p = sub.add_parser("show", help="List saved transcripts")
    show_p.add_argument("--symbol")
    show_p.add_argument("--limit", type=int, default=20)
    search_p = sub.add_parser("search", help="Search transcript text")
    search_p.add_argument("query")
    search_p.add_argument("--symbol")
    search_p.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    db = sqlite3.connect(args.database, timeout=60)
    try:
        if args.command == "run":
            _ensure_schema(db)
            targets = last_quarter_ends(args.quarters)
            print("Quarters:", ", ".join(f"{q.isoformat()}" for q in targets))
            for symbol in args.symbols:
                run_symbol(db, symbol.upper(), targets, args.apply,
                           not args.no_youtube)
        elif args.command == "show":
            show(db, args.symbol, args.limit)
        elif args.command == "search":
            search(db, args.query, args.symbol, args.limit)
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
