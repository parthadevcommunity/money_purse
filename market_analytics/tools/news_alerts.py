"""Score news items and build simple great/worst alerts.

The score is a keyword rule, not a trained model. It is a first filter
that an analyst can review. Every alert keeps its source text so the
reason is visible.

Tables
------
``news_alerts``
    One row per post that crosses the alert threshold.
``news_signals``
    One row per symbol per day with positive/negative counts and a net
    score.

Run a dry run:

    python3 -m market_analytics.tools.news_alerts --dry-run

Write the rows:

    python3 -m market_analytics.tools.news_alerts --write
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from market_analytics import PROJECT_ROOT
from market_analytics.tools.news_schema import _is_market_wrap

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
DEFAULT_ALERT_LOG = ROOT / "logs" / "alerts.log"
IST = ZoneInfo("Asia/Kolkata")

POSITIVE = (
    "order win", "wins order", "bags order", "new order", "contract",
    "approval", "approved", "partnership", "agreement", "joint venture",
    "acquisition", "acquires", "stake buy", "buyback", "bonus", "dividend",
    "upgrade", "target raised", "record profit", "profit rises",
    "revenue rises", "expansion", "launch", "fund raise", "fundraising",
    "beats", "surge", "soars", "jumps", "secures", "bagged",
    "profit growth", "revenue growth", "order inflow", "margin expansion",
    "all-time high", "record high",
)
NEGATIVE = (
    "downgrade", "fraud", "default", "resignation", "resigns", "probe",
    "penalty", "fine", "loss", "profit falls", "revenue falls", "decline",
    "drop", "falls", "cut", "layoff", "strike", "recall", "insolvency",
    "bankruptcy", "pledge", "sell stake", "stake sale", "warning",
    "misses", "weak", "slowdown", "pressure", "slump", "plunge", "crash",
    "disappoints", "shortfall", "slips",
)
HIGH_IMPACT = (
    "earnings", "results", "order", "contract", "merger", "acquisition",
    "downgrade", "upgrade", "fraud", "default", "resignation", "approval",
    "partnership", "joint venture", "fund raise", "buyback", "dividend",
    "bonus", "split", "penalty", "probe", "insolvency",
)


def _ensure_schema(db: sqlite3.Connection) -> None:
    # Rebuild the first version, which allowed only one symbol per post.
    existing = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='news_alerts'"
    ).fetchone()
    if existing and "post_id TEXT UNIQUE" in (existing[0] or ""):
        db.execute("DROP TABLE news_alerts")
        db.commit()
    db.execute(
        """CREATE TABLE IF NOT EXISTS news_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            post_id TEXT,
            source TEXT,
            symbol TEXT,
            severity TEXT,
            score REAL,
            impact REAL,
            title TEXT,
            summary TEXT,
            url TEXT,
            published_at_utc TEXT,
            sent INTEGER NOT NULL DEFAULT 0,
            sent_log INTEGER NOT NULL DEFAULT 0,
            sent_telegram INTEGER NOT NULL DEFAULT 0,
            sent_ntfy INTEGER NOT NULL DEFAULT 0,
            UNIQUE(post_id, symbol)
        )"""
    )
    # Backfill new per-channel flags for older rows.
    for col in ("sent_log", "sent_telegram", "sent_ntfy"):
        try:
            db.execute(f"ALTER TABLE news_alerts ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass
    db.execute(
        """CREATE TABLE IF NOT EXISTS news_signals (
            signal_date TEXT NOT NULL,
            symbol TEXT NOT NULL,
            positive_count INTEGER NOT NULL DEFAULT 0,
            negative_count INTEGER NOT NULL DEFAULT 0,
            net_score REAL NOT NULL DEFAULT 0,
            top_title TEXT,
            top_url TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (signal_date, symbol)
        )"""
    )
    db.commit()


def _hits(text: str, words: tuple[str, ...]) -> int:
    # Word boundaries stop "strike" matching "airstrikes".
    return sum(
        1 for word in words if re.search(r"\b" + re.escape(word) + r"\b", text)
    )


def score_text(text: str) -> tuple[float, float]:
    """Return (score, impact). Score is positive for good news."""
    low = text.lower()
    pos = _hits(low, POSITIVE)
    neg = _hits(low, NEGATIVE)
    impact = min(_hits(low, HIGH_IMPACT), 3) / 3.0
    score = float(pos) - 1.2 * float(neg)
    # A high-impact item moves the score a little toward its sign.
    if impact and score:
        score += 0.5 * impact * (1 if score > 0 else -1)
    return round(score, 3), round(impact, 3)


def _table_for_source(source: str) -> str:
    mapping = {
        "trendlyne": "trendlyne_news",
        "twitter": "twitter_news",
        "telegram": "telegram_news",
        "exchange": "exchange_announcements",
        "nse": "exchange_announcements",
        "bse": "exchange_announcements",
    }
    return mapping.get(source, "trendlyne_news")


def _severity(score: float, impact: float) -> str | None:
    # Alert only on very important messages: need 3 or more matching
    # keywords (score magnitude of at least 3). Routine filings are skipped.
    if score >= 3:
        return "great"
    if score <= -3:
        return "worst"
    return None


def _news_rows(db: sqlite3.Connection,
               recent_days: int | None = None) -> list[dict[str, Any]]:
    from datetime import datetime, timedelta, timezone
    cutoff = None
    if recent_days is not None and recent_days > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=recent_days)).isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []
    for table, source, title_col, text_col in (
        ("trendlyne_news", "trendlyne", "title", "COALESCE(content, '')"),
        ("twitter_news", "twitter", "''", "COALESCE(text, '')"),
        ("telegram_news", "telegram", "''", "COALESCE(text, '')"),
        ("exchange_announcements", "exchange", "title", "COALESCE(text, '')"),
    ):
        try:
            # Prefer the per-row source column when the table has one.
            cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
            has_source = "source" in cols
            select = (
                f"SELECT post_id, symbols, summary, {title_col}, url, "
                f"published_at_utc, {text_col}"
                + (", source" if has_source else "")
                + f" FROM {table}"
            )
            data = db.execute(select).fetchall()
        except sqlite3.Error:
            continue
        for record in data:
            post_id, symbols, summary, title, url, published_utc, text = record[:7]
            row_source = record[7] if len(record) > 7 and record[7] else source
            # Recent filter: skip old news unless no date is known.
            if cutoff:
                stamp = published_utc
                if stamp is None:
                    # Fall back to scraped_at if present in the row.
                    pass
                if stamp and stamp < cutoff:
                    continue
            body = " ".join(
                part for part in (title, summary, text) if part
            )
            rows.append(
                {
                    "post_id": post_id,
                    "source": row_source,
                    "symbols": symbols,
                    "title": title or summary,
                    "summary": summary,
                    "url": url,
                    "published_at_utc": published_utc,
                    "text": body,
                }
            )
    return rows


def build(db: sqlite3.Connection, write: bool = False,
          recent_days: int | None = None,
          high_impact_only: bool = False) -> dict[str, Any]:
    _ensure_schema(db)
    now = datetime.now(IST).isoformat(timespec="seconds")
    alerts: list[dict[str, Any]] = []
    signals: dict[tuple[str, str], dict[str, Any]] = {}
    news_rows = _news_rows(db, recent_days=recent_days)
    seen_keys: set[tuple[str, str, str]] = set()

    for row in news_rows:
        score, impact = score_text(row["text"])
        # A post that lists several stocks (digest, market wrap) gets one
        # score for the whole text. Divide by the symbol count so each stock
        # is scored on its own share, not the whole post.
        symbol_count = max(1, len([s for s in (row["symbols"] or "").split(",") if s.strip()]))
        per_symbol_score = round(score / symbol_count, 3) if symbol_count > 1 else score
        severity = _severity(per_symbol_score, impact)
        # Write the score to the news table so every item has a score.
        try:
            db.execute(
                "UPDATE " + _table_for_source(row["source"]) +
                " SET score=?, severity=? WHERE post_id=?",
                (per_symbol_score, severity, row["post_id"]),
            )
        except sqlite3.Error:
            pass
        # Skip generic market-wrap posts: they are not company news and
        # their bodies contain many positive words that cause false alerts.
        if row["source"] == "trendlyne" and _is_market_wrap(row["title"]):
            continue
        if high_impact_only and impact == 0:
            continue
        if severity is None:
            continue
        day = (row["published_at_utc"] or "")[:10]
        symbols_list = [s.strip() for s in (row["symbols"] or "").split(",") if s.strip()]
        for symbol in symbols_list:
            symbol = symbol.strip()
            if not symbol:
                continue
            dedup_key = (str(row["title"] or "").strip().lower(), symbol)
            if dedup_key in seen_keys:
                continue
            exists = db.execute(
                "SELECT 1 FROM news_alerts WHERE lower(title)=? AND symbol=?",
                (dedup_key[0], symbol),
            ).fetchone()
            if exists:
                seen_keys.add(dedup_key)
                continue
            seen_keys.add(dedup_key)
            alerts.append(
                {
                    "post_id": row["post_id"],
                    "source": row["source"],
                    "symbol": symbol,
                    "severity": severity,
                    "score": per_symbol_score,
                    "impact": impact,
                    "title": row["title"],
                    "summary": row["summary"],
                    "url": row["url"],
                    "published_at_utc": row["published_at_utc"],
                }
            )
            if not day:
                continue
            key = (day, symbol)
            signal = signals.setdefault(
                key,
                {
                    "positive": 0,
                    "negative": 0,
                    "net": 0.0,
                    "top_title": None,
                    "top_url": None,
                    "top_abs": 0.0,
                },
            )
            if per_symbol_score > 0:
                signal["positive"] += 1
            elif per_symbol_score < 0:
                signal["negative"] += 1
            signal["net"] += per_symbol_score
            if abs(per_symbol_score) > signal["top_abs"]:
                signal["top_abs"] = abs(per_symbol_score)
                signal["top_title"] = row["title"]
                signal["top_url"] = row["url"]

    for alert in alerts:
        db.execute(
            """INSERT OR IGNORE INTO news_alerts(
                created_at, post_id, source, symbol, severity, score,
                impact, title, summary, url, published_at_utc
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                now, alert["post_id"], alert["source"], alert["symbol"],
                alert["severity"], alert["score"], alert["impact"],
                alert["title"], alert["summary"], alert["url"],
                alert["published_at_utc"],
            ),
        )
    for (day, symbol), signal in signals.items():
        db.execute(
            """INSERT INTO news_signals(
                signal_date, symbol, positive_count, negative_count,
                net_score, top_title, top_url, updated_at
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(signal_date, symbol) DO UPDATE SET
                positive_count=excluded.positive_count,
                negative_count=excluded.negative_count,
                net_score=excluded.net_score,
                top_title=excluded.top_title,
                top_url=excluded.top_url,
                updated_at=excluded.updated_at""",
            (
                day, symbol, signal["positive"], signal["negative"],
                round(signal["net"], 3), signal["top_title"],
                signal["top_url"], now,
            ),
        )

    if write:
        db.commit()
    else:
        db.rollback()

    alerts.sort(key=lambda item: abs(item["score"]), reverse=True)
    return {
        "rows_scanned": len(news_rows),
        "alerts": len(alerts),
        "signals": len(signals),
        "written": write,
        "sample": alerts[:10],
    }


