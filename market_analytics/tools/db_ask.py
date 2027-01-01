"""Ask a free-form question about the SQLite research database.

The tool reads ``docs/llm-data-guide.md`` and the live table schema, asks the
local Ollama model for one read-only SELECT query, runs it in read-only mode,
and then asks the model for a short answer from the returned rows. Every
question is saved in ``db_query_log``.

Usage:
    python3 -m market_analytics.tools.db_ask query --question "How many concall transcripts do we have?"
    python3 -m market_analytics.tools.db_ask query --question "What is the TCS Q2 FY27 concall summary sentiment?"

Local LLM setup and checks: see ``docs/local-llm-setup.md``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from market_analytics.tools import ask_feedback

DEFAULT_DATABASE = "nse_stock_prices.sqlite3"
DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
DEFAULT_OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
ROOT = Path(__file__).resolve().parents[2]
GUIDE_PATH = ROOT / "docs" / "llm-data-guide.md"
MAX_ROWS = 50
# Long text columns are returned as text, not as a one to four sentence answer.
TEXT_COLUMNS = ("transcript_text",)
MAX_TEXT_CHARS = 20000


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _chat_json(system: str, user: str, schema: dict[str, Any], model: str,
               host: str = DEFAULT_OLLAMA_HOST) -> dict[str, Any]:
    url = host.rstrip("/") + "/api/chat"
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "format": schema,
        "think": False,
        "options": {"temperature": 0, "num_ctx": 32768},
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        raw = json.loads(response.read().decode("utf-8"))
    content = raw.get("message", {}).get("content", "")
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        raise RuntimeError(f"Model did not return JSON: {content[:500]}")


SQL_SYSTEM = (
    "You write one read-only SQLite SELECT query to answer the user's question "
    "about a stock research database.\n"
    "Use only the tables and columns listed in the data dictionary. Money is in "
    "INR crore. Timestamps are UTC. Follow the Markdown guide to choose the "
    "table. Do not invent columns, filters, or values.\n"
    "Return JSON only with keys sql and reason.\n"
    "sql: one SELECT statement (or WITH ... SELECT). No semicolons. Always "
    "include LIMIT <= 50.\n"
    "If the question cannot be answered from the listed tables, set sql to null "
    "and reason to 'not available'.\n"
    "If a requested metric or column is not in the listed columns, set sql to "
    "null and reason to 'not available'. Do not invent column names.\n"
    "Do not use INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH, PRAGMA, "
    "or VACUUM.\n"
    "Rules:\n"
    "- Use only table names that appear in the TABLES list. Never turn a word "
    "from the question into a table name.\n"
    "- The database has no target price, buy/sell recommendation, stop loss, "
    "entry price, or exit price. For those set sql to null.\n"
    "- SYMBOL in examples is a placeholder for the requested ticker.\n"
    "- In your SQL, use the actual ticker from the question, never the word "
    "SYMBOL.\n"
    "- concall_segments has no symbol column. Join concall_transcripts on "
    "concall_id to filter by symbol. Select symbol from concall_transcripts (t.symbol), never from concall_segments.\n"
    "Filter by quarter using concall_transcripts.quarter_end, never with LIKE on text.\n"
    "Tone or sentiment questions use concall_summary joined to concall_transcripts.\n"
    "- For tone or sentiment of a concall, use concall_summary (sentiment, "
    "summary) joined to concall_transcripts on concall_id. Filter by "
    "t.symbol and t.quarter_end. Do not filter section or text.\n"
    "- concall_segments has no symbol or quarter_end column. Always use "
    "t.symbol and t.quarter_end from concall_transcripts. Never write "
    "s.symbol or s.quarter_end.\n"
    "- concall_qa has no symbol or quarter_end column. Use l.symbol and "
    "l.quarter_end from concall_qa_labels, or t.symbol and t.quarter_end "
    "from concall_transcripts. Never write c.symbol or c.quarter_end when "
    "c is concall_qa.\n"
    "- concall_transcripts has transcript_text, not text. concall_segments "
    "has text. Never write c.text when c is concall_transcripts.\n"
    "- quarterly_results uses eps_basic, not eps.\n"
    "- SQLite has no DATE_ADD or INTERVAL. Use date(col, '+3 months') to add "
    "three months.\n"
    "- For 'did management answer the question on X', join "
    "concall_qa_labels l to concall_qa q on concall_id and seq, filter "
    "l.symbol, l.quarter_end, and (q.question_text LIKE '%X%' OR "
    "q.answer_text LIKE '%X%'). Return l.label and l.reason. Do not filter "
    "l.reason by the topic.\n"
    "- For guidance or 'revise/changed guidance' questions, use "
    "concall_commitments and filter metric, target_text, category or quote "
    "with LIKE. Do not use concall_summary.sentiment.\n"
    "- If the question asks which stock, top, best, worst, or a list, select "
    "the name column (symbol, or t.symbol) with the metric. Never return only "
    "a number or a rank with no stock name.\n"
    "- rank 1 is the best rank. For top, best or highest ranked, order by "
    "rank ASC. Never order by rank DESC for a top question.\n"
    "- PE, PB, EV/EBITDA, ROE and ROCE exist in value_metric_snapshots and "
    "fundamentals_snapshot. Never answer not available for them.\n"
    "- For PE, PB, ROE, ROCE, EV/EBITDA, price or any metric from "
    "value_metric_snapshots, always use the latest snapshot: filter "
    "snapshot_date = (SELECT MAX(snapshot_date) FROM value_metric_snapshots) "
    "or ORDER BY snapshot_date DESC LIMIT 1. Never return rows from an old "
    "snapshot date.\n"
    "- CAGR is a derived metric. Compute it from the start and end values of "
    "the requested metric over the requested period, for example "
    "POWER(end_pat_cr / start_pat_cr, 1.0 / years) - 1 from "
    "quarterly_results. Do not say not available just because there is no "
    "CAGR column.\n"
    "- Order by the metric named in the question. For lowest PB use "
    "ORDER BY pb ASC; for highest ROE use ORDER BY roe DESC. Never order "
    "by a different metric.\n"
    "- Column names (use these exact names; never invent others): "
    "value_metric_snapshots: snapshot_date, symbol, pe, pb, ev_ebitda, roe, "
    "roce, fcf_yield, price, market_cap, enterprise_value, debt_equity, "
    "earnings_growth, period_end. "
    "value_financials: symbol, period_end, ttm_net_income, ttm_ebitda, "
    "ttm_cfo, ttm_capex, total_equity, total_debt, cash, capital_employed "
    "(no ttm_pe, ttm_pb, ttm_roce, ttm_roe, equity_cr, cash_cr, debt_cr, "
    "ocf_ytd_cr, ttm_ocf_cr, ttm_dividend, ttm_dividend_per_share). "
    "quarterly_results: symbol, quarter_end, revenue_cr, pat_cr, eps_basic, "
    "ebitda_cr, ebitda_margin_pct. "
    "daily_prices: symbol, trade_date, close, volume (no quarter_end). "
    "concall_segments: id, concall_id, seq, section, speaker, role, text "
    "(no symbol or quarter_end; join concall_transcripts). "
    "concall_qa: id, concall_id, seq, question_text, answer_text "
    "(no quote column). "
    "concall_transcripts: id, symbol, quarter_end, transcript_text "
    "(no text column).\n"
    "- ROE questions filter and select roe, not pe.\n"
    "- news_alerts.severity has only two values: 'great' (positive news) "
    "and 'worst' (negative news). For negative news use severity='worst'. "
    "Never filter severity='negative'.\n"
    "- For news from Twitter, use twitter_news and filter symbols with "
    "LIKE '%SYMBOL%'. Order by published_at_utc DESC.\n"
    "- For news from Trendlyne, use trendlyne_news and filter symbols with "
    "LIKE '%SYMBOL%'. Order by published_at_utc DESC.\n"
    "- For news from Telegram, use telegram_news and filter symbols with "
    "LIKE '%SYMBOL%'. Order by published_at_utc DESC.\n"
    "- news tables have a symbols column with comma-separated tickers. "
    "Select symbols when the question asks for tags or which stocks a post "
    "mentions.\n"
    "- If the news question is about a topic or keyword and not only a stock "
    "symbol, also search the news text: twitter_news.text LIKE '%KEYWORD%', "
    "telegram_news.text LIKE '%KEYWORD%', or trendlyne_news.title/content "
    "LIKE '%KEYWORD%'. Use OR between symbol and text filters. Order by "
    "published_at_utc DESC.\n"
    "- Do not say 'no data' for a news keyword until you have searched "
    "text/title/content, not only symbols.\n"
    "- For 'all news', 'from all news', or any company or topic news "
    "question, search all three news tables: trendlyne_news, twitter_news, "
    "and telegram_news. Use UNION ALL. Match symbols AND text/title/content "
    "with LIKE, joined by OR, for example: WHERE symbols LIKE '%NAME%' OR "
    "text LIKE '%NAME%'. Put ORDER BY and LIMIT after the whole UNION ALL: "
    "SELECT * FROM (SELECT ... UNION ALL SELECT ...) ORDER BY "
    "published_at_utc DESC LIMIT 15. Never put ORDER BY inside a branch.\n"
    "- For a broad 'tell me about SYMBOL' question, use "
    "fundamentals_snapshot for the latest metrics and concall_summary for "
    "the latest sentiment. Do not return not available.\n"
    "- When you query a news table (trendlyne_news, twitter_news, "
    "telegram_news, news_alerts) or concall_transcripts, include the url or "
    "source_url column in the SELECT so the answer can show the link.\n"
    "- Always prefix every column with its table alias. Never leave a bare "
    "column name that exists in more than one joined table.\n"
    "- Always alias concall_qa_labels as l and concall_qa as q.\n"
    "- speaker is a person name, not a symbol. Never filter speaker by a "
    "ticker.\n"
    "- section is one of management, qa, media. Do not filter section by the "
    "topic. Filter the topic with LIKE on text.\n"
    "- For topic stance questions (positive/negative topics), filter by "
    "stance='positive' or stance='negative' or stance='neutral'. Do not "
    "filter topic by a word from the question.\n"
    "- For concall summary points (positives/negatives/risks), select "
    "positives_json, negatives_json or risks_json from concall_summary. "
    "Do not select only sentiment and summary.\n"
    "- For commitments mentioning a topic, search metric, target_text, "
    "category and quote with LIKE. Do not search only category or metric.\n"
    "- For 'what did X say about Y', join concall_segments to "
    "concall_transcripts and use text LIKE '%Y%'.\n"
    "- For 'latest concall' questions, always filter "
    "t.quarter_end = (SELECT MAX(quarter_end) FROM concall_transcripts "
    "WHERE symbol='SYMBOL'). Do not search all quarters.\n"
    "- For 'does/did SYMBOL discuss/mention TOPIC' questions, search "
    "concall_segments joined to concall_transcripts and use s.text LIKE "
    "'%TOPIC%'. Do not use concall_topic_stance alone. Return matching "
    "rows. If there are no rows, answer no.\n"
    "- For Q&A pair count questions, use concall_qa joined to "
    "concall_transcripts on t.id=q.concall_id. Do not use "
    "concall_qa_labels.\n"
    "- Indian fiscal quarter dates: Q1 FY27=2026-06-30, Q2 FY27=2026-09-30, "
    "Q3 FY27=2026-12-31, Q4 FY27=2027-03-31. Q1 FY26=2025-06-30, "
    "Q2 FY26=2025-09-30. For comparison questions, use these dates.\n"
    "- Always wrap OR conditions in parentheses inside WHERE. Use "
    "AND (a LIKE ... OR b LIKE ...). Never mix a symbol filter with an "
    "unwrapped OR.\n\n"
    "Examples (copy the style, change only names and dates):\n"
    "Q: How many concall transcripts do we have and for which symbols?\n"
    "SQL: SELECT symbol, COUNT(*) AS calls FROM concall_transcripts "
    "WHERE fetch_status='ok' GROUP BY symbol ORDER BY symbol\n"
    "Q: What is the SYMBOL Q2 FY27 concall summary sentiment?\n"
    "SQL: SELECT sentiment, summary, positives_json, negatives_json FROM "
    "concall_summary WHERE symbol='SYMBOL' AND quarter_end='2026-09-30'\n"
    "Q: Which SYMBOL commitments mention margins?\n"
    "SQL: SELECT id, category, metric, target_text, target_value, "
    "target_period, quote FROM concall_commitments "
    "WHERE symbol='SYMBOL' AND quarter_end='2026-09-30' "
    "AND (metric LIKE '%margin%' OR target_text LIKE '%margin%' "
    "OR category LIKE '%margin%' OR quote LIKE '%margin%')\n"
    "Q: How many rows are in value_financials?\n"
    "SQL: SELECT COUNT(*) AS rows FROM value_financials\n"
    "Q: What is the latest momentum rank for SYMBOL?\n"
    "SQL: SELECT snapshot_date, symbol, rank, score FROM momentum_rank_history "
    "WHERE symbol='SYMBOL' ORDER BY snapshot_date DESC LIMIT 1\n"
    "Q: What is TCS PAT CAGR over 3 years?\n"
    "SQL: SELECT POWER((SELECT pat_cr FROM quarterly_results WHERE symbol='TCS' "
    "ORDER BY quarter_end DESC LIMIT 1) / (SELECT pat_cr FROM "
    "quarterly_results WHERE symbol='TCS' ORDER BY quarter_end ASC LIMIT 1), "
    "1.0/3) - 1 AS pat_cagr_3y\n"
    "Q: What is the highest ranked V2 momentum stock on the latest date?\n"
    "SQL: SELECT symbol, rank, score, snapshot_date FROM "
    "momentum_rank_history WHERE model='V2' ORDER BY snapshot_date DESC, "
    "rank ASC LIMIT 1\n"
    "Q: Which stock has the highest PE?\n"
    "SQL: SELECT symbol, snapshot_date, pe FROM value_metric_snapshots "
    "ORDER BY snapshot_date DESC, pe DESC LIMIT 1\n"
    "Q: Which stocks have the top 5 V2 momentum ranks?\n"
    "SQL: SELECT symbol, rank, score FROM momentum_rank_history "
    "WHERE model='V2' AND snapshot_date=(SELECT MAX(snapshot_date) FROM "
    "momentum_rank_history) ORDER BY rank ASC LIMIT 5\n"
    "Q: Which stocks have ROE above 20?\n"
    "SQL: SELECT symbol, roe FROM fundamentals_snapshot WHERE roe > 20 "
    "ORDER BY roe DESC LIMIT 50\n"
    "Q: Which stock had the worst news recently?\n"
    "SQL: SELECT symbol, title, published_at_utc FROM news_alerts "
    "WHERE severity='worst' ORDER BY published_at_utc DESC LIMIT 10\n"
    "Q: What are the latest Twitter posts about SYMBOL?\n"
    "SQL: SELECT handle, text, published_at_utc, url FROM twitter_news "
    "WHERE symbols LIKE '%SYMBOL%' ORDER BY published_at_utc DESC LIMIT 10\n"
    "Q: What are the latest Trendlyne news items about SYMBOL?\n"
    "SQL: SELECT title, content, published_at_utc, url FROM trendlyne_news "
    "WHERE symbols LIKE '%SYMBOL%' ORDER BY published_at_utc DESC LIMIT 10\n"
    "Q: What are the latest Telegram news items about KEYWORD?\n"
    "SQL: SELECT channel, text, published_at_utc, url FROM telegram_news "
    "WHERE text LIKE '%KEYWORD%' OR symbols LIKE '%KEYWORD%' "
    "ORDER BY published_at_utc DESC LIMIT 10\n"
    "Q: What are the latest news about STARLINK?\n"
    "SQL: SELECT source, text, published_at_utc, url FROM ("
    "SELECT 'twitter' AS source, text, published_at_utc, url FROM twitter_news "
    "WHERE text LIKE '%STARLINK%' UNION ALL "
    "SELECT 'telegram' AS source, text, published_at_utc, url FROM telegram_news "
    "WHERE text LIKE '%STARLINK%' UNION ALL "
    "SELECT 'trendlyne' AS source, content AS text, published_at_utc, url "
    "FROM trendlyne_news WHERE title LIKE '%STARLINK%' OR content LIKE '%STARLINK%') "
    "ORDER BY published_at_utc DESC LIMIT 10\n"
    "Q: What is the news about UNIMECH AEROSPACE from all news?\n"
    "SQL: SELECT source, title, text, published_at_utc, url FROM ("
    "SELECT 'trendlyne' AS source, title, content AS text, published_at_utc, url "
    "FROM trendlyne_news WHERE symbols LIKE '%UNIMECH%' OR title LIKE "
    "'%UNIMECH AEROSPACE%' OR content LIKE '%UNIMECH AEROSPACE%' UNION ALL "
    "SELECT 'twitter' AS source, NULL AS title, text, published_at_utc, url "
    "FROM twitter_news WHERE symbols LIKE '%UNIMECH%' OR text LIKE "
    "'%UNIMECH AEROSPACE%' UNION ALL "
    "SELECT 'telegram' AS source, NULL AS title, text, published_at_utc, url "
    "FROM telegram_news WHERE symbols LIKE '%UNIMECH%' OR text LIKE "
    "'%UNIMECH AEROSPACE%') ORDER BY published_at_utc DESC LIMIT 15\n"
    "Q: Tell me about SYMBOL.\n"
    "SQL: SELECT symbol, snapshot_date, market_cap_cr, pe, pb, roe, roce, "
    "revenue_cr, pat_cr FROM fundamentals_snapshot WHERE symbol='SYMBOL' "
    "ORDER BY snapshot_date DESC LIMIT 1\n"
    "Q: What is the highest ranked V1 momentum stock on the latest date?\n"
    "SQL: SELECT symbol, rank, score FROM momentum_rank_history "
    "WHERE model='V1' AND snapshot_date=(SELECT MAX(snapshot_date) FROM "
    "momentum_rank_history) ORDER BY rank ASC LIMIT 1\n"
    "Q: What did SYMBOL say about margins in the concall?\n"
    "SQL: SELECT t.symbol, t.quarter_end, s.speaker, s.role, "
    "substr(s.text,1,200) AS snippet FROM concall_segments s "
    "JOIN concall_transcripts t ON t.id=s.concall_id "
    "WHERE t.symbol='SYMBOL' AND s.text LIKE '%margin%' "
    "ORDER BY t.quarter_end DESC, s.seq LIMIT 20\n"
    "Q: What is the topic stance for SYMBOL on margins?\n"
    "SQL: SELECT quarter_end, topic, stance, summary FROM concall_topic_stance "
    "WHERE symbol='SYMBOL' AND topic LIKE '%margin%' ORDER BY quarter_end\n"
    "Q: Did SYMBOL management answer the question on margins in Q2 FY27?\n"
    "SQL: SELECT l.label, l.reason, q.question_text FROM concall_qa_labels l "
    "JOIN concall_qa q ON l.concall_id=q.concall_id AND l.seq=q.seq "
    "WHERE l.symbol='SYMBOL' AND l.quarter_end='2026-09-30' "
    "AND (q.question_text LIKE '%margin%' OR q.answer_text LIKE '%margin%') "
    "ORDER BY q.seq LIMIT 20\n"
    "Q: Did SYMBOL revise its margin guidance in the last concall?\n"
    "SQL: SELECT quarter_end, category, metric, target_text, target_period, "
    "quote FROM concall_commitments WHERE symbol='SYMBOL' "
    "AND (metric LIKE '%margin%' OR target_text LIKE '%margin%' "
    "OR category LIKE '%margin%' OR quote LIKE '%margin%') "
    "ORDER BY quarter_end DESC LIMIT 20\n"
    "Q: What was the tone of SYMBOL management in the YYYY-MM-DD concall?\n"
    "SQL: SELECT t.symbol, t.quarter_end, c.sentiment, c.summary FROM "
    "concall_summary c JOIN concall_transcripts t ON t.id=c.concall_id "
    "WHERE t.symbol='SYMBOL' AND t.quarter_end='YYYY-MM-DD'\n"
    "Q: Which topics had a positive stance in the SYMBOL Q2 FY27 concall?\n"
    "SQL: SELECT topic, stance, summary FROM concall_topic_stance "
    "WHERE symbol='SYMBOL' AND quarter_end='2026-09-30' "
    "AND stance='positive'\n"
    "Q: List the positive points from the SYMBOL Q2 FY27 concall.\n"
    "SQL: SELECT positives_json FROM concall_summary "
    "WHERE symbol='SYMBOL' AND quarter_end='2026-09-30'\n"
    "Q: List the negative points from the SYMBOL Q2 FY27 concall.\n"
    "SQL: SELECT negatives_json FROM concall_summary "
    "WHERE symbol='SYMBOL' AND quarter_end='2026-09-30'\n"
    "Q: List the risks from the SYMBOL Q2 FY27 concall.\n"
    "SQL: SELECT risks_json FROM concall_summary "
    "WHERE symbol='SYMBOL' AND quarter_end='2026-09-30'\n"
    "Q: Does the SYMBOL Q2 FY27 concall discuss cloud?\n"
    "SQL: SELECT t.symbol, t.quarter_end, substr(s.text,1,200) AS snippet "
    "FROM concall_segments s JOIN concall_transcripts t "
    "ON t.id=s.concall_id WHERE t.symbol='SYMBOL' "
    "AND t.quarter_end='2026-09-30' AND s.text LIKE '%cloud%' "
    "ORDER BY s.seq LIMIT 20\n"
    "Q: Did SYMBOL mention 5G in the latest concall?\n"
    "SQL: SELECT t.symbol, t.quarter_end, substr(s.text,1,200) AS snippet "
    "FROM concall_segments s JOIN concall_transcripts t "
    "ON t.id=s.concall_id WHERE t.symbol='SYMBOL' AND t.quarter_end="
    "(SELECT MAX(quarter_end) FROM concall_transcripts WHERE "
    "symbol='SYMBOL') AND s.text LIKE '%5G%' ORDER BY s.seq LIMIT 20\n"
    "Q: How many Q&A pairs are there in the SYMBOL Q2 FY27 concall?\n"
    "SQL: SELECT COUNT(*) AS qa_pairs FROM concall_qa q JOIN "
    "concall_transcripts t ON t.id=q.concall_id WHERE t.symbol='SYMBOL' "
    "AND t.quarter_end='2026-09-30'\n"
    "Q: Compare SYMBOL management tone between Q1 FY27 and Q2 FY27.\n"
    "SQL: SELECT t.symbol, t.quarter_end, c.sentiment, c.summary FROM "
    "concall_summary c JOIN concall_transcripts t ON t.id=c.concall_id "
    "WHERE t.symbol='SYMBOL' AND t.quarter_end IN "
    "('2026-06-30','2026-09-30') ORDER BY t.quarter_end\n"
    "Q: What did SYMBOL management say about growth outlook in the latest "
    "concall?\n"
    "SQL: SELECT t.symbol, t.quarter_end, q.question_text, "
    "substr(q.answer_text,1,300) AS answer FROM concall_qa q JOIN "
    "concall_transcripts t ON t.id=q.concall_id WHERE t.symbol='SYMBOL' "
    "AND t.quarter_end=(SELECT MAX(quarter_end) FROM "
    "concall_transcripts WHERE symbol='SYMBOL') AND (q.question_text LIKE "
    "'%growth%' OR q.answer_text LIKE '%growth%') ORDER BY q.seq LIMIT 20\n"
    "Note: SYMBOL is a placeholder for the requested ticker.\n"
    "Q: What is the target price for SYMBOL?\n"
    "SQL: null (not available: no target price in the database)"
)

SQL_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": ["string", "null"]},
        "reason": {"type": "string"},
    },
    "required": ["sql", "reason"],
}

SUMMARY_SYSTEM = (
    "You answer the user's question using only the SQL result rows provided.\n"
    "If there are no rows, say there is no data. If rows exist, always answer "
    "from them; never say there is no data.\n"
    "If the question asks 'does/did ... discuss/mention ...' and rows exist, "
    "answer 'Yes' and quote one returned snippet. Never answer 'No' when rows "
    "exist. Never say 'does not discuss', 'did not mention', 'no snippets', "
    "or 'not found' when rows exist.\n"
    "For 'what did X say about Y' questions, summarise the returned text in "
    "your own words. Do not return only a raw fragment.\n"
    "Use INR crore only for columns ending in _cr (revenue_cr, pat_cr, and so "
    "on). PE, PB, EV/EBITDA and ROCE are plain ratios, not crore. ROE and "
    "margin are percentages. Rank and score are plain numbers.\n"
    "Keep the answer to 1 to 4 simple sentences. Do not guess beyond the rows.\n"
    "Always produce a non-empty answer when rows exist. Never return an "
    "empty string or 'No answer.' when rows are provided.\n"
)

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}

DANGEROUS = {
    "insert", "update", "delete", "drop", "alter", "create", "attach",
    "detach", "pragma", "vacuum", "replace",
}
STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "what", "did", "does", "was",
    "were", "are", "is", "about", "from", "have", "has", "had", "they", "them",
    "their", "there", "say", "said", "tell", "told", "any", "can", "could", "will",
    "would", "should", "how", "why", "when", "where", "which", "who", "you", "your",
    "many", "much", "give", "show", "list", "please", "table", "rows", "row",
    "in", "on", "at", "to", "of", "a", "an", "or", "be", "by", "as", "it", "its",
    "we", "our", "us", "do", "not", "no", "but", "if", "so", "than", "then",
    "db", "database", "data",
}
MAX_GUIDE_CHARS = 4000
MAX_SCHEMA_CHARS = 15000
META_PHRASES = (
    "what tables", "list tables", "show tables", "all tables",
    "tables do you", "tables you have", "tables available",
    "available tables", "what data", "access to", "what all",
)


def _is_meta_question(question: str) -> bool:
    low = (question or "").lower()
    return any(phrase in low for phrase in META_PHRASES)


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS db_query_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question TEXT NOT NULL,
            sql TEXT,
            row_count INTEGER NOT NULL DEFAULT 0,
            answer TEXT,
            model TEXT NOT NULL,
            asked_at TEXT NOT NULL,
            error TEXT
        );
        """
    )
    db.commit()


