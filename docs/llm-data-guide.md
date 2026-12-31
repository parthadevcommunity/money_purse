# Where an LLM gets stock data

Use this file when a user asks a question about a stock or the market.
Do not guess values. Read them from the sources below. If a value is
missing, say it is missing.

## Fast paths

1. **One stock, any question:** run `python3 research.py SYMBOL`.
   Add `--json` for JSON. It works without the app.
   You can also call `GET http://127.0.0.1:8790/api/context?symbol=SYMBOL`
   when the local app is running (`python3 nse_search_app.py`).
2. **Any table or date range:** read `docs/data-manifest.json`.
3. **SQL:** open `nse_stock_prices.sqlite3` read-only. The latest price
   date is 2026-12-24. Use `SELECT MAX(snapshot_date)` instead of a fixed
   date.
4. **Fuzzy symbol or typo:** `research.py` resolves it, or call
   `GET /api/search?q=conslt` (known names and tickers) or
   `GET /api/news?q=...`.

## Request to data map

| User asks | Where to get it |
|---|---|
| "Tell me about TCS" / "Is X good" / stock summary | `python3 research.py TCS` or `/api/context?symbol=TCS`. It has identity, price, momentum (V1 and V2), growth, value and news. |
| Price, 1d/1w/1m/1y change, SMA, 52-week high/low, trend | Brief `price` part. Raw data: `daily_prices` (symbol, trade_date, open, high, low, close, volume). Latest row view: `v_latest_price`. |
| Momentum rank, momentum score, status | `momentum_rank_history` with `model` = `V1` or `V2`, latest `snapshot_date`, `rank`, `score`, `momentum_status`, `metrics_json`. View: `v_latest_rank`. V1 starts 2026-08-12; V2 starts 2024-01-01. |
| Top momentum stocks today | `momentum_rank_history` latest snapshot, order by `rank` (model V2 is the main one). |
| Growth score, ROE, ROCE, debt/equity, revenue/PAT growth | `growth_scores` latest `snapshot_date` for the symbol. Brief `growth` part. |
| Value rank and value score | Brief `value` part, or `docs/value-ranks/index.json` and `docs/value-ranks/YYYY-MM-DD.json`. Table: `value_factor_scores` (only `VERIFIED` rows). |
| Value metrics: PE, PB, EV/EBITDA, FCF yield, ROE, ROCE, debt/equity | `value_metric_snapshots` latest `snapshot_date` for the symbol. Also in `value_factor_scores.metrics_json`. |
| Company financials from NSE filings: income, EBITDA, debt, cash, equity, shares | `value_financials` (INR crore, one row per symbol per filing, `source_url`, `raw_json` for sources and missing reasons). `shares`, `market_cap`, `enterprise_value` are not in this table. |
| Profit and loss, balance sheet, cash flow, ratios, shareholding from Screener.in | `screener_metrics` (one row per symbol, statement, period, metric, value). Statements: `quarterly`, `profit_loss`, `balance_sheet`, `cash_flow`, `ratios`, `shareholding`. Fetch: `python3 -m market_analytics.tools.screener_financials fetch --symbol TCS`. |
| Raw filing or where a number came from | `value_financials.source_url`, `value_rendered_filing_imports`, `value_metric_input_inventory`. |
| Recent news for a stock | Brief `news.items` (last 30 days, 10 items; each item now includes `symbols` tags). Raw: `trendlyne_news`, `twitter_news`, `telegram_news` with `symbols` filter. API: `/api/news?symbol=TCS`, `/api/twitter?symbol=TCS`, `/api/telegram?symbol=TCS`. The `symbols` column holds comma-separated tickers; select it to return or filter tags. |
| News with `great` or `worst` tags | `news_alerts` (`severity`, `score`, `impact`, `symbol`, `title`, `url`). API: add `tagged=1`. The rule is in `market_analytics/tools/news_alerts.py`. |
| Daily news score for a symbol | `news_signals` (positive/negative counts, net score). |
| News on a date or matching a word | `/api/news?q=...&date=24 Dec 2026`, `/api/twitter?q=...&date=...`, `/api/telegram?...`. Date lists: `/api/news/dates`, `/api/twitter/dates`, `/api/telegram/dates`. |
| Concall (earnings call) transcripts for a stock | `python3 -m market_analytics.tools.concalls show --symbol TCS`; brief `concalls` part; API `/api/concall?symbol=TCS`. Search text: `python3 -m market_analytics.tools.concalls search "capex" --symbol TCS` or `/api/concall/search?q=capex&symbol=TCS`. Table: `concall_transcripts` (full text in `transcript_text`) and `concall_search` (FTS index). Raw PDFs in `data/raw/concalls/<SYMBOL>/`. |
| Concall speaker turns and analyst Q&A | `concall_segments` (one row per speaker turn: `concall_id`, `seq`, `section`, `speaker`, `role` = management/analyst/moderator, `text`) and `concall_qa` (one row per analyst question + management answer: `question_speaker`, `question_firm`, `question_text`, `answer_speakers`, `answer_text`). Q&A covers earnings-call sections only; media-call turns stay in `concall_segments` with `section='media'`. Parse or re-parse: `python3 -m market_analytics.tools.concall_parser parse --symbols TCS RELIANCE INFY --apply`. Read: `concall_parser turns --symbol TCS`; `concall_parser qa --symbol TCS`. |
| Quarterly results: revenue, EBITDA, EBITDA margin, PAT, EPS, debt, cash, equity, cash flow | `quarterly_results` (one row per symbol and quarter end, INR crore, Consolidated preferred, `source_url`, `raw_json.missing` for gaps). Use it to check if management met a goal from a concall. Read: `python3 -m market_analytics.tools.quarterly_results show --symbol TCS`. Fetch or refresh: `python3 -m market_analytics.tools.quarterly_results run --symbols TCS RELIANCE INFY --quarters 8 --apply`. |
| "Did management answer this question?" | `concall_qa_labels` (`concall_id`, `seq`, `label` = `answered` / `partial` / `not_answered`, `reason`, `quote` where `quote_found=1`). Join `concall_qa` on `concall_id, seq` for the question and answer text. Label new pairs: `python3 -m market_analytics.tools.concall_ai qa --symbol TCS --quarter 2026-09-30 --apply`. |
| "Did management reach their goal?" / management goals | `concall_commitments` (`quarter_end`, `category`, `metric`, `target_text`, `target_value`, `target_unit`, `target_period`, `direction`, `quote`). Compare with `quarterly_results` for the later quarters. Commitments are extracted by an LLM, not checked automatically yet. Extract: `concall_ai extract --symbol TCS --quarter 2026-09-30 --apply`. |
| "Is management changing decisions across quarters?" | `concall_topic_stance` (one row per call and `topic` with `stance` = positive/negative/neutral, `summary`, `quote`, `evidence_count`). Read the same topic across `quarter_end` values. |
| Concall good or bad sentiment | `concall_summary` (one row per call: `sentiment`, `summary`, `positives_json`, `negatives_json`, `risks_json`, `quote`). Read the `quote` and source turns before trusting it. |
| Tone / sentiment of management in a concall | `concall_summary` joined to `concall_transcripts` on `concall_id`. Filter by `symbol` and `quarter_end`. Columns: `sentiment`, `summary`, `positives_json`, `negatives_json`, `risks_json`. |
| What did X say about Y / did X mention Y | Use `concall_ai ask --symbol X --question "..."` for a checked answer. For SQL, search `concall_segments` (`text`, `speaker`, `role`, `section`) and `concall_qa` (`question_text`, `answer_text`) joined to `concall_transcripts` on `concall_id`. Filter text with `LIKE '%topic%'`. Do not invent tables or columns. |
| Topic stance across quarters | `concall_topic_stance` (`topic`, `stance`, `summary`, `quote`, `quarter_end`). Filter by `symbol` and `topic LIKE '%topic%'`. |
| Ask a free-form question about one call, for example "what did they say about margins?" | `python3 -m market_analytics.tools.concall_ai ask --symbol TCS --quarter 2026-09-30 --question "..."`. It finds the matching Q&A pairs and management turns, asks the local model, and prints the answer with checked quotes (`[QA 9]`, `[TURN 12]`). Answers are saved in `concall_ask_log`. Leave out `--quarter` to search all quarters of that symbol. |
| Ask any question about the database, for example "how many concall transcripts do we have?" | `python3 -m market_analytics.tools.db_ask query --question "..."`. It reads this guide and the table schema, writes one read-only SELECT query, runs it, and prints the SQL, the rows, and a short answer. Answers are saved in `db_query_log`. Add `--show-rows` to always print rows. |
| Sector, company name, symbol lookup | `nse_search_index` (`symbol`, `company`, `sector`, `aliases`) or the brief `identity` part. |
| Swing backtest result | `docs/swing-backtest.json` or `GET /api/backtest`. It is V2 only, 2024-01-01 to 2026-12-24. |
| Forward returns after a rank | `rank_forward_outcomes` (starts 2026-08-12). |
| Missing data or quality | `data_quality` table, `stock_data_issues` (pending issues by symbol), and the `missing` / `stale` lists in the brief. |
| Database health, size, row counts, empty tables | `GET /api/system` or `python3 scripts/db_maintenance.py --report`. |
| Value promotion rule | `docs/value-promotion-rule.md`. |