def _ist(value: str | None) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if dt.tzinfo is None:
        return value
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def deliver(db: sqlite3.Connection, log_path: Path = DEFAULT_ALERT_LOG) -> dict[str, Any]:
    """Append unsent alerts to a log file as JSON lines, then mark them sent.

    One line per alert keeps the file easy to read, grep, and import.
    A failed write leaves ``sent`` at 0, so the next run tries again.
    """
    rows = db.execute(
        """SELECT id, created_at, post_id, source, symbol, severity, score,
                  impact, title, url, published_at_utc
           FROM news_alerts WHERE COALESCE(sent_log,0)=0
             AND date(COALESCE(published_at_utc,''), '+330 minutes') >= date('now', '+330 minutes')
           ORDER BY id"""
    ).fetchall()
    if not rows:
        return {"delivered": 0, "log": str(log_path)}

    log_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for row in rows:
        (
            alert_id, created_at, post_id, source, symbol, severity, score,
            impact, title, url, published_utc,
        ) = row
        lines.append(
            json.dumps(
                {
                    "id": alert_id,
                    "created_at_ist": _ist(created_at),
                    "published_at_ist": _ist(published_utc),
                    "symbol": symbol,
                    "severity": severity,
                    "score": score,
                    "impact": impact,
                    "source": source,
                    "title": title,
                    "url": url,
                    "post_id": post_id,
                },
                ensure_ascii=False,
            )
        )
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    ids = [row[0] for row in rows]
    db.executemany(
        "UPDATE news_alerts SET sent_log=1, sent=1 WHERE id=?", [(i,) for i in ids]
    )
    db.commit()
    return {"delivered": len(ids), "log": str(log_path)}


