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

## 2026-12-27 - Add a Tagged only news filter to the page and news APIs

- Time: 15:15 IST
- Changed: web/nse_search.html (Tagged only checkbox in News, Twitter, Telegram, Symbol brief); market_analytics/tools/nse_search_app.py (tagged=1 and severity field on /api/news, /api/twitter, /api/telegram); market_analytics/tools/research_context.py (severity on brief news items); docs/phases.md; CHAT_SUMMARY.md
- Checked: py_compile passed for both Python files; /api/news?tagged=1 returns 25 tagged posts, /api/news plain has severity null/non-null; /api/twitter?tagged=1 returns 3; /api/telegram?tagged=1 returns 0 (table empty); BSE brief has 6 items, 3 tagged; page HTML has the checkbox and filter code
- Open: Checkbox not viewed in a browser; changes are local and not committed; Telegram keys not set; 285 Value symbols have no filing; 5 tables empty
- Next: Open the page in a browser and test Tagged only in News and a symbol brief; ask before commit and push

## 2026-12-27 - Fix the date dropdown in Twitter and Telegram modes

- Time: 15:21 IST
- Changed: market_analytics/tools/nse_search_app.py (/api/twitter/dates, /api/telegram/dates, date filter on /api/twitter and /api/telegram); web/nse_search.html (load dates per mode, send date for Twitter and Telegram); docs/phases.md; CHAT_SUMMARY.md
- Checked: py_compile passed; /api/twitter/dates has 87 days; date 26 Dec 2026 gives 8 rows, 25 Dec 2026 gives 19, no date gives 50; /api/telegram/dates empty (table empty); page HTML has the new code; app restarted
- Open: Dropdown not viewed in a browser; changes are local and not committed; Telegram table empty; 285 Value symbols have no filing; 5 tables empty
- Next: Reload the page, switch to Twitter and pick a date; ask before commit and push

## 2026-12-27 - Add an LLM guide that maps stock questions to data sources

- Time: 15:31 IST
- Changed: docs/llm-data-guide.md (new); AGENTS.md (file map link); CHAT_SUMMARY.md
- Checked: Ran the three SQL examples from the guide: momentum, value metrics worked; TCS has no news_alerts rows; file lists all API routes and views
- Open: Tag filter and Twitter date fix are still uncommitted; Telegram keys not set; 285 Value symbols have no filing; 5 tables empty
- Next: Ask before commit and push

## 2026-12-27 - Add concall transcript fetch, storage, search, and brief block (3-symbol test)

- Time: 16:01 IST
- Changed: market_analytics/tools/concalls.py (new); concall_transcripts and concall_search tables (24 rows); market_analytics/tools/research_context.py (concalls section); market_analytics/tools/nse_search_app.py (/api/concall, /api/concall/search); web/nse_search.html (Concalls block); data/raw/concalls/ (raw PDFs, git-ignored); docs/llm-data-guide.md; docs/phases.md; CHAT_SUMMARY.md; docs/data-manifest.json; .gitignore
- Checked: py_compile passed; 24 rows over 3 symbols and 8 quarters, all nse/ok, no empty text; show/search returned rows; /api/concall?symbol=TCS returned 8, /api/concall/search?q=data centre returned 2; TCS brief concalls ok count 8; research.py TCS shows Concalls; YouTube fallback failed IpBlocked then NSE covered; manifest 60 tables, 5 empty
- Open: Only 3 symbols have concalls; YouTube needs cookies or another IP; browser view not checked; earlier tag filter and Twitter date fix are still uncommitted
- Next: Confirm full crawl scope (Nifty 500 or watchlist) and ask before commit/push or a browser check


## 2026-12-27 - Concall turn and Q&A parser (step 1)

- Time: 17:16 IST
- Changed: market_analytics/tools/concall_parser.py (new generic parser with turns/qa CLI); tables concall_segments (2,563 rows) and concall_qa (663 rows) in nse_stock_prices.sqlite3; market_analytics/tools/data_manifest.py (concall table specs); docs/llm-data-guide.md (concall Q&A rows); docs/data-manifest.json; CHAT_SUMMARY.md
- Checked: py_compile passed; all 24 saved PDFs (TCS, RELIANCE, INFY) parsed with no empty sections; roles mgmt 1,333, analyst 1,011, moderator 219; 663 Q&A pairs, all 663 have a management answer; sections earnings 1,521, main 552, media 490; all Q&A is earnings/main only; second --apply gave the same counts; manifest 62 tables, 5 empty; CLI turns/qa returned rows
- Open: Q&A labels (answered/partial/not answered) are not built; goals vs results and topic stance are not built; no LLM extraction yet; full concall crawl not run; all changes since 8cb2b75 are local and uncommitted
- Next: Review sample Q&A pairs with the user, then add step 2 (quarterly results for goal checks) or step 3 (LLM labels and extraction)
## 2026-12-27 - Add NSE quarterly results table for concall goal checks (step 2)

- Time: 21:59 IST
- Changed: market_analytics/tools/quarterly_results.py (new); quarterly_results table in nse_stock_prices.sqlite3 (24 rows); market_analytics/tools/data_manifest.py (spec); docs/llm-data-guide.md; docs/phases.md; docs/data-manifest.json; CHAT_SUMMARY.md; also staged missing 2025-06-30, 2025-12-31, 2026-06-30 rendered filings for TCS, RELIANCE, INFY in value_rendered_filing_imports
- Checked: py_compile passed; dry run 8/8 ok for TCS, RELIANCE, INFY; second --apply kept 24 rows; P&L 24/24, debt/cash/equity/OCF/capex 12/24 (Q1 and Q3 filings have P&L only, NULL reason in raw_json.missing); TCS Q3 FY25 revenue 63,973 cr and PAT to owners 12,380 cr match the filed XBRL; manifest 63 tables, 5 empty
- Open: Only 3 symbols have quarterly results; full crawl not run; banks and NBFCs not tested; Q&A labels and goal extraction (step 3) not built; all changes since 8cb2b75 are local and uncommitted
- Next: Ask the user to pick step 3 (LLM labels and goal extraction) and confirm the full concall/results crawl scope; ask before commit and push

## 2026-12-27 - Add LLM labels and extraction for concalls (step 3, TCS Q2 FY27 test)

- Time: 22:44 IST
- Changed: market_analytics/tools/concall_ai.py (new); tables concall_qa_labels (28), concall_commitments (16), concall_topic_stance (5), concall_summary (1) in nse_stock_prices.sqlite3; market_analytics/tools/data_manifest.py; docs/data-manifest.json; docs/llm-data-guide.md; docs/phases.md; CHAT_SUMMARY.md; installed Ollama via Homebrew and started brew service sh.brew.ollama
- Checked: py_compile passed; local llama3:latest via Ollama; TCS Q2 FY27 (2026-09-30): 28 Q&A labels = 15 answered/13 partial/0 not_answered, 27 quotes match source; 16 commitments, 4 model quotes dropped for no exact match; 5 topics; 1 positive summary; re-run skips labeled pairs; show and the 3 guide SQL queries return rows; manifest 67 tables, 5 empty
- Open: Only TCS Q2 FY27 is labeled; 23 calls still to label; llama3 labels can be wrong or weak (read the quote); no automatic goal met/missed verdict yet; Ollama must be running for new labels; all changes since 8cb2b75 are local and uncommitted
- Next: Ask before running the full 24-call labeling (about 1 to 2 hours) or test a second call; ask before commit and push

## 2026-12-27 - Add free-form database question tool (db_ask) that follows the data guide, runs read-only SQL, and answers from the rows