def _table_names(db: sqlite3.Connection) -> list[str]:
    return [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()]


def _columns(db: sqlite3.Connection, name: str) -> list[str]:
    return [row[1] for row in db.execute(f'PRAGMA table_info("{name}")').fetchall()]


# Short metric words are real column names, so keep them when picking tables.
SHORT_TOKENS = {"pe", "pb"}

# Words that ask for a stock name in the answer.
NAME_WORDS = ("which", "who", "top ", "best", "worst", "list", "highest",
              "lowest")


def _wants_stock_name(question: str) -> bool:
    """True when the question asks which stock, so the answer needs a name."""
    low = (question or "").lower()
    return any(word in low for word in NAME_WORDS)


def _retry_for_name(question: str, context: str, model: str,
                    ollama_host: str, database: str,
                    known_tables: set[str], sql: str) -> tuple | None:
    """Ask again when the SQL returns numbers but no stock name."""
    user_prompt = (
        "QUESTION:\n" + question + "\n\nDATA DICTIONARY:\n" + context
        + "\n\nPREVIOUS SQL:\n" + sql
        + "\nERROR:\nThe question asks which stock, so the SELECT must also "
        "return the stock name column symbol.\n"
        "Write a corrected SELECT query."
    )
    try:
        llm = _chat_json(SQL_SYSTEM, user_prompt, SQL_SCHEMA, model,
                         ollama_host)
    except Exception:
        return None
    candidate = llm.get("sql") if isinstance(llm, dict) else None
    if not isinstance(candidate, str):
        return None
    new_sql, new_error = _validate_sql(candidate, known_tables)
    if new_error or not new_sql:
        return None
    try:
        new_columns, new_rows, new_truncated = _execute(database, new_sql)
    except Exception:
        return None
    if not new_rows:
        return None
    if "symbol" not in [name.lower() for name in new_columns]:
        return None
    return new_sql, new_columns, new_rows, new_truncated


