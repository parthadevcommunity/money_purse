"""Build one small research brief for a stock symbol.

The brief gives an AI agent (or a person) the facts it needs in one
place: identity, price trend, momentum rank, growth score, value score,
and recent news with alert severity. Every section says ``ok`` or
``missing``, so a gap is visible and never filled with a zero.

Use it from the command line:

    python3 research.py RELIANCE
    python3 research.py RELIANCE --json

Or from the local app:

    GET /api/context?symbol=RELIANCE
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from market_analytics import PROJECT_ROOT
from market_analytics.tools.symbol_lookup import resolve as resolve_symbols

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
VALUE_DIR = ROOT / "docs" / "value-ranks"
IST = ZoneInfo("Asia/Kolkata")

NEWS_TABLES = (
    ("trendlyne_news", "trendlyne", "COALESCE(title, '')"),
    ("twitter_news", "twitter", "''"),
    ("telegram_news", "telegram", "''"),
)


def _ist(value: str | None) -> str | None:
    """Show a UTC ISO timestamp in Indian time."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if dt.tzinfo is None:
        return value
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def _num(value: Any, digits: int = 2) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), digits)


def _as_number(value: Any) -> Any:
    """Turn a numeric string into a number, else keep the text."""
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return value
        return round(number, 3)
    return _num(value, 3)


def _pct(new: float | None, old: float | None) -> float | None:
    if not new or not old or old == 0:
        return None
    return round((new / old - 1.0) * 100.0, 2)


def _identity(db: sqlite3.Connection, symbol: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT company, sector, partition FROM nse_search_index WHERE symbol=?",
        (symbol,),
    ).fetchone()
    if not row:
        return {"status": "missing", "company": None, "sector": None}
    return {
        "status": "ok",
        "company": row[0],
        "sector": row[1],
        "partition": row[2],
    }


def _price(db: sqlite3.Connection, symbol: str) -> dict[str, Any]:
    rows = db.execute(
        "SELECT trade_date, close, volume FROM daily_prices "
        "WHERE symbol=? AND close IS NOT NULL ORDER BY trade_date DESC LIMIT 260",
        (symbol,),
    ).fetchall()
    if not rows:
        return {"status": "missing", "reason": "no rows in daily_prices"}
    rows = list(reversed(rows))  # oldest first
    closes = [float(r[1]) for r in rows]
    volumes = [float(r[2] or 0) for r in rows]
    last = closes[-1]

    def back(n: int) -> float | None:
        return closes[-1 - n] if len(closes) > n else None

    def sma(n: int) -> float | None:
        window = closes[-n:]
        if len(window) < n:
            return None
        return round(sum(window) / n, 2)

    sma20, sma50, sma200 = sma(20), sma(50), sma(200)
    if sma20 and sma50 and last > sma20 > sma50:
        trend = "up"
    elif sma20 and sma50 and last < sma20 < sma50:
        trend = "down"
    else:
        trend = "sideways"

    window_52w = closes[-250:]
    high_52w, low_52w = max(window_52w), min(window_52w)
    vol20 = round(sum(volumes[-20:]) / len(volumes[-20:]), 0) if volumes else None

    return {
        "status": "ok",
        "last_close": round(last, 2),
        "last_date": rows[-1][0],
        "change_1d_pct": _pct(last, back(1)),
        "change_1w_pct": _pct(last, back(5)),
        "change_1m_pct": _pct(last, back(21)),
        "change_3m_pct": _pct(last, back(63)),
        "change_1y_pct": _pct(last, back(250)),
        "sma20": sma20,
        "sma50": sma50,
        "sma200": sma200,
        "trend": trend,
        "high_52w": round(high_52w, 2),
        "low_52w": round(low_52w, 2),
        "pct_from_52w_high": _pct(last, high_52w),
        "avg_volume_20d": vol20,
        "rows_used": len(rows),
    }