- Time: 23:19 IST
- Changed: market_analytics/tools/db_ask.py (new); db_query_log table in nse_stock_prices.sqlite3 (8 rows); market_analytics/tools/data_manifest.py (spec); docs/data-manifest.json (69 tables, 5 empty); docs/llm-data-guide.md; docs/phases.md; CHAT_SUMMARY.md
- Checked: py_compile passed; db_ask answered: concall transcript counts (INFY/RELIANCE/TCS 8 each), TCS Q2 FY27 summary sentiment (positive), value_financials rows (15,812), TCS margin commitments (5 rows), latest TCS momentum rank (718, 2026-12-24); non-data question returned 'model returned no SQL'; read-only connection blocked writes; manifest regenerated
- Open: db_ask still relies on llama3 and keyword-matched guide/schema excerpts, so a vague question can pick a wrong table; only TCS Q2 FY27 has LLM summary rows; phases/CHAT_SUMMARY/conversation-log DOCX copies not regenerated; all changes since 8cb2b75 are local and uncommitted; pipeline_history.db-shm and -wal must not be committed
- Next: Regenerate DOCX copies, then ask before commit/push; consider running concall_ai extract for more calls so summary questions work for them

## 2026-12-28 - Add AI question box to local NSE search app

- Time: 08:48 IST
- Changed: market_analytics/tools/nse_search_app.py, web/nse_search.html, market_analytics/tools/concall_ai.py, market_analytics/tools/db_ask.py (refactored ask logic into reusable ask_question functions)
- Checked: py_compile passed for nse_search_app.py, concall_ai.py, db_ask.py; /api/ask db scope returned answer; /api/ask transcript scope TCS Q2 FY27 returned answer; local server restarted via launchd
- Open: Only TCS Q2 FY27 has LLM labels; 23 concalls still need labeling; db_ask may pick wrong table for vague questions; .gitignore may not ignore pipeline_history.db-wal/shm
- Next: Optionally add UI controls for model/symbol; run labeling for more calls if user approves

## 2026-12-28 - Add sample question dropdown to Ask AI panel

- Time: 08:52 IST
- Changed: web/nse_search.html
- Checked: curl / returned ask-samples present (2 matches)
- Open: none
- Next: none

## 2026-12-28 - Add screener show command and make concall summary longer and reliable

- Time: 09:51 IST
- Changed: market_analytics/tools/screener_financials.py, market_analytics/tools/concall_ai.py, CHAT_SUMMARY.md
- Checked: py_compile passed for both files; extract TCS Q2 FY27 saved summary of 1756 chars
- Open: Only TCS Q2 FY27 has LLM labels; 23 concalls still need labeling; no automatic goal-met check yet
- Next: Run extract for more calls if approved; commit and push changes


## 2026-12-28 (IST) — db_ask meta-question fix

- Goal: Fix `db_ask` returning a wrong answer when asked "what all tables do you have access to".
- Changed: `market_analytics/tools/db_ask.py` — added `_is_meta_question()` and a branch in `ask_question()` that returns the full table list directly; broadened fallback in `_build_context()` to include all tables when no keyword matches.
- Checked: `python3 -m py_compile` passed; tested meta question (lists tables) and a normal question (still works).
- Open: other vague questions may still pick wrong tables; guide excerpt matching is keyword-based.
- Next: consider improving table selection with embeddings or a richer guide.

## 2026-12-28 (IST) — 500 stock market questions

- Goal: Create a list of 500 stock-market analysis questions in an MD file for the next step.
- Changed: `docs/stock-market-questions.md` (500 unique questions); `scripts/generate_questions.py` (generator).
- Checked: 500 numbered lines, all unique; file reads correctly.
- Open: Questions are template-based; may need curation for the next step.
- Next: Use the list to test LLM question answering or build a benchmark.

## 2026-12-28 (IST) — LLM question test + guide updates

- Goal: Test if Ollama answers sampled stock questions and improve MD instructions.
- Changed: `docs/llm-data-guide.md` (added concall text-search and topic-stance rows and SQL examples); `market_analytics/tools/db_ask.py` SQL_SYSTEM (added rules and examples); `scripts/test_llm_questions.py` (test harness); `reports/llm_question_test.json`.
- Checked: 15/15 sampled questions returned SQL without errors after guide/prompt changes; 3 previously failing questions now work.
- Open: Ollama (llama3) still sometimes picks wrong columns; not all 500 questions are answerable from the DB.
- Next: Run a larger sample or build a benchmark over the 500 questions.

## 2026-12-28 - Ollama model tuning (money-purse-analyst)

- Goal: Tune a local Ollama model for SQL generation on the NSE research DB using a 500-question benchmark.
- Changed: Modelfile.money_purse (new), eval_500.jsonl (new), scripts/build_eval_500.py (new), scripts/eval_batch.py (new), CHAT_SUMMARY.md.
- Checked: ollama create succeeded; batch 1 (25 questions) 25/25 valid SQL; batch 2 (25) 25/25; batch 3 (25) 25/25. System prompt ~449 words (under 600 tokens). num_ctx 4096, temperature 0.0.
- Open: only 75 of 500 questions evaluated so far; hallucination check on final answers not yet measured (model outputs SQL only).
- Next: run more batches or wire money-purse-analyst into db_ask.py as an optional model.

## 2026-12-28 (ollama tuning + reliance summary)

- Goal: tune Ollama model and generate one Reliance summary.
- Changed: Modelfile.money_purse, reports/eval_consolidated.json, CHAT_SUMMARY.md, DB concall_summary (RELIANCE 2026-09-30).
- Checked: eval consolidated 417/418 OK; db_ask Reliance summary now returns data.
- Open: db_ask 500-question test 300/500; 82 questions unevaluated; model not wired into db_ask.
- Next: finish db_ask run, wire money-purse-analyst into db_ask, push code.
## 2026-12-28 - Fix 5 failing db_ask questions

- Time: 16:28 IST
- Changed: market_analytics/tools/db_ask.py (prompt rules/examples; _repair_sql); reports/llm_question_test_all.json (5 re-run)
- Checked: py_compile passed; 5 questions re-run, all OK; 300/300 saved questions OK
- Open: 200 questions remain in full 500-question db_ask test; money-purse-analyst not wired yet; 22 concalls unlabeled
- Next: Resume scripts/test_all_questions.py for remaining 200 questions


## 2026-12-28 (IST) — Concall parser improvement

- Goal: Improve concall parser and test on 10 large-cap companies.
- Changed: market_analytics/tools/concall_parser.py (bold detection, dash speaker labels, Q&A start detection, media Q&A inclusion); docs/concall-parser.md (new); CHAT_SUMMARY.md.
- Checked: py_compile passed; TCS/RELIANCE/INFY still parse; HDFCBANK, ICICIBANK, BHARTIARTL, SUNPHARMA now parse Q&A; AXISBANK/KOTAKBANK/LT short PDFs fail; SBIN/MARUTI/ITC YouTube-only not supported.
- Open: Short/cover PDFs and YouTube transcripts need separate handling.
- Next: If needed, add PDF link extraction and YouTube speaker segmentation.
## 2026-12-28 - Apply concall parser to DB

- Time: 20:44 IST
- Changed: concall_segments (3558 rows, 38 calls), concall_qa (1080 rows, 1063 with answer)
- Checked: parse --apply ran; py_compile passed; counts verified via SQL
- Open: ITC/MARUTI/SBIN YouTube-only transcripts not parsed; short cover PDFs (AXISBANK/KOTAKBANK/LT) parse poorly
- Next: Add YouTube transcript segmentation if needed; improve short PDF handling

## 2026-12-29 - Verify last changes, improve Ollama config and concall summary