def _tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if (len(word) > 2 or word in SHORT_TOKENS) and word not in STOP_WORDS:
            tokens.append(word)
    return tokens


def _manifest_grains() -> dict[str, str]:
    path = ROOT / "docs" / "data-manifest.json"
    if not path.exists():
        return {}
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    grains: dict[str, str] = {}
    for item in manifest.get("tables", []):
        table = item.get("table")
        grain = item.get("grain")
        if isinstance(table, str) and isinstance(grain, str):
            grains[table] = grain
    return grains


def _build_context(db: sqlite3.Connection, question: str,
                   max_tables: int = 10) -> tuple[str, list[str]]:
    """Pick the guide lines and tables that match the question keywords."""
    tokens = _tokens(question)
    distinct = list(dict.fromkeys(tokens))
    guide_lines: list[tuple[int, str]] = []
    if GUIDE_PATH.exists():
        for line in GUIDE_PATH.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if len(text) < 20:
                continue
            low = text.lower()
            score = sum(2 for token in distinct if token in low)
            if score > 0:
                guide_lines.append((score, text))
    guide_lines.sort(key=lambda item: -item[0])
    chosen_guide: list[str] = []
    used = 0
    for _, text in guide_lines:
        piece = text[:600]
        if used + len(piece) > MAX_GUIDE_CHARS and chosen_guide:
            break
        chosen_guide.append(piece)
        used += len(piece) + 1

    grains = _manifest_grains()
    table_lines: list[tuple[int, str]] = []
    for name in _table_names(db):
        columns = _columns(db, name)
        name_text = name.replace("_", " ").lower()
        grain_text = grains.get(name, "").lower()
        columns_text = " ".join(columns).lower()
        score = 3 * sum(1 for token in distinct if token in name_text)
        score += sum(1 for token in distinct if token in grain_text)
        score += sum(1 for token in distinct if token in columns_text)
        table_lines.append((score, f"{name}: {', '.join(columns)}  # {grains.get(name, '')}"))
    table_lines.sort(key=lambda item: (-item[0], item[1]))
    chosen_tables: list[str] = []
    table_names: list[str] = []
    used = 0
    for score, line in table_lines:
        piece = line[:700]
        if used + len(piece) > MAX_SCHEMA_CHARS and chosen_tables:
            break
        chosen_tables.append(piece)
        table_names.append(piece.split(":", 1)[0])
        used += len(piece) + 1
        if len(chosen_tables) >= max_tables:
            break
    if not chosen_tables:
        for name in _table_names(db):
            chosen_tables.append(f"{name}: {', '.join(_columns(db, name))}")
            table_names.append(name)
    context = (
        "GUIDE EXCERPTS:\n" + ("\n".join(chosen_guide) or "(none)")
        + "\n\nTABLES AND COLUMNS (SQLite):\n" + ("\n".join(chosen_tables) or "(none)")
    )
    return context, table_names


