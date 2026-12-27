# AI Conversation Log

Append-only log of AI sessions in this repository. Newest entries go at
the bottom. Read the last ~200 lines at the start of a session.

Use `python3 scripts/log_session.py --help` to add an entry.
Convert this file to DOCX with `python3 scripts/md_to_docx.py docs/conversation-log.md`.

## 2026-12-26 - Project audit, agent rules, session logging

- Goal: analyse the project, answer the improvement questions, and add
  rules so every AI session is saved.
- Changed: added `AGENTS.md`, `docs/project-audit-and-roadmap.md`,
  `docs/conversation-log.md`, `scripts/log_session.py`,
  `scripts/md_to_docx.py`.
- Checked: database table counts and news schemas were queried directly.
  Python compile check was run on the new scripts.
- Open: news body text is missing, news is not linked to symbols, and
  the Value production tables are empty.
- Next: add `published_at_utc`, `symbols`, and `summary` to the news
  tables, then build `news_signals`.
## 2026-12-26 - Phase 1: news schema upgrade and symbol links

- Time: 09:23 IST
- Changed: news_schema.py added; trendlyne/twitter/telegram save and schema updated; /api/news,/api/twitter,/api/telegram symbol filters; UI shows symbols
- Checked: py_compile passed; migration ran on 3083 trendlyne + 218 twitter rows; TCS and LEMONTREE API filters returned rows
- Open: Twitter symbol links 107/218; Telegram has no channels yet
- Next: Phase 2: build news_signals and dry-run alerts

## 2026-12-26 - Phase 2: news signals and dry-run alerts

- Time: 09:27 IST
- Changed: added market_analytics/tools/news_alerts.py; created news_alerts and news_signals tables with 32 rows each
- Checked: py_compile passed; dry run scanned 2345 rows; write created 18 great and 14 worst alerts; word-boundary fix removed airstrikes false positive
- Open: alert delivery to log or Telegram is not built
- Next: add alert delivery and then Phase 3 research context API

## 2026-12-26 - Verify Phase 1 and 2, build Phase 3 research context

- Time: 09:48 IST
- Changed: market_analytics/tools/research_context.py (new), research.py (new), market_analytics/tools/nse_search_app.py (/api/context), market_analytics/tools/news_alerts.py (single scan), docs/phases.md, CHAT_SUMMARY.md
- Checked: Phase 1: UTC and IST conversion correct, no bad timestamps, 2252 Trendlyne and 93 Twitter rows carry symbols. Phase 2: 18 great and 14 worst alerts, 32 signals, no empty symbols, word-boundary rules hold. Phase 3: RELIANCE and TCS briefs complete, 360ONE reports missing value, unknown symbol exits 1, endpoint returns 200/400/404.
- Open: Alerts are not sent anywhere yet. Phases 4-7 not started.
- Next: Phase 4: data manifest, quality views, and alert delivery to a log file.

## 2026-12-26 - Add symbol brief to the local page and finish Phase 4

- Time: 10:00 IST
- Changed: web/nse_search.html (brief mode), market_analytics/tools/data_manifest.py (new), market_analytics/tools/quality_views.py (new), market_analytics/tools/news_alerts.py (--deliver), market_analytics/scheduling/daily_refresh_publish.py (quality, manifest, alerts step), docs/data-manifest.json (new), docs/phases.md, CHAT_SUMMARY.md
- Checked: Views: v_latest_price 2685 rows, v_latest_rank 2235 per model, v_symbol_news 2628 rows over 864 symbols, v_data_quality 11 ok and 2 empty. Manifest: 52 tables, 8 empty. Alerts: 32 written to logs/alerts.log, second run delivered 0. Brief page seen in a headless browser for RELIANCE, 360ONE and TCS; date picker hides in brief mode. No full daily refresh run.
- Open: Telegram delivery of alerts is not built. Phases 5-7 not started.
- Next: Phase 5: swing trade simulation.

## 2026-12-26 - Fuzzy symbol brief and Phase 5 swing backtest