- Time: 11:20 IST
- Goal: Check the uncommitted changes, fix the Ollama model config, and make the concall summary better.
- Changed: `Modelfile.money_purse` (schema fixes: `concall_transcripts.transcript_text`, real `news_alerts` columns, `momentum_rank_history.model`, join and alias rules); `market_analytics/tools/concall_ai.py` (risks extracted per chunk, placeholder risk filter, deduped and structured summary with tone, what management said, guidance, topics and risks; sentiment weighted by evidence); rebuilt `money-purse-analyst`; rewrote `concall_summary` rows for TCS and RELIANCE Q2 FY27.
- Checked: py_compile passed for concall_ai, concall_parser, db_ask, eval_batch; `concall_parser parse` dry run on 24 calls exits 0; 5 eval questions 5/5 OK on the rebuilt model; db_ask returns the new summary; TCS summary 2,600 chars with 9 real risks (was 1,756 chars with guidance rows in risks); RELIANCE 4,182 chars with 12 risks.
- Open: 36 concalls have no LLM labels or summary yet; 646 untracked `docs/ranks/2024-*` and 2025 files (819 MB) are not committed; the 2026-12-28 daily refresh failed at `publish_ranks.sh` because `requests` was not importable at that moment.
- Next: run `concall_ai extract --apply` for the remaining calls; decide if the backfill rank files stay out of git.

### 2026-12-29 - Push code and restart the local app (13:05 IST)

- Goal: Push the checked changes and restart the local app.
- Changed: committed and pushed `66348f1..656ffb5` (Modelfile, concall_ai, concall_parser, db_ask, eval_batch, web/nse_search.html, CHAT_SUMMARY.md, conversation-log.md, concall-parser.md, concall-data-sample.md); restarted the launchd job `com.parthadevcommunity.moneypurse.nse-search`.
- Checked: push landed on `origin/main`; server listens on 127.0.0.1:8790 with a new PID; `GET /` 200; `/api/news` and `/api/concall?symbol=TCS` return rows; `/api/ask?scope=db` on the rebuilt `money-purse-analyst` returned `SELECT COUNT(*) AS calls FROM concall_transcripts WHERE symbol='TCS' AND fetch_status='ok'` and the answer "There are 8 TCS concalls stored."
- Open: generated data JSONs stay uncommitted on purpose (819 MB rank backfill); `docs/ranks-index.json` in the working tree lists 736 dates, but the pushed copy still lists 37.
- Next: fix `scripts/publish_ranks.sh` so `git add docs` cannot sweep in the rank backfill.

### 2026-12-29 - Fix "no data" for transcript questions (13:35 IST)

- Goal: Make the Ollama ask path return concall transcript text.
- Cause: `db_ask.ask_question` cut each result cell to 120 characters before the answer step, so 8 rows of `transcript_text` looked empty and the model answered "There is no data". The SQL was correct.
- Changed: `market_analytics/tools/db_ask.py` - `transcript_text` rows return as plain text (label `symbol quarter fy quarter_end`); one row returns the full text, many rows return the first 20,000 characters with a note; new `text_result` flag skips the CLI row dump; a "no data" answer is replaced when rows exist. CHAT_SUMMARY.md updated.
- Checked: py_compile passed. CLI: "give me concall transcript of TCS" returns 20,081 chars; "give me the TCS Q2 FY27 concall transcript" returns the full 51,313 chars; count and summary questions still answer correctly. `/api/ask?scope=db` on the restarted app returns 51,313 characters with `SELECT * FROM concall_transcripts WHERE symbol='TCS' AND quarter_end='2026-09-30'`.
- Open: the app and CLI still default to `llama3:latest`, not the tuned `money-purse-analyst`. The web page was not viewed in a browser.
- Next: point `DEFAULT_MODEL` at `money-purse-analyst` if the tuned model should be the default.

### 2026-12-29 - Use the tuned model by default (13:55 IST)

- Goal: Make the tuned Ollama model the default for the ask paths.
- Changed: `DEFAULT_MODEL` is now `money-purse-analyst:latest` in `market_analytics/tools/db_ask.py`, `market_analytics/tools/nse_search_app.py` and `market_analytics/tools/concall_ai.py`; `OLLAMA_MODEL` still overrides it. `docs/llm-data-guide.md` and `CHAT_SUMMARY.md` updated.
- Checked: py_compile passed for the three files; app restarted. `/api/ask?scope=db` answered "There are 8 TCS concalls stored.", "The TCS Q2 FY27 concall summary sentiment is positive.", and a V2 momentum question.
- Open: the V2 momentum question returned `SELECT rank, score, momentum_status, snapshot_date ...` without `symbol`, so the answer had no stock name. That is a model column-choice weakness, not the model switch.
- Next: add a Modelfile rule to always select the label columns (`symbol`, `snapshot_date`) when the question asks "which stock", then rebuild the model and re-run the eval.

### 2026-12-29 - Make the ask path name the stock (14:25 IST)

- Goal: Make questions like "highest ranked V2 momentum stock" return the stock name, and test the improvement.
- Cause 1: `db_ask` sends its own `SQL_SYSTEM` prompt, which replaces the Modelfile SYSTEM text, so model-file rules alone do not reach the ask path.
- Cause 2: `_tokens` dropped every word of 2 letters or fewer, so "PE" and "PB" never matched a table and the model answered "not available".
- Changed: `market_analytics/tools/db_ask.py` - new rules (select `symbol` for which/top/list questions, rank 1 is best so ORDER BY rank ASC, PE/PB/ROE are available, order by the asked metric, `news_alerts.severity` is only `great` or `worst`) plus 6 new examples; `SHORT_TOKENS = {pe, pb}` keeps those words. `Modelfile.money_purse` got the same rules; model rebuilt.
- Checked: 12 question test before and after (script in /tmp, not in the repo). Before: 8/12 queries named the stock. After: 12/12. Spot checks against SQL: V2 rank 1 = NEPHROPLUS, top 5 = NEPHROPLUS, EXIDEIND, ANSALAPI, M&M, INDUSINDBK, V1 rank 1 = MITTAL, RELIANCE V2 rank = 1163 on 2026-12-28, highest revenue = RELIANCE. App `/api/ask` returns the same answer after restart.
- Open: "lowest PB" ignores `snapshot_date`, so it mixes dates; "most concall transcripts" is ordered by symbol, not count. The page was not viewed in a browser.
- Next: add a `snapshot_date` = latest rule if PB questions matter.

### 2026-12-29 - Smaller model and SQL gate (14:05 IST)

- Goal: Fix the memory problem, move to a model that fits the laptop, and test the SQL gate.
- Why: `gpt-oss:120b` is 65 GB and the Mac has 16 GB RAM, so macOS swapped to disk and the laptop got stuck.
- Deleted: `gpt-oss:120b` (freed about 61 GB; disk 31 GB to 92 GB free) and `llama3:latest` (freed about 0 GB; `money-purse-analyst` uses the same weight files). No repo file, DB row or docs file was deleted.
- Installed: `qwen2.5-coder:7b` (4.7 GB).
- Changed: `market_analytics/tools/db_ask.py` - `_wants_stock_name`, `_retry_for_name` and the ask loop now re-ask the model when a "which stock" question returns no `symbol` column; `SUMMARY_SYSTEM` says INR crore only for `_cr` columns and never "no data" when rows exist; `DEFAULT_MODEL` is `qwen2.5-coder:7b`. Same default in `nse_search_app.py` and `concall_ai.py`. `docs/llm-data-guide.md` updated.
- Checked: 12 question test on qwen2.5-coder:7b = 12/12 name the stock, no error, and the ordering is right now (top 5 V2 = NEPHROPLUS, EXIDEIND, ANSALAPI, M&M, INDUSINDBK; V1 rank 1 = MITTAL; most concall transcripts ordered by count). py_compile OK for all three files. App restarted; `/api/ask` now answers "TARACHAND has the highest PE at 1473696.91" (no wrong crore unit) and the concall count question is ordered by count.
- Open: the news question summary on qwen still hit the "model did not summarise" fallback once. `money-purse-analyst:latest` is still on disk (4.7 GB); it cannot be rebuilt now because the `llama3` base was removed.
- Next: decide if `money-purse-analyst` should stay, and re-run the wider 500 question set on qwen.