def _repair_sql(text: str) -> str:
    # Fix common column mistakes made by the model.
    low = text.lower()
    text = re.sub(r"\bs\.symbol\b", "t.symbol", text, flags=re.I)
    text = re.sub(r"\bs\.quarter_end\b", "t.quarter_end", text, flags=re.I)
    # SQLite uses eps_basic, not eps.
    text = re.sub(r"\beps\b", "eps_basic", text, flags=re.I)
    # SQLite has no DATE_ADD / INTERVAL; rewrite to date().
    text = re.sub(
        r"DATE_ADD\s*\(\s*([^,]+?)\s*,\s*INTERVAL\s+(\d+)\s+QUARTER\s*\)",
        lambda m: "date(" + m.group(1).strip() + ", '+"
        + str(int(m.group(2)) * 3) + " months')",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"DATE_ADD\s*\(\s*([^,]+?)\s*,\s*INTERVAL\s+(\d+)\s+MONTH\s*\)",
        lambda m: "date(" + m.group(1).strip() + ", '+"
        + m.group(2) + " months')",
        text,
        flags=re.I,
    )
    # concall_qa has no symbol/quarter_end: use the labels table when present.
    if "concall_qa_labels" in low:
        # Normalize an alias mismatch where labels were aliased as c.
        if re.search(r"concall_qa_labels\s+(?:as\s+)?c\b", low):
            text = re.sub(r"concall_qa_labels\s+(?:as\s+)?c\b",
                          "concall_qa_labels l", text, flags=re.I)
            text = re.sub(r"\bc\.", "l.", text, flags=re.I)
        text = re.sub(r"\bc\.symbol\b", "l.symbol", text, flags=re.I)
        text = re.sub(r"\bc\.quarter_end\b", "l.quarter_end", text, flags=re.I)
    # concall_transcripts has transcript_text, not text.
    if re.search(r"concall_transcripts\s+(?:as\s+)?c\b", low):
        text = re.sub(r"\bc\.text\b", "c.transcript_text", text, flags=re.I)
    # Remove an invalid subquery on concall_segments.quarter_end.
    text = re.sub(
        r"t\.quarter_end=\(SELECT\s+quarter_end\s+FROM\s+concall_segments\s+s\s+"
        r"WHERE\s+s\.concall_id=t\.id[^)]*\)",
        "t.quarter_end=(SELECT MAX(quarter_end) FROM concall_transcripts "
        "WHERE symbol=t.symbol)",
        text,
        flags=re.I,
    )
    return text