- Time: 10:18 IST
- Changed: market_analytics/tools/symbol_lookup.py (new), market_analytics/tools/research_context.py (resolve query, match and candidates), web/nse_search.html (match line and other matches), market_analytics/momentum/swing_backtest.py (new), docs/swing-backtest.json (new), docs/phases.md, CHAT_SUMMARY.md
- Checked: Lookup: relatnce to RELIANCE, conslt to TCS, hdfcbk to HDFCBANK, infosys to INFY, zomato and nosuchthingxyz no match. Page seen in a headless browser with CONSLT showing TCS plus other matches. Swing backtest: 121 trades, win rate 44.6 percent, total return 19.25 percent, max drawdown 6.54 percent, 4.3 seconds run. Stop and target changes give different results. News rule binds with 30 slots (460 trades without, 473 with).
- Open: Momentum snapshots start 2026-08-12, so no 2025 test. Only 32 news alerts exist, so the news rule rarely binds at 10 slots. Phases 6-7 not started.
- Next: Phase 6: storage cleanup, including splitting the news tables into their own database.

## 2026-12-26 - Start Phase 6: longer momentum history, storage compaction, backend panel in the local page

- Time: 11:33 IST
- Changed: market_analytics/momentum/build_momentum_history.py (new), scripts/db_maintenance.py (new), market_analytics/tools/nse_search_app.py (/api/system, /api/backtest, /api/backtest/run), web/nse_search.html (Backend status mode), docs/phases.md, CHAT_SUMMARY.md, docs/swing-backtest.json, nse_stock_prices.sqlite3 (compacted)
- Checked: History build: V2 now 2024-01-01 to 2026-12-24, 735 snapshot days, 1,478,084 rows; closes in metrics match daily_prices; rank 1 has score 100. Compact: 5,295 MB to 4,135 MB, all 58 table counts equal, integrity ok, app restarted and /api/system returned 200. Backtest on the long window: 919 trades, win rate 40.6 percent, total return 25.84 percent, drawdown 24.39 percent. Backend panel and brief page seen in a headless browser.
- Open: Old pre-compact database copy is 5.3 GB and the disk is 100 percent full. V1 history still starts 2026-08-12. Phases 7 not started.
- Next: Delete the pre-compact copy after a day of normal use, then start Phase 7 (Value promotion decision).

## 2026-12-26 - Start Phase 7: decide the Value promotion path