### 2026-12-29 - Delete the old tuned model (14:32 IST)

- Goal: Free the last unused model and keep the ask path on the model that fits the laptop.
- Deleted: `money-purse-analyst:latest` (4.7 GB) with `ollama rm`. No repo file, DB row or docs file was deleted.
- Changed: `scripts/eval_batch.py` - `MODEL` now reads `OLLAMA_MODEL` and defaults to `qwen2.5-coder:7b` (the deleted model was hardcoded); docstring updated. `CHAT_SUMMARY.md` updated.
- Checked: `ollama list` shows only `qwen2.5-coder:7b`; `~/.ollama/models/blobs` is 4.4 GB (was 8.7 GB); disk free 89 GB to 93 GB. py_compile passed for `eval_batch.py`. `/api/ask` on the running app still answers "NEPHROPLUS" for V2 rank 1 with the right SQL.
- Open: `Modelfile.money_purse` stays in the repo but its base (`llama3`) is gone, so the model cannot be rebuilt as it is. The news question summary still hits the "model did not summarise" fallback sometimes. "lowest PB" still ignores `snapshot_date`. `docs/ranks/` backfill (819 MB) stays untracked.
- Next: fix the news summary fallback, then re-run the 500-question set on qwen.

### 2026-12-29 - Make the local LLM portable (15:03 IST)

- Goal: Keep the local LLM working after a `git pull` on another machine, and record every command.
- Added `docs/local-llm-setup.md`: hardware needs, one-time setup, all commands, `OLLAMA_MODEL` / `OLLAMA_HOST` settings, tuned model build, troubleshooting table, limits, history of the deleted models.
- Added `scripts/setup_local_llm.sh`: finds Ollama, starts the server, warns on low RAM or disk, pulls the model, sends one test prompt. Flags: `--check` (no change, exit 1 on a problem), `--install` (Homebrew on macOS), `--build-analyst`, `--model`, `--host`, `--help`.
- Added `scripts/verify_local_llm.py`: checks server, model pulled, one chat reply, and two real `db_ask` questions (count and which-stock). Exits 1 on a failure.
- Changed: `market_analytics/tools/db_ask.py` (host now from `OLLAMA_HOST`; docstring uses the `query` subcommand; clearer offline error); `market_analytics/tools/concall_ai.py` (docstring names the right model); `Modelfile.money_purse` (`FROM qwen2.5-coder:7b`, was the deleted `llama3:latest`); `README.md` (short local LLM section); `docs/llm-data-guide.md` (removed the stale `llama3` and `money-purse-analyst` notes).
- Checked: `bash -n` and `py_compile` passed. `setup_local_llm.sh --check` exits 0 on this machine and prints RAM 16 GB, disk 93 GB, model pulled. Full run prints "Test question: model answered". Wrong model and wrong host both exit 1 with a clear message. `--help` prints only the usage block. `verify_local_llm.py` gave 5/5 PASS; with a bad model it prints `RESULT: FAILED` and exits 1. `ollama create` from the new Modelfile succeeded (built as `llm-setup-test`, then deleted), so the qwen base works. `db_ask` with `OLLAMA_HOST` set to a closed port exits 1 and does not hang.
- Open: `--build-analyst` was not run under its real name (`money-purse-analyst`), because that model was deleted on purpose; only the same `ollama create` command was tested with a temporary name. A fresh machine needs `ollama pull` (about 5 GB, one time). The news summary fallback and the PB date rule are still open.
- Next: commit the new doc and scripts, then fix the news summary fallback.

### 2026-12-29 - Add a two-stock concall comparison (17:20 IST)

- Goal: Compare two stocks on management execution, Q&A handling, and growth confidence, using only saved rows so a 7B local model fits the laptop.
- Stopped: the 500-question test at 250/500 (0 failures). Kept as `reports/llm_question_test_all.qwen-250-partial.json`; the older run stays in `reports/llm_question_test_all.llama3-backup.json`.
- Model: kept `qwen2.5-coder:7b`. `qwen3:8b` was not pulled, so RAM, disk and speed stay the same.
- Changed, in 4 pushed commits:
  1. `3136d94` - `concall_comparisons` table in `SCHEMA`; `num_ctx` 12288 to 16384; `num_predict` 4096 to 6144.
  2. `1a54485` - `_build_stock_dossier()` and a `dossier` command. Reads summary, commitments, Q&A labels and topic stance; clips text; reports missing data in notes.
  3. `80d1c59` - `COMPARE_SYSTEM` and `COMPARE_SCHEMA` with ratings for execution trust, Q&A handling and growth confidence.
  4. `1eafbaf` - `cmd_compare`, report printer, Markdown builder, `--apply` save, one retry on a thin verdict.
- Fixed during checks: Q&A counts and the Q&A rating now come from the stored labels, not the model. The model gave "0 answered" for TCS with 28 labels, and a rating of `insufficient_data` where 13 partials existed. The rating rule is: 0 labels = `insufficient_data`; 70% or more answered = `transparent`; 40% or more = `mixed`; below that = `evasive`.
- Checked: py_compile passed after each edit. Dossier sizes: TCS 4244 tokens, RELIANCE 3100, INFY returns a note and no error. `compare --symbols TCS INFY` prints the missing-input message and returns 1. Real runs on TCS vs RELIANCE gave valid JSON in 81 seconds; the report and the Markdown row look right. Rows saved in `concall_comparisons`: id=1 (weak first run) and id=2 (good run).
- Open: only TCS and RELIANCE have `concall_summary` rows, and commitments cover one quarter each, so execution trust reads `insufficient_history` for both. RELIANCE has no Q&A labels, so its Q&A rating is `insufficient_data`. `docs/concall-handoff-brief.txt` had a wrong `--symbols` flag for `extract`; corrected to `--symbol`.
- Next: run `qa --apply` and `extract --apply` for INFY and more quarters, then compare TCS vs INFY with real history.

### 2026-12-29 - Switch default model to qwen3:8b (18:10 IST)

- Goal: Delete the older model to save space and move the default to qwen3:8b.
- Deleted: `qwen2.5-coder:7b` (4.7 GB). `ollama list` now shows only `qwen3:8b` (5.2 GB).
- Changed: default model name in `market_analytics/tools/db_ask.py`, `concall_ai.py`, `nse_search_app.py`, `scripts/eval_batch.py`, `scripts/verify_local_llm.py`, `scripts/setup_local_llm.sh`, `Modelfile.money_purse`, and the docs.
- Changed: both `_chat_json` functions now send `"think": False`, so qwen3 returns JSON instead of a thinking block. `scripts/verify_local_llm.py` does the same for its chat check.
- Checked: `verify_local_llm.py` = 5/5 PASS. `db_ask` answered "highest PE" correctly. `concall_ai compare TCS vs RELIANCE` gave valid JSON with a multi-sentence verdict. Py_compile passed for all files.
- Open: the app now uses qwen3 by default; the UI compare call still takes about 3 minutes per run.
- Next: optionally re-run the 500-question test on qwen3.

### 2026-12-29 - Fix daily publish script (19:30 IST)