def _validate_sql(sql: Any, known_tables: set[str]) -> tuple[str | None, str | None]:
    if sql is None:
        return None, "model returned no SQL"
    text = str(sql).strip()
    text = _repair_sql(text)
    if text.endswith(";"):
        text = text[:-1].strip()
    if not text:
        return None, "empty SQL"
    low = text.lower()
    if not (low.startswith("select") or low.startswith("with")):
        return None, "not a SELECT statement"
    if ";" in text:
        return None, "multiple statements are not allowed"
    for keyword in DANGEROUS:
        if re.search(r"\b" + keyword + r"\b", low):
            return None, f"blocked keyword: {keyword}"
    allowed = set(known_tables)
    if low.startswith("with"):
        for match in re.finditer(r"(?:with|,)\s*([a-z_][\w]*)\s+as\s*\(", low):
            allowed.add(match.group(1))
    for match in re.finditer(r"\b(?:from|join)\s+([a-z_][\w]*)", low):
        table = match.group(1)
        if table not in allowed:
            return None, f"unknown table: {table}"
    limit_match = re.search(r"\blimit\s+(\d+)", low)
    if not limit_match:
        text = text + " LIMIT " + str(MAX_ROWS)
    else:
        count = int(limit_match.group(1))
        if count > MAX_ROWS:
            text = re.sub(r"\blimit\s+\d+", "LIMIT " + str(MAX_ROWS), text,
                          count=1, flags=re.I)
    return text, None


def _execute(db_path: str, sql: str) -> tuple[list[str], list[list[Any]], bool]:
    uri = "file:" + str(Path(db_path).resolve()) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    counter = {"n": 0}

    def progress() -> int:
        counter["n"] += 1
        if counter["n"] > 2_000_000:
            return 1
        return 0

    conn.set_progress_handler(progress, 1000)
    conn.execute("PRAGMA query_only=ON")
    try:
        cursor = conn.execute(sql)
        columns = [desc[0] for desc in cursor.description]
        fetched = cursor.fetchmany(MAX_ROWS + 1)
        truncated = len(fetched) > MAX_ROWS
        rows = [list(row) for row in fetched[:MAX_ROWS]]
        return columns, rows, truncated
    finally:
        conn.close()


def _format_rows(columns: list[str], rows: list[list[Any]]) -> str:
    lines = [" | ".join(columns)]
    for row in rows:
        cells = ["" if value is None else str(value)[:100] for value in row]
        lines.append(" | ".join(cells))
    return "\n".join(lines)


SOURCE_URL_COLUMNS = ("url", "source_url")