## Screener.in data notes

- Table: `screener_metrics` (`symbol`, `statement`, `period`, `metric`, `value`, `unit`).
- `statement` is one of `quarterly`, `profit_loss`, `balance_sheet`, `cash_flow`, `ratios`, `shareholding`.
- `period` looks like `Mar 2026`, `Sep 2026`, `TTM`, or `Dec 2025`. It is text, not a date.
- `metric` is the row label from Screener.in, for example `Sales +`, `Net Profit +`, `OPM %`.
- `value` is a number in INR crore for money rows. Shareholding rows use percent in `value` and `unit='%'`.

## Useful SQL

```sql
-- Latest momentum rank for one symbol
SELECT rank, score, momentum_status, snapshot_date
FROM momentum_rank_history
WHERE model='V2' AND symbol='SYMBOL'
  AND snapshot_date=(SELECT MAX(snapshot_date) FROM momentum_rank_history)
ORDER BY snapshot_date DESC LIMIT 1;

-- Latest value metrics for one symbol
SELECT snapshot_date, pe, pb, ev_ebitda, fcf_yield, roe, roce, debt_equity
FROM value_metric_snapshots
WHERE symbol='SYMBOL'
ORDER BY snapshot_date DESC LIMIT 1;

-- News with a great/worst tag for one symbol
SELECT symbol, severity, score, impact, title, published_at_utc
FROM news_alerts
WHERE symbol='SYMBOL'
ORDER BY published_at_utc DESC LIMIT 10;

-- Quarterly numbers next to the concall of the same quarter (goal check)
SELECT q.symbol, q.quarter_end, q.revenue_cr, q.ebitda_cr, q.ebitda_margin_pct,
       q.pat_cr, q.eps_basic,
       (SELECT COUNT(*) FROM concall_qa a
        JOIN concall_transcripts t ON t.id = a.concall_id
        WHERE t.symbol = q.symbol AND t.quarter_end = q.quarter_end) AS qa_count
FROM quarterly_results q
WHERE q.symbol='SYMBOL'
ORDER BY q.quarter_end DESC;

-- Concall goals and later quarterly numbers for one symbol
SELECT c.quarter_end AS said_on, c.category, c.metric, c.target_text,
       c.target_period, c.quote,
       r.quarter_end AS result_quarter, r.revenue_cr, r.ebitda_margin_pct, r.pat_cr
FROM concall_commitments c
LEFT JOIN quarterly_results r
  ON r.symbol = c.symbol AND r.quarter_end >= c.quarter_end
WHERE c.symbol='SYMBOL'
ORDER BY c.quarter_end, r.quarter_end DESC;

-- Q&A label counts per call
SELECT t.symbol, t.quarter_end, l.label, COUNT(*) AS n
FROM concall_qa_labels l
JOIN concall_transcripts t ON t.id = l.concall_id
GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;

-- What did management say about a topic (concall text search)
SELECT t.symbol, t.quarter_end, s.speaker, s.role, s.section,
       substr(s.text, 1, 300) AS snippet
FROM concall_segments s
JOIN concall_transcripts t ON t.id = s.concall_id
WHERE t.symbol='SYMBOL' AND s.text LIKE '%topic%'
ORDER BY t.quarter_end DESC, s.seq
LIMIT 20;

-- Topic stance for one symbol across quarters
SELECT quarter_end, topic, stance, summary
FROM concall_topic_stance
WHERE symbol='SYMBOL' AND topic LIKE '%margin%'
ORDER BY quarter_end;

-- Tone / sentiment of management for one symbol and quarter
SELECT t.symbol, t.quarter_end, c.sentiment, c.summary,
       c.positives_json, c.negatives_json
FROM concall_summary c
JOIN concall_transcripts t ON t.id = c.concall_id
WHERE t.symbol='SYMBOL' AND t.quarter_end='YYYY-MM-DD';

-- Screener P&L metric for one symbol and period
SELECT metric, value
FROM screener_metrics
WHERE symbol='SYMBOL' AND statement='profit_loss' AND period='Mar 2026'
ORDER BY metric;
```