- Goal: Fix why the daily run did not publish ranks.
- Found: Dec 28 run failed at `scripts/publish_ranks.sh` because bare `python3` resolved to Homebrew Python 3.15, which has no `requests` module, so `macro_factor_data.py` raised `ModuleNotFoundError`. Dec 29 run failed earlier with `sqlite3.OperationalError: database is locked` (concurrent writer held the lock).
- Fixed: added `export PATH="/Library/Frameworks/Python.framework/Versions/3.12/bin:$PATH"` to `scripts/publish_ranks.sh` so `python3` uses the framework build that has `requests`. Verified `macro_factor_data.py` now runs.
- Also ran `extract --apply` and `qa --apply` for more quarters of TCS and RELIANCE so execution trust and Q&A ratings have real history.
- Open: avoid running concall `qa`/`extract` during the daily job window (17:00 IST) to prevent the database lock.
- Next: run `scripts/publish_ranks.sh` manually after the RELIANCE 2026-09-30 qa finishes.
## 2026-12-29 - Refresh lock cleanup, web run button, news tagging and inserted time

- Time: 21:27 IST
- Changed: daily_refresh_publish.py; nse_search_app.py; nse_search.html; news_alerts.py; research_context.py; CHAT_SUMMARY.md
- Checked: py_compile passed for all edited Python files; app restarted on 127.0.0.1:8790; /api/news returns scraped_at; news_alerts rebuilt (669 great, 171 worst)
- Open: Browser view not checked for inserted-time display
- Next: User to review tagged news and inserted times in browser

## 2026-12-30 - Concall RAG phases 0-4 (Nifty 500 list, chunks, embeddings, hybrid answer)

- Time: 20:37 IST
- Goal: Build the local RAG layer for concall analysis, keeping full Nifty 500 concall loading for the last phase.
- Changed: `market_analytics/tools/concall_rag.py` (new); `market_analytics/tools/nse_search_app.py` (`/api/ask?scope=rag`); `web/nse_search.html` (Concall RAG option and samples); `market_analytics/tools/data_manifest.py`; `scripts/setup_local_llm.sh` (pull `nomic-embed-text`); `.gitignore` (ignore `data/rag/` and `data/raw/nifty500/`); `README.md`; `docs/llm-data-guide.md`; `docs/phases.md`; `docs/concall-rag.md` (new); `docs/data-manifest.json`.
- Tables: `index_constituents` (Nifty 500 snapshot 2026-12-30, 500 rows), `concall_chunks` (1,018), `concall_chunk_fts` (1,018), `concall_embedding_runs` (6), `concall_rag_queries` (2+).
- Raw snapshot: `data/raw/nifty500/2026-12-30_ind_nifty500list.csv`.
- Checked: Python `py_compile` passed for the three edited Python files; `bash -n` passed; Nifty 500 fetch returned 500 rows; build embedded 1,018 chunks over 43 transcripts, 13 symbols, 8 quarters with Ollama `nomic-embed-text` (768 dims); Chroma count 1,018 and FTS 1,018; rerun build skipped all 1,018 chunks; hybrid search returned TCS/RELIANCE hits; `ask` returned cited TCS demand answer; `/api/ask?scope=rag&symbol=TCS` returned found=true with 3 source quotes after app restart.
- Open: full Nifty 500 concall loading is intentionally not started. Theme questions return top chunks, not a full per-company map-reduce summary yet. Browser UI option not viewed in a browser. Changes are local and not committed/pushed.
- Next: add full Nifty 500 concall loading/parsing/embedding as the last phase; add map-reduce theme summaries after coverage grows.

### 2026-12-30 - Concall RAG accuracy test (21:37 IST)

- Goal: Test concall RAG retrieval and answer accuracy on the current 43 transcripts before Nifty 500 loading.
- Added: `scripts/test_concall_rag.py`; updated `market_analytics/tools/concall_rag.py` and `docs/concall-rag.md`.
- Checked: `python3 scripts/test_concall_rag.py --llm` -> retrieval 23/23 graded cases passed (24 cases; no-data checked in answer test); answers 10/10 passed with `qwen3:8b`; report `reports/concall_rag_test.json`.
- Fixed from test failures: multi-company `TCS and INFY` search returned only INFY; direct TCS pricing answer was missed; quote verification failed on a PDF ligature. Added symbol detection, query-focused excerpts, quote normalization, lexical reranking, wider retry after false "not found", and stricter direct-answer prompt.
- Open: test set covers only 13 symbols; mixed chunks can produce an analyst-question quote, so human review is still needed. Full Nifty 500 concall loading and theme map-reduce are not started. Changes are local, not committed/pushed.
- Next: run a small Nifty 500 pilot test after loading 10-20 companies, then do full Nifty 500 loading in the last phase.


## 2026-12-30 - Setup script and push all local changes

- Time: 22:26 IST
- Goal: Add one setup script for Python packages plus Ollama/models, and push all local changes.
- Changed: `scripts/setup_all.sh` (new); `README.md` (setup instructions); `docs/conversation-log.md`; `CHAT_SUMMARY.md`; plus existing local loader, judge, RAG, and report changes.
- Checked: `bash -n scripts/setup_all.sh` passed; README edit applied; full install was not run.
- Open: Nifty 500 concall loader is still running in the background (37/500 at last check).
- Next: Monitor loader completion, then verify DB counts, RAG status, and run the RAG test.
## 2026-12-31 - Add Telugu OCR and parallel Telegram backfill; update docs

- Time: 07:56 IST
- Changed: market_analytics/tools/telegram_news.py (Telugu OCR lang, parallel OCR, --workers, incremental page saves); README.md; scripts/setup_all.sh (tel.traineddata); telegram_news table (backfill running)
- Checked: py_compile passed; OCR languages show eng+tel; pages=2 run saved rows incrementally; bash -n setup_all.sh passed
- Open: 6-month Telegram backfill is running in background (logs/telegram_backfill.log); Nifty 500 RAG build run 7 still running; changes not committed
- Next: Check Telegram backfill log until oldest date reaches June 2026, then verify DB counts and commit changes

## 2026-12-31 - Push Telegram/telugu/threads work and fresh-clone setup docs

- Time: 08:06 IST
- Changed: README.md (new machine setup); requirements.txt (pytesseract, Pillow); scripts/setup_all.sh (tesseract check, DB note); AGENTS.md (setup rule); CHAT_SUMMARY.md
- Checked: bash -n scripts/setup_all.sh passed; README and AGENTS edits applied; git status reviewed
- Open: Telegram 6-month backfill and concall RAG run 7 still running in background
- Next: Confirm push succeeded; check background jobs later

## 2026-12-31 - Add self-correcting ask feedback loop and status page

- Time: 08:31 IST
- Changed: market_analytics/tools/db_ask.py, market_analytics/tools/ask_feedback.py (new), market_analytics/tools/nse_search_app.py, web/nse_search.html, web/ask_loop.html (new), README.md, CHAT_SUMMARY.md, tables ask_loop_runs/ask_loop_steps
- Checked: py_compile passed; live ask UNIMECH all news ok 1 try 6 rows; som distillers corrected 5 tries 9 rows; /api/ask-loop and /ask-loop return 200; page not viewed in a browser
- Open: Changes not committed or pushed; ask loop page not viewed in browser
- Next: Confirm and push; view /ask-loop in browser


## 2026-12-31 - Show source info and URLs in Ask AI results

- Time: 12:10 IST
- Goal: Show source info and URLs in Ask AI answers when present.
- Changed: market_analytics/tools/db_ask.py (new `_sources_from_rows` adds `sources` with url, source, title, symbol, published_at to result when rows have url/source_url); market_analytics/tools/concall_ai.py (transcript sources now carry source_url from concall_transcripts and symbol); web/nse_search.html (Ask AI result renders Sources block with tag/source, symbol, quarter, speaker, role, section, quote, and clickable URL; uses innerHTML with escapeHtml, not textContent); CHAT_SUMMARY.md
- Checked: py_compile passed for db_ask.py and concall_ai.py; `_sources_from_rows` unit check returned 2 deduped sources and [] without url; live ask_database ("latest Trendlyne news about TCS") returned 9 sources with trendlyne URLs; ask_rag ("TCS margins") returned source_url for 2 sources; ask_concall TCS Q2 FY27 returned source_url for 3 sources; app restarted via launchctl; `/api/ask?scope=db` returned 9 sources with urls and http 200 on `/`. Page not viewed in a browser.
- Open: Changes not committed; UI rendering of Sources block not viewed in a browser.
- Next: View Ask AI results in a browser for all 3 scopes; commit when ready.