def _sources_from_rows(columns: list[str],
                       rows: list[list[Any]]) -> list[dict[str, Any]]:
    """Return source info and links from result rows that carry a URL column."""
    lowered = [name.lower() for name in columns]
    if not any(name in lowered for name in SOURCE_URL_COLUMNS):
        return []

    def pick(row: list[Any], names: tuple[str, ...]) -> str | None:
        for name in names:
            if name in lowered:
                index = lowered.index(name)
                value = row[index] if index < len(row) else None
                if value not in (None, ""):
                    return str(value).strip()
        return None

    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        url = pick(row, SOURCE_URL_COLUMNS)
        if not url or url in seen:
            continue
        seen.add(url)
        source = pick(row, ("source", "handle", "channel", "author"))
        if not source:
            host = url.split("//", 1)[-1].split("/", 1)[0].lower()
            if host.startswith("www."):
                host = host[4:]
            source = "".join(part for part in host.split(".")[:1]) or None
        title = pick(row, ("title", "summary")) or ""
        text = pick(row, ("text", "content")) or ""
        if title and len(title) > 140:
            title = title[:139].rstrip() + "…"
        if not title:
            title = text[:140].rstrip() + ("…" if len(text) > 140 else "")
            snippet = ""
        else:
            snippet = ""
            if text and text != title:
                flat = " ".join(text.split())
                snippet = flat[:180].rstrip() + ("…" if len(flat) > 180 else "")
        sources.append({
            "url": url,
            "source": source,
            "title": title or None,
            "snippet": snippet or None,
            "symbol": pick(row, ("symbol", "symbols")),
            "published_at": pick(row, ("published_at_utc", "published_at")),
        })
    return sources