def _momentum(db: sqlite3.Connection, symbol: str) -> dict[str, Any]:
    latest = db.execute(
        "SELECT MAX(snapshot_date) FROM momentum_rank_history"
    ).fetchone()
    snapshot = latest[0] if latest else None
    if not snapshot:
        return {"status": "missing", "reason": "momentum_rank_history is empty"}

    models: dict[str, Any] = {}
    for model in ("V1", "V2"):
        row = db.execute(
            "SELECT rank, score, momentum_status, close, metrics_json "
            "FROM momentum_rank_history "
            "WHERE snapshot_date=? AND model=? AND symbol=?",
            (snapshot, model, symbol),
        ).fetchone()
        if not row:
            continue
        universe = db.execute(
            "SELECT COUNT(*) FROM momentum_rank_history "
            "WHERE snapshot_date=? AND model=?",
            (snapshot, model),
        ).fetchone()[0]
        metrics: Any = None
        if row[4]:
            try:
                metrics = json.loads(row[4])
            except ValueError:
                metrics = None
        if isinstance(metrics, dict):
            # Keep the brief small: signal keys only, never identity keys.
            keep = (
                "RSI_14", "MACD", "MACD_Signal", "Volume_Ratio",
                "Return_1M_%", "Return_3M_%", "Return_6M_%",
                "Momentum_V2_Score_%", "V2_ATR14_%",
                "V2_Pct_Below_52W_High", "Bullish_Trend", "Momentum_Status",
            )
            metrics = {
                key: _as_number(metrics[key])
                for key in keep
                if key in metrics and metrics[key] is not None
            }
        models[model] = {
            "rank": row[0],
            "universe": universe,
            "percentile": round(row[0] / universe * 100.0, 2) if universe else None,
            "score": _num(row[1]),
            "status": row[2],
            "close": _num(row[3]),
            "metrics": metrics,
        }

    if not models:
        return {
            "status": "missing",
            "snapshot_date": snapshot,
            "reason": "symbol is not in the latest momentum snapshot",
        }
    return {"status": "ok", "snapshot_date": snapshot, "models": models}


def _concalls(db: sqlite3.Connection, symbol: str) -> dict[str, Any]:
    """Last saved concall transcripts for the symbol."""
    try:
        rows = db.execute(
            "SELECT quarter_end, fy, quarter, filed_date, title, source, "
            "source_url, transcript_chars FROM concall_transcripts "
            "WHERE symbol=? ORDER BY quarter_end DESC, source LIMIT 8",
            (symbol,),
        ).fetchall()
        total = db.execute(
            "SELECT COUNT(*) FROM concall_transcripts WHERE symbol=?", (symbol,)
        ).fetchone()[0]
    except sqlite3.Error as error:
        return {"status": "missing", "reason": str(error), "count": 0, "items": []}
    if not rows:
        return {"status": "missing", "count": 0, "items": []}
    items = [
        {
            "quarter_end": row[0],
            "fy": row[1],
            "quarter": row[2],
            "filed_date": row[3],
            "title": row[4],
            "source": row[5],
            "source_url": row[6],
            "transcript_chars": row[7],
        }
        for row in rows
    ]
    return {"status": "ok", "count": total, "items": items}


def _growth(db: sqlite3.Connection, symbol: str) -> dict[str, Any]:
    latest = db.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()
    snapshot = latest[0] if latest else None
    if not snapshot:
        return {"status": "missing", "reason": "growth_scores is empty"}
    row = db.execute(
        "SELECT final_score, eligible, data_coverage, revenue_growth, "
        "pat_growth, eps_growth, roe, roce, debt_equity, financial_year "
        "FROM growth_scores WHERE snapshot_date=? AND symbol=?",
        (snapshot, symbol),
    ).fetchone()
    if not row:
        return {
            "status": "missing",
            "snapshot_date": snapshot,
            "reason": "symbol has no growth score in the latest snapshot",
        }
    # growth_scores stores data_coverage as a 0-1 fraction.
    coverage = row[2]
    return {
        "status": "ok",
        "snapshot_date": snapshot,
        "final_score": _num(row[0]),
        "eligible": bool(row[1]),
        "data_coverage_pct": _num(coverage * 100.0, 1) if coverage is not None else None,
        "revenue_growth": _num(row[3]),
        "pat_growth": _num(row[4]),
        "eps_growth": _num(row[5]),
        "roe": _num(row[6]),
        "roce": _num(row[7]),
        "debt_equity": _num(row[8]),
        "financial_year": row[9],
    }