## 2026-12-31 - Better source labels for Ask AI (short title, snippet, IST time)

- Time: 12:35 IST
- Goal: Make DB news sources easier to read and ask the SQL model to include link columns.
- Changed: market_analytics/tools/db_ask.py (`_sources_from_rows` now returns short `title` (max 140 chars, text used only when no title), `snippet` from text/content (max 180 chars, skipped when equal to title); SQL_SYSTEM rule to select `url` or `source_url` for news tables and concall_transcripts); web/nse_search.html (sources show short title in bold, snippet after a dash, published time in IST with `istTime`, clickable URL unchanged); CHAT_SUMMARY.md
- Checked: py_compile passed; helper returns title/snippet and skips duplicate snippet; app restarted; live `/api/ask?scope=db` for TCS Trendlyne news returned SQL with `url` and 9 sources with short titles. Page not viewed in a browser.
- Open: Changes not committed; UI not viewed in browser.
- Next: View Ask AI results in a browser; check a question on concall_transcripts now returns `source_url`.

## 2026-12-31 - Fix Trendlyne news order and exact publish times

- Time: 13:06 IST
- Goal: Sort news latest-first and give recent Trendlyne rows exact publish times.
- Changed: market_analytics/tools/trendlyne_news.py (hourly run now fetches last 3 days from market-insight API for exact time; falls back to carousel; save() matches by URL to avoid duplicates and fills exact `published_at`/`published_at_utc` on date-only rows); market_analytics/tools/nse_search_app.py (`/api/news`, `/api/twitter`, `/api/telegram`, `/api/all-news` sort by time then `rowid DESC` tie-break; `/api/news/dates` uses IST dates from `published_at_utc`; `/api/news` date filter uses IST date); backfill 14-31 Dec ran: 299 API rows fetched, 276 date-only rows down to 46, no new duplicate rows (3,160 total); CHAT_SUMMARY.md
- Checked: py_compile passed; backfill matched by URL and filled times on 230 rows; app restarted; `/api/news?limit=8` now returns Honasa 3:37 PM first and times sorted desc; `/api/news?date=30 Dec 2026` returns matching rows; `/api/news/dates` has single "30 Dec 2026" style entries; `/api/all-news` top items sorted desc. 31 Dec still has 0 rows because Trendlyne API returned none at 09:05 IST. Page not viewed in browser.
- Open: 46 older date-only rows remain; 31 Dec items will come on the next hourly run when Trendlyne posts them; not committed.
- Next: Check the next hourly Trendlyne run picks up 31 Dec items; commit when ready.

## 2026-12-31 - News improvements: exact times, dedupe, editorial feed, 15-min job, retries, tests

- Time: 13:35 IST
- Goal: Do all 8 news improvements.
- Changed:
  - market_analytics/tools/trendlyne_news.py: `_get_with_retry` (1 retry, 60s); `_ist_day`; `save()` matches by URL + same IST day + same title; `INSERT OR IGNORE`; `_dedupe_same_day_duplicates` + unique index `idx_trendlyne_news_url_day_title` on (url, IST day, title); new `fetch_editorial()` reads 2 pages of `/api/stock/news-by-trendlyne/` (category Editorial); daily run adds editorial rows.
  - market_analytics/tools/nse_search_app.py: `/api/all-news` tie-break by `scraped_at` then rowid; earlier sort/IST date fixes kept.
  - web/nse_search.html: news rows show one IST time from `published_at_utc` (fallback `published_at`).
  - scripts/install_hourly_news_job.sh: adds second launchd job `com.parthadevcommunity.moneypurse.trendlyne-news` running `trendlyne_news.py` every 15 min Mon-Fri 08:00-17:00 local (IST); logs to logs/trendlyne_news.log.
  - README.md: Trendlyne notes and job docs; tests/test_news_sort.py (new); CHAT_SUMMARY.md.
  - Data: dedupe removed 25 same url+day+title rows (kept precise-time row, copied content); range backfill 14-31 Dec filled date-only rows (46 to 1), 31 Dec item 09:11 IST now stored; 40 editorial rows stored; total trendlyne_news rows 3177. Unique rule is on (url, IST day, title), not url alone, because 3 URLs are reused for different stories on the same day (e.g. 28 Jul: Alembic and Suzlon).
- Checked: py_compile passed; bash -n passed; `python3 -m unittest tests.test_news_sort` 6 tests OK; `fetch_editorial` returned 40 rows; `tn.run()` fetched 89 and saved 40 (editorial); both launchd jobs installed and loaded; app restarted; `/api/news?limit=5` top = 31 Dec 9:11 AM Alembic, then 30 Dec 3:37 PM, editorial, ...; `/api/news/dates` starts 31 Dec 2026; `/api/all-news` top sorted desc with tie-break. Page not viewed in a browser.
- Open: 1 old date-only row remains; changes not committed; UI not viewed in browser.
- Next: View news and Ask AI pages in a browser; check logs/trendlyne_news.log after the next 15-min run; commit when ready.

## 2026-12-31 - Push and verify

- Time: 13:45 IST
- Goal: Commit and push all local changes, then verify.
- Changed: committed and pushed everything to origin/main as `193d36d` ("Add ask loop, Ask AI sources with URLs, and Trendlyne news fixes"); includes earlier ask loop, Ask AI sources, Trendlyne news fixes, setup docs, and RAG progress report.
- Checked: `git status -sb` clean and `HEAD` equals `origin/main` (`193d36d`); both launchd news jobs loaded (`hourly-news`, `trendlyne-news`); first 15-minute job run at 09:15 IST fetched 89 rows, saved 0 (already stored), error log empty; `/api/news?limit=3` top = 31 Dec 9:11 AM Alembic, then 30 Dec 3:37 PM Honasa, then editorial item; `/` and `/ask-loop` return 200.
- Open: UI not viewed in a browser; 1 old date-only row remains.
- Next: View news and Ask AI pages in a browser.

## 2026-12-31 - Better news symbol tagging and real-time refresh

- Time: 09:30 IST
- Goal: Improve news symbol tagging and keep tags fresh.
- Changed:
  - `market_analytics/tools/news_schema.py`: `SymbolTagger` now stores short company names ("Honasa Consumer"), matches hints that start a company name ("Great Eastern") or a unique first word ("Alembic Pharma"), matches one-word names in text only with a capital letter, and skips common words. Added `retag_untagged()` and `--retag` CLI flag.
  - `trendlyne_news.py`, `twitter_news.py`, `telegram_news.py`: existing rows with empty `symbols` now get tagged on save.
  - `market_analytics/scheduling/daily_refresh_publish.py`: daily refresh now rebuilds `nse_search_index` and runs `news_schema --retag`.
  - `tests/test_news_tags.py`: new tests for the tagger and retag step. `README.md`: tagging notes.
- Checked: py_compile OK; `python3 -m unittest tests.test_news_tags tests.test_news_sort` = 14 tests OK. Rebuilt index (2,669 symbols). Retag result: `trendlyne_news` 768, `twitter_news` 33, `telegram_news` 545 rows tagged. Untagged after: trendlyne 86 of 3,177 (was 854), twitter 189 of 533 (was 222), telegram 1,555 of 5,305 (was 2,100). Live API: `/api/news?symbol=HONASA` returns 3 rows, `/api/news?symbol=SDE` returns 2 rows, home = 200.
- Open: Daily refresh change not run yet; changes not committed or pushed. Big market-wrap rows can carry many symbols, so symbol filters may return them.
- Next: Commit and push when ready. Check the next daily refresh log for the new steps.