- Time: 12:51 IST
- Changed: market_analytics/value/promote_value_rows.py (promoter, dry run default), docs/value-promotion-rule.md, docs/phases.md, CHAT_SUMMARY.md, docs/project-audit-and-roadmap.md, docs/value-ranks/*, docs/data-manifest.json
- Checked: dry run 16 then 14 days after a 90 percent share gate; applied: value_factor_scores 32,215 rows over 14 days all VERIFIED; publish_value_ranks wrote 14 files with publication_status=production, latest day 2,312 rows, rank 1 SPARC 94.64; manifest 53 tables 7 empty
- Open: value_metric_snapshots and value_financials stay empty (no per-metric source URL in the preview); three days stay in review
- Next: Fill value_metric_snapshots with source URLs, or start the next phase

## 2026-12-26 - Phase 8: fill value_metric_snapshots from verified Value rows

- Time: 15:39 IST
- Changed: market_analytics/value/publish_value_snapshots.py (new); market_analytics/tools/data_manifest.py (grain fix); value_metric_snapshots table (29,546 rows); docs/data-manifest.json; docs/phases.md; CHAT_SUMMARY.md
- Checked: py_compile passed; dry run counts 29,546 fillable + 2,641 missing filing fields + 28 filing mismatches = 32,215 verified rows; apply wrote 29,546 rows over 14 days; second apply wrote the same count; price and PE match daily_prices and the preview with 0 mismatches; all rows have source_url and isin; manifest 53 tables and 6 empty
- Open: value_financials stays empty; shares, market_cap and enterprise_value are NULL because the inventory keeps only current values; 2,641 verified rows have no NSE filing URL
- Next: Fill value_financials from per-filing statement values, or add Telegram delivery for news alerts

## 2026-12-26 - Phase 9: fill value_financials from NSE filing statement values

- Time: 15:47 IST
- Changed: market_analytics/value/publish_value_financials.py (new); market_analytics/tools/data_manifest.py (value_financials entry); value_financials table (2,400 rows); docs/data-manifest.json; docs/phases.md; CHAT_SUMMARY.md
- Checked: py_compile passed; dry run 2,400 fillable of 2,685 inventory rows, 285 have no filing URL; apply wrote 2,400 rows and a second apply wrote the same count; sample rows for 20MICRONS, TCS and SPARC match the source JSON; TCS NULL TTM income reason recorded as MISSING_INPUTS; manifest 53 tables and 5 empty
- Open: previous_ttm_net_income is NULL in all rows because the inventory has no prior TTM net income; only the current filing per symbol is loaded; 285 symbols have no NSE filing URL
- Next: Load older filings into value_financials, or add Telegram delivery for news alerts

## 2026-12-26 - Load all parsed NSE filings into value_financials and add Telegram delivery for news alerts

- Time: 21:22 IST
- Changed: market_analytics/value/publish_value_financials_history.py (new); market_analytics/tools/news_alerts.py (Telegram send); nse_stock_prices.sqlite3 value_financials now 15812 rows; docs/data-manifest.json
- Checked: py_compile both; dry run then apply; TCS sample verified; full run 15814 filings -> 15812 rows, 2400 symbols, 7 periods
- Open: 285 symbols have no rendered filing; 5 tables still empty; V1 momentum history not rebuilt; news body text not fetched; Telegram needs bot token env vars
- Next: Provide TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID to enable delivery; run filing discovery for the 285 uncovered symbols

## 2026-12-27 - Verify Phase 9 work and start Phase 10: rebuild V1 momentum history

- Time: 14:37 IST
- Changed: market_analytics/momentum/build_momentum_history.py (V1 support); momentum_rank_history (V1 1,470,703 rows, 733 days, 2024-01-01 to 2026-12-24); docs/swing-backtest-v1.json (new); docs/phases.md; CHAT_SUMMARY.md
- Checked: Phase 9 verified: value_financials 15,812 rows, 2,400 symbols, 7 periods; both scripts compile. V1 rebuild: py_compile ok; all 645 rebuilt dates have rank 1, no gaps, scores descending; 2026-12-24 status matches 2219/2219 live symbols; V1 backtest 2,115 trades, win 37.8%, total 227.52%, max drawdown 42.98%, PnL matches equity curve; exit 0.
- Open: rank_forward_outcomes starts 2026-08-12 so backtest benchmark is partial; 285 Value symbols have no filing; 5 tables empty; news body text NULL; Telegram keys not set
- Next: Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID and test news_alerts --write --telegram; or run NSE filing discovery for the 285 symbols

## 2026-12-27 - Fill Trendlyne content from title, revert V1 work, compact DB, add ask-first rule

- Time: 14:57 IST
- Changed: AGENTS.md (rule 0: ask first); trendlyne_news content = title for 3083 rows; reverted build_momentum_history.py V1 code; deleted 1,274,828 older V1 rows and docs/swing-backtest-v1.json; nse_stock_prices.sqlite3 compacted; docs/phases.md; CHAT_SUMMARY.md; docs/data-manifest.json
- Checked: Trendlyne content empty 0 after update; V1 rows back to 2026-08-12..2026-12-24 (89 days, 195,875 rows); builder py_compile ok; compact integrity ok, 59 tables same, momentum_rank_history 1,673,959 rows same, size 5134 MB to 4271 MB (saved 863 MB); app restarted and /api/system returned 200
- Open: Telegram keys not set; 285 Value symbols have no filing; 5 tables empty; news body text is only the title; rank_forward_outcomes starts 2026-08-12
- Next: Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or run NSE filing discovery for the 285 symbols