def send_telegram(db: sqlite3.Connection, token: str | None = None,
                  chat_id: str | None = None) -> dict[str, Any]:
    """Send unsent alerts to a Telegram chat, then mark them sent.

    Reads ``TELEGRAM_BOT_TOKEN`` and ``TELEGRAM_CHAT_ID`` from the
    environment when the arguments are not given. Returns a report; it
    does not raise when the credentials are missing.
    """
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return {"delivered": 0, "reason": "missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID"}
    rows = db.execute(
        """SELECT id, symbol, severity, score, title, url, published_at_utc,
                  source, summary
           FROM news_alerts WHERE COALESCE(sent_telegram,0)=0
             AND date(COALESCE(published_at_utc,''), '+330 minutes') >= date('now', '+330 minutes')
           ORDER BY id"""
    ).fetchall()
    if not rows:
        return {"delivered": 0, "reason": "no unsent alerts"}
    sent_ids: list[int] = []
    errors: list[str] = []
    for row in rows:
        alert_id, symbol, severity, score, title, url, published_utc, source, summary = row
        claimed = db.execute(
            "UPDATE news_alerts SET sent_telegram=1 WHERE id=? AND COALESCE(sent_telegram,0)=0",
            (alert_id,),
        ).rowcount
        db.commit()
        if not claimed:
            continue
        _, text = _format_alert(symbol, severity, score, title, summary, source,
                                url, published_utc)
        payload = urllib.parse.urlencode({
            "chat_id": chat_id, "text": text, "disable_web_page_preview": "true",
        }).encode("ascii")
        try:
            request = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=payload, method="POST",
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                response.read()
            sent_ids.append(alert_id)
        except Exception as error:  # noqa: BLE001 - network errors are data
            db.execute("UPDATE news_alerts SET sent_telegram=0 WHERE id=?", (alert_id,))
            db.commit()
            errors.append(f"{alert_id}: {type(error).__name__}: {error}")
    return {"delivered": len(sent_ids), "errors": errors}