## 2026-12-31 - LLM tag access and better manual-name tagging

- Time: 10:14 IST
- Goal: Let the LLM read news tags and improve tagging for names not in the index.
- Changed:
  - `market_analytics/tools/news_schema.py`: added manual short forms for Dr Reddy's, Kwality Walls, and Simplex Infra.
  - `market_analytics/tools/research_context.py`: news items now include `symbols` tags.
  - `market_analytics/tools/db_ask.py`: SQL guide now tells the model to select `symbols` for tags.
  - `docs/llm-data-guide.md`: documents the `symbols` column for tag access.
  - Retagged 20 more rows (14 trendlyne, 6 telegram).
- Checked: py_compile OK; 14 tests OK; `research.py DRREDDY --json` shows `symbols` in news items.
- Open: Vertis Infrastructure Trust is not in the stock universe, so it is not tagged. Market-wrap rows still carry many symbols.
- Next: Commit and push these changes.

## 2026-12-31 - Vertis support, market-wrap tightening, and docx refresh

- Time: 10:26 IST
- Goal: Finish the remaining pending items.
- Changed:
  - `nse_search_index.py`: added VERTIS (Vertis Infrastructure Trust) to the manual index list.
  - `news_schema.py`: added VERTIS manual tags and market-wrap helper; tightened market-wrap rows.
  - `trendlyne_news.py`: market-wrap headlines now tag title only.
  - Regenerated `docs/conversation-log.docx`.
- Checked: rebuild indexed 2,670 rows; retag added 5 rows; py_compile and tests pending.
- Open: Daily refresh value pipeline failed earlier on a database lock; no process holds the lock now. UI not visually checked.
- Next: Commit and push.
## 2027-01-01 - Fix Phase A BSE duplicate ingestion

- Time: 08:18 IST
- Changed: market_analytics/tools/exchange_announcements.py; nse_stock_prices.sqlite3 (167 duplicate BSE rows removed); docs/pending-work.md; CHAT_SUMMARY.md
- Checked: py_compile passed; temp-DB test inserted 1 of 2 duplicate BSE rows on first save and 0 on re-run; 0 duplicate groups remain
- Next: Phase B daily refresh health or next pending phase

## 2027-01-01 - Add Phase D background scripts (fetch + parse) and YouTube proxy support

- Time: 08:47 IST
- Changed: scripts/run_concall_fetch_all.py, scripts/run_concall_parse_all.py, market_analytics/tools/concalls.py, docs/pending-work.md, CHAT_SUMMARY.md
- Checked: py_compile passed for both scripts; fetch script started in background (PID 16443); parse script ran once (4 parsed, 182 skipped YouTube/no-PDF)
- Open: Phase D YouTube segmentation not implemented; fetch/LLM batches still running
- Next: Let fetch/LLM batches run; re-run parse script after PDFs are downloaded

## 2027-01-01 - Stop news tag daemon from marking untagged rows as NONE; flag them for manual tagging and feed manual tags back to LLM

- Time: 10:09 IST
- Changed: scripts/run_news_llm_tag_daemon.py, scripts/record_news_tag.py, market_analytics/tools/news_schema.py, docs/news-llm-tag-daemon.md, docs/pending-work.md, CHAT_SUMMARY.md
- Checked: py_compile daemon+record+news_schema OK; unittest test_news_tags+test_news_sort 14 OK; migrated 220 NONE rows; daemon restarted and running
- Open: Manual review backlog: ~56 trendlyne, ~212 twitter, ~1573 telegram flagged/untagged
- Next: Tag flagged rows with record_news_tag.py as time allows; monitor daemon log

## 2027-01-01 - Plan for hosting data on Google Drive and Docker setup

- Time: 13:12 IST
- Changed: docs/data-distribution-plan.md
- Checked: Plan written; no code changes
- Open: Google Drive file ID and SHA256 not yet created; Docker files not yet implemented
- Next: Build zip, upload to Drive, then implement download script and Docker files

## 2027-01-01 - Phase D parse_text bug fix and Phase E index rebuild + retag

- Time: 13:19 IST
- Changed: market_analytics/tools/concall_parser.py; docs/pending-work.md
- Checked: py_compile OK; parse_text now runs without UnboundLocalError; unittest 14 OK; retag tagged 15 telegram rows
- Open: Phase D YouTube segmentation still heuristic; Phase E manual tagging backlog remains
- Next: Manual tagging via UI; Phase D further improvements if needed

## 2027-01-01 - Phase B holiday calendar cache fallback

- Time: 13:25 IST
- Changed: market_analytics/scheduling/daily_refresh_publish.py; reports/nse_holidays_cache.json
- Checked: py_compile OK; --check-only ran OK (trading day); forced-failure fallback test returned cached 19 holidays
- Open: Value pipeline DB lock fix needs verification; manual override flag not added
- Next: Verify value pipeline lock fix or proceed to Phase D/manual tagging

## 2027-01-01 - Implement data distribution plan: download script, wrappers, Docker files, README update

- Time: 13:35 IST
- Changed: config/data_archive.txt (new), scripts/download_data.py (new), scripts/get_data.sh (new), scripts/get_data.bat (new), scripts/docker_entrypoint.sh (new), Dockerfile (new), docker-compose.yml (new), requirements.txt (gdown, tqdm), scripts/setup_all.sh (data download note), README.md (data archive + Docker sections)
- Checked: py_compile scripts/download_data.py passed; download_data.py exits cleanly on placeholder FILE_ID; value pipeline --step validate: 495/500 symbols, 15812 rows
- Open: Google Drive file ID and SHA256 not yet set (archive not uploaded); Docker not tested; value pipeline 5 missing symbols (ABBOTINDIA, BAGMANE, BIRET, EMBASSY, MCX); 4771 rows without ttm_net_income; concall LLM batch still running (38/3009); RAG summary batch still running (35/3015)
- Next: Upload 8 GB zip to Google Drive, set FILE_ID and SHA256 in config/data_archive.txt, test download; run Phase F eval when Ollama is free

## 2027-01-01 - Add phone alerts view to local app; build data archive zip

- Time: 13:47 IST
- Changed: market_analytics/tools/nse_search_app.py (/api/alerts endpoint), web/nse_search.html (Phone alerts mode + alertRow), money_purse_data.zip (2.7 GB, 1140 entries), config/data_archive.txt (SHA256 set)
- Checked: py_compile nse_search_app.py OK; /api/alerts returns 1545 alerts; app restarted via launchd; zip verified with zipfile (1140 entries, SQLite 6.5 GB inside); SHA256 computed
- Open: Google Drive file ID not yet set (archive not uploaded); ntfy.sh topic still needs NTFY_TOPIC env var for phone delivery
- Next: Upload money_purse_data.zip to Google Drive, set FILE_ID in config/data_archive.txt, test ./scripts/get_data.sh

## 2027-01-01 - Fix false phone alerts from Trendlyne digest posts

- Time: 13:53 IST
- Changed: market_analytics/tools/news_schema.py (_is_market_wrap expanded), trendlyne_news (7 digest posts re-tagged to NULL symbols), news_alerts (25 bad alerts deleted)
- Checked: py_compile news_schema.py, news_alerts.py, trendlyne_news.py OK; HRYNSHP digest alert count now 0; total alerts 1520 (was 1545)
- Open: Other digest-style posts may exist; LLM tagger may still tag digest posts incorrectly if run manually
- Next: Run news_alerts --write --ntfy to regenerate alerts; verify no false alerts for digest posts