## Read-only views

- `v_latest_price` (symbol, latest_date, close, volume)
- `v_latest_rank` (snapshot_date, model, symbol, rank, score, momentum_status, close)
- `v_symbol_news` (source, post_id, title, summary, url, published_at_utc, symbol)
- `v_data_quality`

## Concall RAG tables and commands

- `index_constituents`: dated index list rows. Current Nifty 500 snapshot: 500 rows (2026-12-30).
- `concall_chunks`: transcript chunks with metadata and an embedding BLOB.
- `concall_chunk_fts`: FTS5 keyword index over chunks.
- `concall_embedding_runs`: chunk and embedding build log.
- `concall_rag_queries`: asked questions with retrieved hits and answer.
- Vector index: local ChromaDB under `data/rag/chroma` (rebuildable).
- Embedding model: local Ollama `nomic-embed-text` (768 dims). No API key.
- Build chunks and vectors: `python3 -m market_analytics.tools.concall_rag build --apply`.
- Search chunks: `python3 -m market_analytics.tools.concall_rag search "demand" --symbol TCS`.
- Ask with sources: `python3 -m market_analytics.tools.concall_rag ask "What did TCS say about demand?" --symbol TCS`.
- Web API: `/api/ask?q=...&scope=rag&symbol=TCS`.
- The RAG index currently covers the existing 43 transcripts (13 symbols, 8 quarters).
  Full Nifty 500 concall loading is a later phase.