def _value(symbol: str, value_dir: Path = VALUE_DIR) -> dict[str, Any]:
    index_path = value_dir / "index.json"
    snapshot = None
    if index_path.exists():
        try:
            data = json.loads(index_path.read_text())
            dates = data.get("snapshot_dates") or []
            snapshot = dates[0] if dates else None
        except (ValueError, OSError):
            snapshot = None
    if not snapshot:
        files = sorted(value_dir.glob("*.json"))
        files = [f for f in files if f.name != "index.json"]
        if not files:
            return {"status": "missing", "reason": "no value rank file"}
        snapshot = files[-1].stem
    path = value_dir / f"{snapshot}.json"
    if not path.exists():
        return {
            "status": "missing",
            "snapshot_date": snapshot,
            "reason": "value rank file for the latest snapshot is absent",
        }
    try:
        rows = json.loads(path.read_text()).get("rows") or []
    except (ValueError, OSError) as error:
        return {
            "status": "missing",
            "snapshot_date": snapshot,
            "reason": f"cannot read value rank file: {error}",
        }
    total = len(rows)
    for row in rows:
        if row.get("symbol") == symbol:
            return {
                "status": "ok",
                "snapshot_date": snapshot,
                "rank": row.get("rank"),
                "universe": total,
                "value_score": row.get("value_score"),
                "data_coverage": row.get("data_coverage"),
                "score_status": row.get("score_status"),
                "market_cap": row.get("market_cap"),
                "pe": row.get("pe"),
                "ev_ebitda": row.get("ev_ebitda"),
            }
    return {
        "status": "missing",
        "snapshot_date": snapshot,
        "universe": total,
        "reason": "symbol is not in the latest value rank list",
    }


def _news(db: sqlite3.Connection, symbol: str, days: int = 30) -> dict[str, Any]:
    since = (datetime.now(IST) - timedelta(days=days)).isoformat(timespec="seconds")
    pattern = f"%,{symbol},%"
    items: list[dict[str, Any]] = []
    for table, source, title_col in NEWS_TABLES:
        try:
            rows = db.execute(
                f"SELECT post_id, {title_col}, summary, url, published_at_utc, "
                f"scraped_at, symbols FROM {table} "
                f"WHERE ','||COALESCE(symbols,'')||',' LIKE ? "
                f"AND COALESCE(published_at_utc, published_at) >= ? "
                f"ORDER BY COALESCE(published_at_utc, published_at) DESC LIMIT 10",
                (pattern, since),
            ).fetchall()
        except sqlite3.Error:
            continue
        for post_id, title, summary, url, published_utc, scraped_utc, symbols in rows:
            items.append(
                {
                    "post_id": post_id,
                    "source": source,
                    "title": title or summary,
                    "summary": summary,
                    "url": url,
                    "symbols": symbols,
                    "published_at_utc": published_utc,
                    "published_at_ist": _ist(published_utc),
                    "scraped_at": scraped_utc,
                    "scraped_at_ist": _ist(scraped_utc),
                }
            )
    items.sort(key=lambda i: i["published_at_utc"] or "", reverse=True)
    items = items[:10]

    try:
        tag_map = {
            (row[0], str(row[1])): row[2]
            for row in db.execute(
                "SELECT source, post_id, severity FROM news_alerts WHERE symbol=?",
                (symbol,),
            )
        }
    except sqlite3.Error:
        tag_map = {}
    for item in items:
        item["severity"] = tag_map.get((item.get("source"), str(item.get("post_id"))))

    alerts: list[dict[str, Any]] = []
    try:
        rows = db.execute(
            "SELECT severity, score, impact, title, url, published_at_utc "
            "FROM news_alerts WHERE symbol=? ORDER BY published_at_utc DESC LIMIT 5",
            (symbol,),
        ).fetchall()
        for severity, score, impact, title, url, published_utc in rows:
            alerts.append(
                {
                    "severity": severity,
                    "score": score,
                    "impact": impact,
                    "title": title,
                    "url": url,
                    "published_at_ist": _ist(published_utc),
                }
            )
    except sqlite3.Error:
        pass

    signals: list[dict[str, Any]] = []
    try:
        rows = db.execute(
            "SELECT signal_date, positive_count, negative_count, net_score, top_title "
            "FROM news_signals WHERE symbol=? ORDER BY signal_date DESC LIMIT 10",
            (symbol,),
        ).fetchall()
        for day, pos, neg, net, top in rows:
            signals.append(
                {
                    "date": day,
                    "positive": pos,
                    "negative": neg,
                    "net_score": net,
                    "top_title": top,
                }
            )
        today = datetime.now(IST).date().isoformat()
        frontier = (datetime.now(IST).date() - timedelta(days=14)).isoformat()
        published = db.execute(
            "SELECT COUNT(*) FROM news_signals "
            "WHERE signal_date BETWEEN ? AND ?",
            (frontier, today),
        ).fetchone()[0]
    except sqlite3.Error:
        published = 0

    status = "ok" if items else ("stale" if published else "missing")
    return {
        "status": status,
        "window_days": days,
        "signal_coverage_last_14d": published,
        "count": len(items),
        "items": items,
        "alerts": alerts,
        "signals": signals,
    }