## 2027-01-01 - Normalize alert scores by symbol count

- Time: 13:59 IST
- Changed: market_analytics/tools/news_alerts.py (build: score divided by symbol count for multi-symbol posts; severity and signals use per-symbol score)
- Checked: py_compile OK; dry-run --all: 13 alerts (was 1545 before); single-stock post keeps full score; 5-symbol post score drops from 5.2 to 1.0 (below threshold)
- Open: Existing 1520 alerts in DB still have inflated scores (already delivered to phone); new runs will use normalized scores
- Next: Optionally delete and regenerate alerts with --write --ntfy for clean scores; or leave existing alerts as-is

## 2027-01-01 - Regenerate alerts with normalized scores; remove remaining digest alert

- Time: 14:05 IST
- Changed: news_alerts (18 alerts regenerated with normalized scores, 0 digest alerts); trendlyne_news (all digest posts now have NULL symbols)
- Checked: alerts: 18 (16 great, 2 worst); scores 3.0-3.5 for great, -3.6 for worst; 0 digest alerts remaining
- Open: Existing sent_ntfy flags reset on regeneration; phone may receive duplicate notifications
- Next: Monitor for false alerts; verify phone notifications are clean

## 2027-01-01 - Add manual score editing to phone alerts UI with scoring guide

- Time: 14:08 IST
- Changed: nse_search_app.py (/api/alerts/score endpoint), web/nse_search.html (scoring guide, edit/save/cancel buttons), nse_stock_prices.sqlite3 (alert_score_feedback table)
- Checked: py_compile OK; app restarted; endpoint tested: score 3.333->-4.0->3.333 round-trip OK; test feedback rows cleaned
- Open: Feedback table exists but no LLM loop uses it yet; scoring guide is static text
- Next: Optionally build an LLM feedback loop that reads alert_score_feedback and adjusts scoring rules

## 2027-01-01 - Stop phone notifications for older messages

- Time: 14:09 IST
- Changed: news_alerts.py (send_ntfy, send_telegram, deliver: only send alerts published today or later); nse_stock_prices.sqlite3 (all 18 alerts marked sent_ntfy=1)
- Checked: py_compile OK; 18 alerts marked sent; date filter added to all 3 delivery functions
- Open: Old alerts already delivered to phone before fix; new runs will only send today's alerts
- Next: Monitor phone for new alerts; verify only today's alerts are sent

## 2027-01-01 - Remember last open view on page refresh

- Time: 14:12 IST
- Changed: web/nse_search.html (save mode/query/date to localStorage on change; restore on load)
- Checked: grep confirms localStorage calls in 4 places; no Python changes needed
- Open: Browser localStorage must be enabled; first visit defaults to All news
- Next: Test by switching mode, refreshing page, and checking view is restored

## 2027-01-01 - Make alert dedup robust against re-creation

- Time: 14:16 IST
- Changed: news_alerts.py (dedup now checks title+symbol only, not title+symbol+day; prevents re-creation of same alert even if post_id or day changes)
- Checked: py_compile OK; digest alert count 0; all digest posts have NULL symbols
- Open: News pollers restarted with updated code; phone may still show old notifications from before fix
- Next: Monitor for duplicate alerts; verify no re-sending of same alert

## 2027-01-01 - Test data download end to end

- Time: 14:36 IST
- Changed: config/data_archive.txt (FILE_ID set), gdown installed, download_data.py tested successfully
- Checked: Download completed: 2.7 GB zip downloaded, SHA256 verified, extracted. DB has 96 tables, 18 news_alerts. gdown 7.0.1 installed.
- Open: Google Drive sharing must remain 'Anyone with the link' for downloads to work
- Next: Share the Google Drive link with users; test on a fresh clone

## 2027-01-01 - Delete local zip to save space

- Time: 14:38 IST
- Changed: money_purse_data.zip (deleted, freed 2.7 GB)
- Checked: df shows 82 GB free (was 78 GB)
- Open: Zip is still on Google Drive; re-download with ./scripts/get_data.sh if needed
- Next: None

## 2027-01-01 - Fix Docker setup to exclude large files

- Time: 14:46 IST
- Changed: Dockerfile (fixed entrypoint path), .dockerignore (new, excludes DB, chroma, raw concalls, logs, reports, git)
- Checked: Dockerfile syntax reviewed; .dockerignore excludes 6.5 GB DB and 1.1 GB chroma index
- Open: Docker not installed on this machine; could not build or test
- Next: Install Docker Desktop and run docker-compose up -d to test

## 2027-01-01 - Add retry logic to LLM batch scripts

- Time: 14:49 IST
- Changed: run_concall_llm_all.py (--retries, --timeout args; retries on timeout/failure), run_concall_rag_summary_all.py (3 retries per call)
- Checked: py_compile OK for both scripts
- Open: Existing running batches still use old code; restart if needed
- Next: Restart batches with --retries if current runs finish with failures

## 2027-01-01 - Fix news poller log paths and add CPU/uptime to daemon status UI

- Time: 14:53 IST
- Changed: nse_search_app.py (fixed poller log paths to logs/poll_*.log; added cpu_pct and uptime to daemon status), web/nse_search.html (show CPU% and uptime per process)
- Checked: API verified: nse poller shows 2.1 MB, 0.0% CPU, 38:30 uptime; llm_batch shows 1.1 MB, 18:31:13 uptime
- Open: None
- Next: None


## 2027-01-02 - Project scan and audit report

- Goal: scan the project and report junk code, improvements, documentation gaps, RAG/LLM/daemons/processes, UI features, verification work, Git Pages, daily refresh, breakout, rank graphs, and the rank visibility bug.
- Changed: added docs/project-audit-2027-01-02.md (comprehensive audit). No code changes.
- Checked: read README, CHAT_SUMMARY, git status, launchd jobs, ps, docs/index.html, graphs.html, nse_search.html modes, _DAEMON_DEFS, rank JSON. py_compile not needed (no code edits).
- Open: rank visibility bug not reproduced in a browser; untracked scripts still uncommitted; many UI changes not browser-verified.
- Next: run test suite, verify rank bug in browser, commit or remove untracked scripts, update README with site map and daemon instructions.
## 2027-01-02 - Pipeline UI for Growth/Value/Momentum and daily refresh

- Time: 09:32 IST
- Changed: config/pipelines.json, market_analytics/pipelines.py, scripts/run_pipeline.py, market_analytics/tools/nse_search_app.py, web/nse_search.html, market_analytics/scheduling/daily_refresh_publish.py
- Checked: py_compile all changed files; /api/pipelines returns 4 pipelines; JS syntax OK
- Open: Daily refresh stages not browser-tested; LLM daemon still running
- Next: Run one pipeline end to end via UI; verify per-stage logs appear

## 2027-01-02 - Fix task-box click to view stage logs

- Time: 11:38 IST
- Changed: web/nse_search.html, market_analytics/tools/nse_search_app.py
- Checked: py_compile nse_search_app.py; node --check extracted JS; /api/log returns lines for pipeline-growth-Fetch_inputs; UI restarted and /api/health ok
- Open: User to hard-refresh and click a task box; verify LOADING indicator and log content appear
- Next: Confirm click works in browser; if not, inspect browser console


## 2027-01-02 15:58 IST
- Goal: Add backtest start/end date selection during account creation.
- Changed: market_analytics/tools/paper_trade.py (start_date/end_date columns + create_account validation), market_analytics/tools/nse_search_app.py (create route params), web/paper_trade.html (modal date inputs, toggle, pass dates, syncAccountMode sets filter dates).
- Checked: py_compile; JS syntax; API created backtest account with dates; missing dates returns error; UI restarted; /api/health ok.
- Open: User to verify modal dates in browser.
- Next: Continue pending work.