## Limits to tell the user

- Prices end on 2026-12-24. Data is not live.
- V1 momentum history starts 2026-08-12. V2 starts 2024-01-01.
- `rank_forward_outcomes` starts 2026-08-12, so long backtest benchmarks are partial.
- 285 Value symbols have no NSE filing. Some `value_financials` values are NULL:
  `previous_ttm_net_income` is NULL in all rows, `avg_equity` is often NULL.
- Trendlyne `content` is a copy of the title, not the full article body.
- 5 tables are empty: `momentum_scan_results`, `telegram_news`,
  `value_taxonomy_registry`, `value_upstox_checks`, `value_xbrl_fact_staging`.
- Money is in INR crore in `value_financials`. Store and show times in IST;
  the database stores UTC.
- Concall transcripts exist only for TCS, RELIANCE, and INFY now (last 8 quarters each, from NSE filings). YouTube fallback was blocked by YouTube IP limits.
- `quarterly_results` exists only for TCS, RELIANCE, and INFY now (last 8 quarters, 2024-12-31 to 2026-09-30, from NSE XBRL). Q1 and Q3 filings carry only the P&L, so `total_debt_cr`, `cash_cr`, `equity_cr`, `ocf_ytd_cr` and `capex_ytd_cr` are NULL for those quarters (12 of 24 rows filled); the reason is in `raw_json.missing`. `ebitda_cr` is `pbt + finance_cost + depreciation - other_income`. OCF and capex are year-to-date, not quarter-only.
- LLM labels exist only for TCS Q2 FY27 (2026-09-30) now: 28 Q&A labels, 16 commitments, 5 topics, 1 summary. The model is local `qwen3:8b` through Ollama (`brew services start ollama`). Setup: see `docs/local-llm-setup.md`. Labels are model output, not checked facts. A quote is stored only when it is found word for word in the source (`quote_found=1`). There is no automatic "goal met / missed" verdict yet; compare `concall_commitments` with `quarterly_results` yourself.
- `concall_ai ask` searches by keywords (with a few synonyms) and sends only the top matching parts (about 9,000 characters) to the model. It is not a full semantic search. For semantic search use `concall_rag` or `/api/ask?scope=rag`. `concall_rag` uses local embeddings and keyword search, but the answer is still model output; check the source quote.
- `concall_rag` answers from the top matching chunks only. It does not yet aggregate every company in a theme question into a full universe table; it lists the best matching companies. Full Nifty 500 concall loading is not done yet.
- `db_ask` writes one SELECT query from this guide and the live schema. It runs in read-only mode and caps rows at 50. The model can still pick the wrong table or column, so read the SQL and rows before trusting the answer. It uses the local `qwen3:8b` model through Ollama (set `OLLAMA_MODEL` to change it). Setup, commands and checks: see `docs/local-llm-setup.md`.
- The database has no target price, buy/sell recommendation, stop loss, entry price, or exit price. For those, set sql to null.
- In the SQL examples, SYMBOL is a placeholder for the requested ticker. Replace it with the actual symbol.
- The keyword tag is a filter, not advice. Read the post before acting.
