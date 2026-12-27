# Project Audit and Roadmap

Date: 2026-12-26
Scope: `money_purse` local NSE research project.
This report answers each question in the request and gives a small,
ordered plan. It uses the current database, files, and tables.

## 1. What the project is now

- Price data: `daily_prices` has 4,724,680 rows for 2,685 symbols,
  from 2016-01-01 to 2026-12-24.
- Momentum: `momentum_rank_history` has 393,975 rows.
  `rank_forward_outcomes` has 1,199,037 rows.
- Growth: `growth_scores` has 39,481 rows for 2,634 symbols.
- Value: staging exists, but the production tables are empty:
  `value_financials` = 0, `value_metric_snapshots` = 0,
  `value_factor_scores` = 0.
- News: `trendlyne_news` = 3,083 rows, `twitter_news` = 214,
  `telegram_news` = 0.
- Database size: about 2.8 GB in `nse_stock_prices.sqlite3`.

## 2. What could be done better

1. **News has no body text.** All 3,083 Trendlyne rows have
   `content` = NULL. Only the title is stored. A title is not enough
   for sentiment or impact. Fetch the article body or a summary.
2. **Many date formats.** Trendlyne stores `22 Jun, 2026  3:27 PM (IST)`,
   Twitter stores `Dec 24, 2026 · 9:01 PM IST`, Telegram stores ISO.
   This makes sorting and joins fragile. Store one ISO UTC column.
3. **No link between news and stocks.** There is no `symbols` column.
   You cannot ask "what news moved TCS today".
4. ~~**The Value pipeline is not in production.**~~ Done 2026-12-26
   (Phase 7): verified rows are promoted to `value_factor_scores`, and
   `docs/value-ranks/` now publishes with status `production`. See
   `docs/value-promotion-rule.md`. The staging tables stay.
5. **439 pending `stock_data_issues`.** Some symbols never load. Group
   them by reason and fix the top causes.
6. **Two databases and a strange file.** `file:nse_stock_prices.sqlite3`
   looks like a bad copy. Check and remove it.
7. **No session log.** Work and conversations are lost. This report and
   `AGENTS.md` start to fix that.

## 3. How to make data better

- **One canonical price table.** Already good. Add a unique index on
  `(symbol, trade_date)` if it is missing.
- **One canonical time column.** Add `published_at_utc TEXT` in ISO
  format to every news table. Keep the display string separate.
- **Add provenance columns.** `source`, `source_url`, `fetch_status`,
  `fetch_error`, `fetched_at`.
- **Add `symbols` and `sectors` to news.** Use a small matcher:
  company name and ticker from `nse_search_index`.
- **Add `summary` and `sentiment`.** Summary can be the first 300
  characters or a model summary. Sentiment is `positive`, `negative`,
  or `neutral`, with a score from -1 to +1.
- **Deduplicate.** Hash the URL and the cleaned text. Skip duplicates
  across Trendlyne, Twitter, and Telegram.

## 4. How to handle missing data better

The project already does the right thing in places: it keeps `NULL`
and records a reason instead of writing zero. Extend that rule.

- Add a `data_quality` table:
  `symbol, table_name, metric, status, reason, last_checked`.
- One query then shows coverage per metric and per sector.
- Keep a retry queue: `symbol, reason, attempts, next_try_at`.
  Back off after each failure.
- For news, store `fetch_status` = `ok`, `partial`, or `error`.
  A missing body is visible, not silent.
- Do not let one failed source stop the others. `hourly_news.py`
  already does this. Keep that pattern.
- Publish a small "coverage" page so you see gaps before you trade.

## 5. How to save local memory (storage and context)

**Storage (the 2.8 GB database):**

- Turn on WAL mode: `PRAGMA journal_mode=WAL;`
- Archive `rank_forward_outcomes` and old `momentum_rank_history` to
  Parquet or CSV once a quarter. Keep the last 12 months in SQLite.
- Keep `daily_prices` at daily resolution for 5 years. For older years,
  keep weekly bars for long backtests.
- Run `VACUUM INTO 'backup.sqlite3'` for a compact backup, then
  replace the old file.
- Split news into its own small database and `ATTACH` it. The hot
  research set stays small.

**AI context (what the agent reads):**

- Never feed the whole database to an agent. Give it small tool calls.
- Keep `docs/knowledge/` with one short page per sector or theme.
- Keep `CHAT_SUMMARY.md` under 20 lines.
- Put the full history in `docs/conversation-log.md`, but tell the
  agent to read only the last 200 lines.
- Use JSON with short keys for agent answers, not wide tables.

## 6. How to use news for correct decisions

Do not trade on a headline alone. Use news as one filter.

1. Build a daily `news_signals` table:
   `date, symbol, positive_count, negative_count, top_score, summary`.
2. Score each item: `impact x sentiment x recency`.
   High impact: earnings, orders, regulatory action, promoter stake,
   rating changes, M&A.
3. Combine with the technical setup:
   - Momentum score high and positive news: stronger case.
   - Momentum score high and negative news: wait or reduce size.
   - Value score high and negative news: check if the news changes
     the thesis before buying.
4. Require confirmation. One headline is noise. Two or more sources,
   or a filing plus a headline, is a signal.