def _cell_for_summary(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    return text[:120] + "..." if len(text) > 120 else text


def _text_answer(rows: list[list[Any]], columns: list[str],
                 index: int) -> str:
    """Return the long text cells as plain text, with a row label."""
    preferred = ("symbol", "quarter", "fy", "quarter_end")
    label_index = [i for i, name in enumerate(columns)
                   if name in preferred and i != index]
    if not label_index:
        label_index = [i for i in range(len(columns)) if i != index]
    pieces: list[str] = []
    for row in rows:
        value = row[index] if index < len(row) else None
        text = str(value).strip() if value is not None else ""
        if not text:
            continue
        label = " ".join(
            str(row[i]).strip() for i in label_index
            if i < len(row) and row[i] is not None
            and len(str(row[i]).strip()) <= 40
        )
        pieces.append((label + "\n" if label else "") + text)
    if not pieces:
        return ""
    joined = "\n\n".join(pieces)
    if len(pieces) == 1 or len(joined) <= MAX_TEXT_CHARS:
        return joined
    return (
        joined[:MAX_TEXT_CHARS]
        + "\n\n(First " + f"{MAX_TEXT_CHARS:,}" + " of " + f"{len(joined):,}"
        + " characters. Ask for one quarter to get the full text.)"
    )


NEWS_WORDS = ("news", "post", "tweet", "telegram", "twitter", "trendlyne")
MAX_ATTEMPTS = 4


def _is_news_question(question: str) -> bool:
    low = (question or "").lower()
    return any(word in low for word in NEWS_WORDS)


def _news_terms(question: str) -> list[str]:
    """Pick up to 3 search terms for a news question."""
    skip = set(NEWS_WORDS) | set(STOP_WORDS) | {
        "all", "any", "new", "latest", "today", "recent", "stock", "stocks",
        "company", "companies", "share", "market", "please", "give", "find",
        "there", "their", "about", "from", "tell", "information", "info",
        "update", "updates", "details", "related", "mention", "mentions",
    }
    words = re.findall(r"[A-Za-z0-9]+", question or "")
    long_terms: list[str] = []
    short_terms: list[str] = []
    for word in words:
        low = word.lower()
        if low in skip:
            continue
        if low.endswith("s") and not low.endswith("ss") and len(low) > 4:
            low = low[:-1]
        if low in skip or len(low) < 3:
            continue
        target = long_terms if len(low) >= 4 else short_terms
        if low not in target:
            target.append(low)
    terms = long_terms or short_terms
    return terms[:3]

def _news_fallback_sql(question: str):
    """Build a UNION ALL news query when the model SQL fails or returns 0 rows."""
    terms = _news_terms(question)
    if not terms:
        return None

    def clause(columns: tuple[str, ...]) -> str:
        parts_per_term = [
            "(" + " OR ".join(f"{col} LIKE ?" for col in columns) + ")"
            for _ in terms
        ]
        return "(" + " OR ".join(parts_per_term) + ")"

    trendlyne_sql = (
        "SELECT 'trendlyne' AS source, title, content AS text, "
        "published_at_utc, url FROM trendlyne_news WHERE "
        + clause(("symbols", "title", "content"))
    )
    twitter_sql = (
        "SELECT 'twitter' AS source, NULL AS title, text, published_at_utc, "
        "url FROM twitter_news WHERE " + clause(("symbols", "text"))
    )
    telegram_sql = (
        "SELECT 'telegram' AS source, NULL AS title, text, published_at_utc, "
        "url FROM telegram_news WHERE " + clause(("symbols", "text"))
    )
    sql = (
        "SELECT * FROM (" + trendlyne_sql + " UNION ALL " + twitter_sql
        + " UNION ALL " + telegram_sql + ") ORDER BY published_at_utc DESC "
        "LIMIT 15"
    )
    params = [f"%{term}%" for term in terms for _ in range(3)]
    params += [f"%{term}%" for term in terms for _ in range(2)]
    params += [f"%{term}%" for term in terms for _ in range(2)]
    if sql.count("?") != len(params):
        return None
    return sql, params

def _run_news_fallback(database: str, question: str):
    built = _news_fallback_sql(question)
    if not built:
        return None
    sql, params = built
    conn = sqlite3.connect(
        "file:" + str(Path(database).resolve()) + "?mode=ro", uri=True,
        timeout=30,
    )
    try:
        conn.execute("PRAGMA query_only=ON")
        cursor = conn.execute(sql, params)
        columns = [desc[0] for desc in cursor.description]
        fetched = cursor.fetchmany(MAX_ROWS + 1)
        rows = [list(row) for row in fetched[:MAX_ROWS]]
        return sql, columns, rows, len(fetched) > MAX_ROWS
    except Exception:  # noqa: BLE001 - fallback is best effort
        return None
    finally:
        conn.close()


def _summarize(question: str, sql: str, columns: list[str],
               rows: list[list[Any]], truncated: bool, model: str,
               ollama_host: str) -> str:
    body_lines = [" | ".join(_cell_for_summary(v) for v in row) for row in rows]
    body = "\n".join(body_lines) if body_lines else "(no rows)"
    if truncated:
        body += "\n(showing first " + str(MAX_ROWS) + " of more rows)"
    summary_user = (
        "QUESTION:\n" + question + "\n\nSQL:\n" + sql
        + "\n\nCOLUMNS: " + ", ".join(columns)
        + "\nROWS:\n" + body
    )
    try:
        summary = _chat_json(SUMMARY_SYSTEM, summary_user, SUMMARY_SCHEMA,
                             model, ollama_host)
        answer = str(summary.get("answer") or "").strip()
        # Retry once with a shorter prompt when the model returns nothing.
        if not answer and rows:
            retry_user = (
                "QUESTION:\n" + question + "\n\nROWS (" + str(len(rows)) + "):\n"
                + body[:1500] + "\n\nWrite a 1-2 sentence answer."
            )
            try:
                retry = _chat_json(SUMMARY_SYSTEM, retry_user, SUMMARY_SCHEMA,
                                   model, ollama_host)
                answer = str(retry.get("answer") or "").strip()
            except Exception:
                answer = ""
        if not answer:
            answer = "No answer."
        low_answer = answer.lower()
        negative_claim = re.search(
            r"\b(no (data|rows|results|records)|does not (discuss|mention)|"
            r"did not (discuss|mention)|no snippets|not found|no mention)\b",
            low_answer,
        )
        yes_no_question = (
            re.match(r"^\s*(does|did)\b", question, re.I)
            and re.search(r"\b(discuss|mention)\b", question, re.I)
        )
        says_no = bool(re.match(r"^\s*no\b", low_answer))
        if rows and (negative_claim or (yes_no_question and says_no)):
            preview = body_lines[0][:300] if body_lines else ""
            answer = (
                "The database returned " + str(len(rows))
                + " matching row(s). First row: " + preview
                if preview else
                "The database returned " + str(len(rows)) + " matching row(s)."
            )
        return answer
    except Exception as exc:
        return "Could not summarise the rows: " + str(exc)


def _log_query(db: sqlite3.Connection, question: str, sql: str | None,
               row_count: int, answer: str | None, model: str,
               error: str | None) -> None:
    db.execute(
        "INSERT INTO db_query_log (question, sql, row_count, answer, model, "
        "asked_at, error) VALUES (?,?,?,?,?,?,?)",
        (question, sql, row_count, answer, model, _now_utc(), error),
    )
    db.commit()


def ask_question(question: str, database: Any = DEFAULT_DATABASE,
                model: str = DEFAULT_MODEL,
                ollama_host: str = DEFAULT_OLLAMA_HOST) -> dict[str, Any]:
    """Ask one question about the database. Return a result dict.

    The ask loop saves every attempt. When SQL fails or returns no rows for a
    news question, it retries with the error as feedback and reuses past
    corrected runs as examples.
    """
    db = sqlite3.connect(str(database), timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    ask_feedback.ensure_schema(db)
    question = question.strip()
    result: dict[str, Any] = {
        "question": question, "sql": None, "row_count": 0,
        "answer": "", "error": None, "rows": [], "columns": [],
        "sources": [], "truncated": False,
    }
    run_id = ask_feedback.start_run(db, question, scope="db", model=model)
    result["loop_run_id"] = run_id
    if not question:
        result["error"] = "Question is empty."
        ask_feedback.finish_run(db, run_id, status="failed",
                                error="Question is empty.")
        db.close()
        return result
    if _is_meta_question(question):
        names = _table_names(db)
        answer = "Tables available: " + ", ".join(names) + "."
        result.update({"answer": answer, "row_count": 0})
        ask_feedback.finish_run(db, run_id, status="ok", attempts=0,
                                final_answer=answer)
        _log_query(db, question, None, 0, answer, model, None)
        db.close()
        return result

    context, matched_tables = _build_context(db, question)
    known_tables = set(_table_names(db)) | set(matched_tables)
    learned = ask_feedback.learned_examples(db, question)
    if learned:
        lines = ["LEARNED CORRECTIONS (style only; replace names and dates):"]
        for item in learned:
            lines.append("Q: " + item["question"])
            lines.append("SQL: " + item["sql"])
        context = context + "\n\n" + "\n".join(lines)

    news_question = _is_news_question(question)
    sql: str | None = None
    error: str | None = None
    first_sql: str | None = None
    first_error: str | None = None
    first_rows_info: tuple[list[str], list[list[Any]], bool] | None = None
    columns: list[str] = []
    rows: list[list[Any]] = []
    truncated = False
    attempts = 0
    previous_sql: str | None = None

    for attempt in range(MAX_ATTEMPTS):
        attempts = attempt + 1
        if attempt == 0:
            user_prompt = "QUESTION:\n" + question + "\n\nDATA DICTIONARY:\n" + context
        else:
            feedback = error or "The query returned 0 rows."
            user_prompt = (
                "QUESTION:\n" + question + "\n\nDATA DICTIONARY:\n" + context
                + "\n\nPREVIOUS SQL:\n" + (previous_sql or "")
                + "\nERROR:\n" + feedback
                + "\nWrite a corrected SELECT query."
            )
        try:
            llm = _chat_json(SQL_SYSTEM, user_prompt, SQL_SCHEMA, model,
                             ollama_host)
        except Exception as exc:
            error = str(exc)
            ask_feedback.add_step(db, run_id, attempts, "model",
                                  sql=previous_sql, error=error)
            if first_error is None:
                first_error = error
                first_sql = previous_sql
            break
        candidate = llm.get("sql")
        reason = llm.get("reason") if isinstance(llm, dict) else None
        if candidate is None:
            error = None
            sql = None
            reason_text = str(reason or "Not available from the database.")
            ask_feedback.add_step(db, run_id, attempts, "model",
                                  sql=None, error=reason_text)
            if first_error is None:
                first_error = reason_text
                first_sql = None
            if news_question:
                # A news question should not stop at not available.
                previous_sql = None
                error = ("The question is a news question. Search all three "
                         "news tables: trendlyne_news, twitter_news, and "
                         "telegram_news with UNION ALL and LIKE on symbols "
                         "and text. Put ORDER BY after the UNION ALL.")
                continue
            result["answer"] = reason_text
            break
        previous_sql = candidate if isinstance(candidate, str) else None
        valid_sql, valid_error = _validate_sql(candidate, known_tables)
        if valid_error:
            error = valid_error
            ask_feedback.add_step(db, run_id, attempts, "model",
                                  sql=previous_sql, error=error)
            if first_error is None:
                first_error = error
                first_sql = previous_sql
            continue
        try:
            columns, rows, truncated = _execute(str(database), valid_sql)
        except Exception as exc:
            error = str(exc)
            ask_feedback.add_step(db, run_id, attempts, "model",
                                  sql=valid_sql, error=error)
            if first_error is None:
                first_error = error
                first_sql = valid_sql
            continue
        sql = valid_sql
        if first_sql is None:
            first_sql = sql
        if first_rows_info is None:
            first_rows_info = (columns, rows, truncated)
        if rows:
            error = None
            ask_feedback.add_step(db, run_id, attempts, "model", sql=sql,
                                  row_count=len(rows))
            break
        # 0 rows: retry news questions with a text-search hint.
        if news_question and attempt < MAX_ATTEMPTS - 1:
            error = (
                "The query returned 0 rows for a news question. Search all "
                "three tables: trendlyne_news (title/content/symbols), "
                "twitter_news (text/symbols), and telegram_news "
                "(text/symbols), joined with UNION ALL, using LIKE on the "
                "company name or topic. Put ORDER BY after the UNION ALL. "
                "Do not filter only symbols."
            )
            ask_feedback.add_step(db, run_id, attempts, "model", sql=sql,
                                  row_count=0, error="0 rows")
            continue
        error = None
        ask_feedback.add_step(db, run_id, attempt + 1, "model", sql=sql,
                              row_count=0)
        break

    # Local fallback: run the UNION ALL news search directly if still empty.
    if news_question and not rows:
        fallback = _run_news_fallback(str(database), question)
        if fallback:
            attempts += 1
            fb_sql, fb_columns, fb_rows, fb_truncated = fallback
            ask_feedback.add_step(db, run_id, attempts, "fallback",
                                  sql=fb_sql, row_count=len(fb_rows),
                                  error=None if fb_rows else "0 rows")
            if fb_rows:
                sql = fb_sql
                columns, rows, truncated = fb_columns, fb_rows, fb_truncated
                error = None

    if error and not rows:
        low_error = (error or "").lower()
        not_available = ("no such column" in low_error
                         or "no such table" in low_error
                         or "syntax error" in low_error)
        if not_available:
            reason = "Not available from the database."
            result.update({"sql": None, "answer": reason, "error": None})
            ask_feedback.finish_run(
                db, run_id, status="failed", attempts=attempts,
                first_sql=first_sql, first_error=first_error,
                first_answer="Error: " + first_error if first_error else None,
                final_answer=reason, corrected=0, error=first_error,
            )
            _log_query(db, question, None, 0, reason, model, None)
            db.close()
            return result
        result.update({"sql": sql or first_sql, "error": error})
        ask_feedback.finish_run(
            db, run_id, status="failed", attempts=attempts,
            first_sql=first_sql, first_error=first_error,
            first_answer=("Error: " + first_error) if first_error else None,
            final_sql=sql or first_sql, final_answer=None, corrected=0,
            error=error,
        )
        _log_query(db, question, sql or first_sql, 0, None, model, error)
        db.close()
        return result

    if sql is None:
        reason = result.get("answer") or "No SQL was produced for this question."
        result.update({"answer": reason})
        ask_feedback.finish_run(
            db, run_id, status="ok", attempts=attempts,
            first_sql=first_sql, first_error=first_error,
            first_answer=reason, final_answer=reason, corrected=0,
        )
        _log_query(db, question, None, 0, reason, model, None)
        db.close()
        return result

    if (rows and _wants_stock_name(question)
            and not any(name in TEXT_COLUMNS for name in columns)
            and "symbol" not in [name.lower() for name in columns]):
        retried = _retry_for_name(question, context, model, ollama_host,
                                  str(database), known_tables, sql)
        if retried:
            sql, columns, rows, truncated = retried
            if first_sql == sql:
                pass
            error = None

    text_index = next(
        (i for i, name in enumerate(columns) if name in TEXT_COLUMNS), None
    )
    if text_index is not None and rows:
        text_answer = _text_answer(rows, columns, text_index)
        if text_answer:
            corrected = bool(attempts > 1 or (first_sql and first_sql != sql))
            ask_feedback.finish_run(
                db, run_id, status="corrected" if corrected else "ok",
                attempts=attempts, first_sql=first_sql,
                first_error=first_error,
                first_answer=("Error: " + first_error) if first_error else None,
                final_sql=sql, final_answer=text_answer[:2000],
                corrected=corrected, error=None,
            )
            _log_query(db, question, sql, len(rows), text_answer[:2000], model,
                       None)
            db.close()
            result.update({
                "sql": sql, "row_count": len(rows), "answer": text_answer,
                "rows": rows, "columns": columns, "truncated": truncated,
                "sources": _sources_from_rows(columns, rows),
                "text_result": True, "attempts": attempts,
                "corrected": corrected,
            })
            return result

    if rows:
        answer = _summarize(question, sql, columns, rows, truncated, model,
                            ollama_host)
        corrected = bool(attempts > 1 or (first_sql and first_sql != sql))
        first_answer: str | None = None
        if first_error:
            first_answer = "Error: " + first_error
        elif first_rows_info is not None and first_rows_info[1]:
            f_cols, f_rows, f_trunc = first_rows_info
            if f_rows == rows and f_cols == columns:
                first_answer = answer
                corrected = False
            else:
                first_answer = _summarize(question, first_sql or sql, f_cols,
                                          f_rows, f_trunc, model, ollama_host)
        elif first_rows_info is not None:
            first_answer = "There is no data."
        ask_feedback.finish_run(
            db, run_id, status="corrected" if corrected else "ok",
            attempts=attempts, first_sql=first_sql, first_error=first_error,
            first_answer=first_answer, final_sql=sql, final_answer=answer,
            corrected=corrected, error=None,
        )
    else:
        answer = "There is no data."
        corrected = bool(attempts > 1 or (first_sql and first_sql != sql))
        first_answer = ("Error: " + first_error) if first_error else answer
        ask_feedback.finish_run(
            db, run_id, status="corrected" if corrected and answer != first_answer else "no_data",
            attempts=attempts, first_sql=first_sql, first_error=first_error,
            first_answer=first_answer, final_sql=sql, final_answer=answer,
            corrected=corrected and answer != first_answer, error=None,
        )

    result.update({
        "sql": sql, "row_count": len(rows), "answer": answer,
        "rows": rows, "columns": columns, "truncated": truncated,
        "sources": _sources_from_rows(columns, rows),
        "attempts": attempts,
        "corrected": bool(corrected),
    })
    _log_query(db, question, sql, len(rows), answer, model, None)
    db.commit()
    db.close()
    return result


def cmd_query(args: argparse.Namespace) -> int:
    try:
        result = ask_question(
            args.question, database=args.database, model=args.model,
            ollama_host=args.ollama_host,
        )
    except Exception as error:  # noqa: BLE001 - report to user
        print(f"Error: {error}")
        return 1
    question = result["question"]
    if result.get("error") and result.get("sql") is None and not result.get("answer"):
        print(f"Q: {question}")
        print(f"Error: {result['error']}")
        return 1
    if result.get("error"):
        print(f"Q: {question}")
        print(f"Error: {result['error']}")
        if result.get("sql"):
            print(f"SQL: {result['sql']}")
        return 1
    sql = result.get("sql")
    if sql is None:
        print(f"Q: {question}")
        print(f"A: {result.get('answer')}")
        return 0
    print(f"Q: {question}")
    print(f"SQL: {sql}")
    rows = result.get("rows") or []
    columns = result.get("columns") or []
    if args.show_rows or (len(rows) <= 5
                          and not result.get("text_result")):
        print("ROWS:")
        print(_format_rows(columns, rows))
        if result.get("truncated"):
            print("(showing first " + str(MAX_ROWS) + " of more rows)")
    print(f"A: {result.get('answer')}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question about the database.")
    sub = parser.add_subparsers(dest="command", required=True)
    query = sub.add_parser("query", help="ask one question")
    query.add_argument("--question", required=True)
    query.add_argument("--database", default=DEFAULT_DATABASE)
    query.add_argument("--model", default=DEFAULT_MODEL)
    query.add_argument("--ollama-host", default=DEFAULT_OLLAMA_HOST)
    query.add_argument("--show-rows", action="store_true",
                       help="always print the result rows")
    query.set_defaults(func=cmd_query)
    args = parser.parse_args()
    try:
        return args.func(args)
    except (urllib.error.URLError, ConnectionError) as exc:
        print(f"Could not reach Ollama: {exc}")
        print("Start it with: ollama serve (macOS: brew services start ollama)")
        print("Setup and checks: docs/local-llm-setup.md")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