def _format_alert(symbol, severity, score, title, summary, source, url,
                  published_utc) -> tuple[str, str]:
    """Return (title, body) for a phone alert."""
    emoji = "🟢" if severity == "great" else "🔴"
    full_title = (title or "").strip()
    # Truncate at a word boundary so the message is not cut mid-word.
    if len(full_title) > 120:
        cut = full_title[:120].rfind(" ")
        if cut < 60:
            cut = 120
        headline = full_title[:cut].rstrip()
    else:
        headline = full_title
    pub = _ist(published_utc) or ""
    lines = []
    if headline:
        lines.append(headline)
    meta = " · ".join(part for part in (source, pub) if part)
    if meta:
        lines.append(meta)
    if summary and summary.strip() and summary.strip() != full_title:
        short = summary.strip()
        if len(short) > 150:
            cut = short[:150].rfind(" ")
            if cut < 60:
                cut = 150
            short = short[:cut].rstrip()
        lines.append(short)
    if url:
        lines.append(url)
    return f"{emoji} {symbol} (score {score})", "\n".join(lines)


def send_ntfy(db: sqlite3.Connection, topic: str | None = None) -> dict[str, Any]:
    """Send unsent alerts to an ntfy.sh topic, then mark them sent.

    Reads ``NTFY_TOPIC`` from the environment when the argument is not
    given. ntfy.sh topics are public, so use a hard-to-guess name.
    """
    import os as _os
    topic = topic or _os.environ.get("NTFY_TOPIC")
    if not topic:
        return {"delivered": 0, "reason": "missing NTFY_TOPIC"}
    portfolio_topic = _os.environ.get("NTFY_PORTFOLIO_TOPIC", "partha_portfolio_news")
    # Portfolio symbols (best-effort; table may not exist yet).
    try:
        pf_rows = db.execute("SELECT symbol FROM portfolio_stocks").fetchall()
        pf_syms = {str(r[0]).upper() for r in pf_rows}
    except sqlite3.Error:
        pf_syms = set()
    rows = db.execute(
        """SELECT id, symbol, severity, score, title, url, published_at_utc,
                  source, summary
           FROM news_alerts WHERE COALESCE(sent_ntfy,0)=0
             AND date(COALESCE(published_at_utc,''), '+330 minutes') >= date('now', '+330 minutes')
           ORDER BY id"""
    ).fetchall()
    if not rows:
        return {"delivered": 0, "reason": "no unsent alerts"}
    sent_ids: list[int] = []
    errors: list[str] = []
    for row in rows:
        alert_id, symbol, severity, score, title, url, published_utc, source, summary = row
        # Claim the row first so two pollers cannot send the same alert.
        claimed = db.execute(
            "UPDATE news_alerts SET sent_ntfy=1 WHERE id=? AND COALESCE(sent_ntfy,0)=0",
            (alert_id,),
        ).rowcount
        db.commit()
        if not claimed:
            continue
        _, text = _format_alert(symbol, severity, score, title, summary, source,
                                url, published_utc)
        tag = "green_circle" if severity == "great" else "red_circle"
        headers = {
            "Title": f"{symbol} (score {score})",
            "Priority": "high" if severity == "worst" else "default",
            "Tags": tag,
        }
        if url:
            headers["Click"] = url
            headers["Actions"] = f"view, Open filing, {url}"
        ok = True
        try:
            request = urllib.request.Request(
                f"https://ntfy.sh/{urllib.parse.quote(topic, safe='')}",
                data=text.encode("utf-8"), method="POST",
                headers=headers,
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                response.read()
            sent_ids.append(alert_id)
        except Exception as error:  # noqa: BLE001 - network errors are data
            ok = False
            db.execute("UPDATE news_alerts SET sent_ntfy=0 WHERE id=?", (alert_id,))
            db.commit()
            errors.append(f"{alert_id}: {type(error).__name__}: {error}")
        # Also push portfolio-symbol alerts to the portfolio channel.
        if ok and portfolio_topic and (symbol or "").upper() in pf_syms:
            try:
                preq = urllib.request.Request(
                    f"https://ntfy.sh/{urllib.parse.quote(portfolio_topic, safe='')}",
                    data=text.encode("utf-8"), method="POST",
                    headers=headers,
                )
                with urllib.request.urlopen(preq, timeout=20) as response:
                    response.read()
            except Exception as error:  # noqa: BLE001
                errors.append(f"{alert_id} (portfolio): {type(error).__name__}: {error}")
    return {"delivered": len(sent_ids), "errors": errors, "topic": topic}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument(
        "--write",
        action="store_true",
        help="Save the alerts and signals (default is a dry run)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print only; this is the default",
    )
    parser.add_argument(
        "--deliver",
        action="store_true",
        help="Append unsent alerts to logs/alerts.log after a write",
    )
    parser.add_argument(
        "--telegram",
        action="store_true",
        help="Send unsent alerts to Telegram after a write (needs env vars)",
    )
    parser.add_argument(
        "--ntfy",
        action="store_true",
        help="Send unsent alerts to ntfy.sh after a write (needs NTFY_TOPIC)",
    )
    parser.add_argument(
        "--ntfy-topic",
        help="ntfy.sh topic name (default: NTFY_TOPIC env var)",
    )
    parser.add_argument("--alert-log", type=Path, default=DEFAULT_ALERT_LOG)
    parser.add_argument(
        "--recent-days", type=int, default=7,
        help="Only score news published in the last N days (default 7). "
             "Use 0 or --all for every row.",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="Score every news row, ignoring --recent-days.",
    )
    parser.add_argument(
        "--high-impact-only", action="store_true",
        help="Only alert on items with a high-impact keyword.",
    )
    args = parser.parse_args()
    write = args.write and not args.dry_run
    recent_days = None if args.all else (args.recent_days or None)
    if recent_days is not None and recent_days <= 0:
        recent_days = None
    db = sqlite3.connect(args.database, timeout=60)
    try:
        result = build(db, write=write, recent_days=recent_days,
                       high_impact_only=args.high_impact_only)
        if args.deliver:
            result["delivery"] = (
                deliver(db, args.alert_log)
                if write
                else {"delivered": 0, "note": "needs --write"}
            )
        if args.telegram:
            result["telegram"] = (
                send_telegram(db)
                if write
                else {"delivered": 0, "note": "needs --write"}
            )
        if args.ntfy:
            result["ntfy"] = (
                send_ntfy(db, args.ntfy_topic)
                if write
                else {"delivered": 0, "note": "needs --write"}
            )
    finally:
        db.close()
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