5. Record the decision and the outcome. Review it monthly.

## 7. How to build an AI agent that uses all your data

Build one local "research context" endpoint and one CLI.

- Add `GET /api/context?symbol=TCS&days=30` to `nse_search_app.py`.
  It returns one compact JSON with:
  - last price and 20/50/200-day trend,
  - latest momentum rank and score,
  - latest growth and value scores,
  - last 10 news items with sentiment,
  - missing-data flags.
- Add `python3 research.py TCS` that prints the same brief.
- The agent calls these tools. It does not load the database.
- Add a read-only SQL tool with a small allow-list of views.
- Keep a `docs/knowledge/` folder for long-form notes the agent can
  search.
- This is the fastest path: small, typed outputs, not raw dumps.

## 8. How to alert on great or worst news

Add a rule engine that runs after each news capture.

- Table `news_alerts`:
  `id, created_at, symbol, severity, score, title, url, sent`.
- Rules:
  - `severity = great` when score >= +0.6 and impact is high.
  - `severity = worst` when score <= -0.6 and impact is high.
  - Also alert on keywords: "downgrade", "fraud", "default",
    "resignation", "order win", "bonus", "split".
- Send alerts by one or more channels:
  - Write to `logs/alerts.log` (always).
  - Send a Telegram message with a bot token (you already capture
    Telegram, so the plumbing is close).
  - Send an email with `smtplib`.
- Deduplicate by `url` so the same story does not alert twice.
- Add a `--dry-run` mode so you can test the rules.

## 9. How to simulate swing trades on older history

- You already have daily bars from 2016 and a backtest module
  (`market_analytics/momentum/backtest_momentum_history.py`).
- Add `market_analytics/momentum/swing_backtest.py` with clear rules:
  - Entry: momentum score >= threshold, price above 50-day average,
    and no negative high-impact news in the last 3 days.
  - Exit: after N days, or stop loss at -X%, or target at +Y%,
    whichever comes first.
  - Costs: brokerage, STT, slippage, and a gap-open fill.
- Use point-in-time data only. Never use today's growth or sector
  classification for an old trade.
- Store trades in `docs/strategy-trades/` and a summary table.
- Report win rate, average win, average loss, expectancy, and max
  drawdown. Hide win rate when trades < 20 (the project already
  follows this rule).

## 10. How to use the Zerodha client for free

Checked on 2026-12-26:

- **Kite Connect Personal is free (₹0).** It can place orders, manage
  GTT and alerts, read positions, holdings, funds, and margins.
  It does **not** include live quotes or historical candles.
- **Kite Connect paid is ₹500 per app per month.** It adds live
  WebSocket data and historical candle data.
- The Python client `kiteconnect` (`pykiteconnect`) is free and open
  source.

So the free plan helps with **portfolio and order state**, not with
market data. For free analysis data, keep using the existing Yahoo and
Upstox paths. Use the free Kite personal plan to:
- read your holdings and positions,
- compute margins,
- place or exit orders after your own analysis.

Do not expect free candles from Zerodha. If you need their candles,
budget ₹500/month per app.

## 11. Save every AI conversation and work in Markdown and DOCX

Done in this change:

- `AGENTS.md` gives the rules.
- `docs/conversation-log.md` is the append-only log.
- `scripts/log_session.py` appends a dated entry.
- `scripts/md_to_docx.py` makes a `.docx` copy of any Markdown file.

Workflow for every session:

```bash
python3 scripts/log_session.py \
  --goal "short goal" \
  --changed "files and tables" \
  --checked "what passed" \
  --next "next step"
python3 scripts/md_to_docx.py docs/conversation-log.md
```

## 12. How to store data so AI agents work fast

- **Small views, not big tables.** Create read-only SQL views:
  `v_latest_price`, `v_latest_rank`, `v_symbol_news`,
  `v_data_quality`.
- **One row per symbol per day.** Agents love tidy data.
- **Short, stable column names.** `symbol`, `date`, `close`,
  `score`, `sentiment`.
- **JSON for nested facts.** Keep the nested parts in one column so
  the agent reads one row, not five joins.
- **A manifest file.** `docs/data-manifest.json` lists every table,
  its grain, its key, its date range, and its owner. The agent reads
  this first.
- **A context endpoint.** `/api/context?symbol=...` returns the small
  bundle described in section 7.
- **Precomputed signals.** Compute `news_signals` and
  `data_quality` on a schedule. The agent should not compute them on
  every question.

## 13. Ordered plan (small steps)

1. Add `published_at_utc`, `symbols`, `summary`, `source`, and
   `fetch_status` to the three news tables. Backfill what you can.
2. Build `news_signals` and `news_alerts` with a keyword and score
   rule. Add a `--dry-run` alert command.
3. Add `/api/context` and `research.py`.
4. Add `docs/data-manifest.json` and the read-only views.
5. Add `swing_backtest.py` with point-in-time rules and costs.
6. Prune and archive old `rank_forward_outcomes` and
   `momentum_rank_history`. Run `VACUUM INTO`.
7. Decide the Value promotion path or archive the staging tables.
8. Keep the session log and DOCX export running after every session.