def build_context(
    symbol: str,
    database: Path | str = DEFAULT_DATABASE,
    value_dir: Path = VALUE_DIR,
) -> dict[str, Any]:
    """Return the brief for ``symbol`` as a plain dict."""
    raw = str(symbol or "").strip()
    symbol = raw.upper()
    brief: dict[str, Any] = {
        "query": raw,
        "symbol": symbol,
        "generated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
    }
    if not symbol:
        brief["error"] = "symbol is required"
        return brief

    db = sqlite3.connect(database, timeout=30)
    db.row_factory = None
    try:
        # Accept a partial name or a small typo, then keep the best match.
        known = db.execute(
            "SELECT 1 FROM nse_search_index WHERE symbol=?", (symbol,)
        ).fetchone() or db.execute(
            "SELECT 1 FROM daily_prices WHERE symbol=? LIMIT 1", (symbol,)
        ).fetchone()
        matches = resolve_symbols(raw, db, limit=5) if not known else []
        if not known and matches:
            brief["symbol"] = matches[0]["symbol"]
            brief["match"] = {
                "query": raw,
                "symbol": matches[0]["symbol"],
                "method": matches[0]["method_label"],
                "score": matches[0]["score"],
            }
            symbol = matches[0]["symbol"]
        if matches:
            brief["candidates"] = [
                {
                    "symbol": m["symbol"],
                    "company": m["company"],
                    "score": m["score"],
                    "method": m["method_label"],
                }
                for m in matches
            ]
        identity = _identity(db, symbol)
        brief["identity"] = identity
        if identity["status"] == "missing":
            priced = db.execute(
                "SELECT COUNT(*) FROM daily_prices WHERE symbol=?", (symbol,)
            ).fetchone()[0]
            if not priced:
                brief["error"] = f"unknown or unpriced symbol: {raw or symbol}"
                brief["missing"] = [
                    "identity", "price", "momentum", "growth", "value", "news"
                ]
                return brief
        brief["price"] = _price(db, symbol)
        brief["momentum"] = _momentum(db, symbol)
        brief["growth"] = _growth(db, symbol)
        brief["news"] = _news(db, symbol)
        brief["concalls"] = _concalls(db, symbol)
    finally:
        db.close()

    brief["value"] = _value(symbol, Path(value_dir))

    missing = [
        name for name in ("identity", "price", "momentum", "growth", "value", "news")
        if brief.get(name, {}).get("status") == "missing"
    ]
    stale = [
        name for name in ("identity", "price", "momentum", "growth", "value", "news")
        if brief.get(name, {}).get("status") == "stale"
    ]
    brief["missing"] = missing
    brief["stale"] = stale
    brief["complete"] = not missing
    return brief


def _print_text(brief: dict[str, Any]) -> None:
    if brief.get("error"):
        print(f"ERROR: {brief['error']}")
        return
    ident = brief.get("identity", {})
    price = brief.get("price", {})
    match = brief.get("match")
    if match:
        print(
            f"Matched '{match['query']}' to {match['symbol']} "
            f"({match['method']}, score {match['score']})"
        )
    print(f"{brief['symbol']} - {ident.get('company') or 'name not found'}")
    print(f"Sector: {ident.get('sector') or 'not found'}   Built: {brief['generated_at_ist']}")
    if price.get("status") == "ok":
        print(
            f"Price: {price['last_close']} on {price['last_date']}  "
            f"1d {price['change_1d_pct']}%  1m {price['change_1m_pct']}%  "
            f"1y {price['change_1y_pct']}%  trend {price['trend']}"
        )
        print(
            f"52w high {price['high_52w']} ({price['pct_from_52w_high']}% away)  "
            f"low {price['low_52w']}  SMA20 {price['sma20']}  SMA50 {price['sma50']}"
        )
    else:
        print("Price: missing")
    mom = brief.get("momentum", {})
    if mom.get("status") == "ok":
        for model, data in mom["models"].items():
            print(
                f"Momentum {model}: rank {data['rank']}/{data['universe']} "
                f"({data['percentile']}%) score {data['score']} "
                f"status {data['status']} on {mom['snapshot_date']}"
            )
    else:
        print("Momentum: missing")
    growth = brief.get("growth", {})
    if growth.get("status") == "ok":
        print(
            f"Growth: score {growth['final_score']} eligible {growth['eligible']} "
            f"coverage {growth['data_coverage_pct']}% FY {growth['financial_year']}"
        )
    else:
        print("Growth: missing")
    value = brief.get("value", {})
    if value.get("status") == "ok":
        print(
            f"Value: rank {value['rank']}/{value['universe']} "
            f"score {value['value_score']} status {value['score_status']} "
            f"on {value['snapshot_date']}"
        )
    else:
        print(f"Value: missing ({value.get('reason')})")
    news = brief.get("news", {})
    count = news.get("count", 0)
    word = "item" if count == 1 else "items"
    print(f"News: {count} {word} in {news.get('window_days')} days")
    for item in (news.get("items") or [])[:5]:
        print(f"  - {item['published_at_ist']} [{item['source']}] {item['title']}")
    for alert in news.get("alerts") or []:
        print(f"  ! {alert['severity']} {alert['score']} {alert['title']}")
    concalls = brief.get("concalls", {})
    if concalls.get("status") == "ok":
        print(f"Concalls: {concalls['count']} saved transcript(s)")
        for call in (concalls.get("items") or [])[:4]:
            print(
                f"  - {call['quarter']} {call['fy']} ({call['quarter_end']}) "
                f"[{call['source']}] {(call.get('title') or '')[:90]}"
            )
    else:
        print("Concalls: missing")
    if brief.get("missing"):
        print("MISSING: " + ", ".join(brief["missing"]))
    if brief.get("stale"):
        print("STALE: " + ", ".join(brief["stale"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol", help="NSE symbol, for example RELIANCE")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--value-dir", type=Path, default=VALUE_DIR)
    parser.add_argument("--json", action="store_true", help="Print JSON")
    args = parser.parse_args()
    brief = build_context(args.symbol, args.database, args.value_dir)
    if args.json:
        print(json.dumps(brief, indent=2, ensure_ascii=False))
    else:
        _print_text(brief)
    if brief.get("error"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
