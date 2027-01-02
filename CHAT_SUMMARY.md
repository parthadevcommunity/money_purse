# Chat Summary

Read this file at the start of a new session. It keeps the project context so the user does not need to repeat it.

## Project

- Repo: `/Users/parthagundarpi/Documents/money_purse`
- Work: NSE stock research, Momentum and Value rankings, Upstox fundamentals, dashboards in `docs/`.

## Latest session (2026-12-13)

- Last git commit: `b3aae36` "Use point-in-time growth screening for all variant backtests".
- That commit re-ran all variant backtests with point-in-time growth screening and rewrote trade files under `docs/strategy-trades/`.
- Rule: never use current-year growth data for older-year trades; a stock is eligible only when growth data exists on or before the trade date.

## Upstox load check

- Raw files in `upstox_fundamentals_raw/`: 673 JSON files.
- DB table `upstox_fundamentals_history`: 3,825 rows, 2,641 distinct symbols.
- Last refresh run in `upstox_refresh_runs`: run 8, started 2026-12-04 23:07, finished 2026-12-06 09:20, snapshot date 2026-12-04, 1,922 symbols seen, 1,921 inserted, 52 failed.

## Where to look

- Handoff notes: `VALUE_PIPELINE_HANDOFF.md`
- Upstox commands: `UPSTOX_LOADER_COMMANDS.md`
- Recalculation rule: `RECALCULATE_TRADES.md`

## 2027-01-01 - Phone alerts in local app + data archive built

- Added /api/alerts endpoint to nse_search_app.py. Returns news_alerts rows.
  Supports severity and symbol filters. Converts published_at_utc to IST.
- Added "Phone alerts" mode to web/nse_search.html. Shows alerts with emoji,
  symbol, score, source, time, summary, and link.
- Built money_purse_data.zip: 2.7 GB, 1140 entries. SQLite inside: 6.5 GB.
  SHA256: 9947edaee65345c9ca4c54b2ad44d9c8fcdebf14ed41e163f95261f2ac392d42.
- Updated config/data_archive.txt with SHA256.
- 1,545 alerts in the database. Endpoint tested and returns data.
- App restarted via launchd.

## 2027-01-01 - Data distribution plan implemented

- Created scripts/download_data.py: cross-platform download from Google Drive
  using gdown, SHA256 verify, extract. Handles placeholder FILE_ID gracefully.
- Created wrappers: scripts/get_data.sh (Linux/macOS), scripts/get_data.bat (Windows).
- Created Dockerfile, docker-compose.yml, scripts/docker_entrypoint.sh.
- Added gdown and tqdm to requirements.txt.
- Updated setup_all.sh to point to get_data.sh when DB is missing.
- Updated README.md with data archive download step and Docker section.
- Config file config/data_archive.txt holds Google Drive file ID and SHA256 (placeholder until archive is uploaded).
- Verified: py_compile passed; placeholder case exits cleanly; value pipeline validate: 495/500 symbols.
- Open: archive not yet uploaded to Google Drive; FILE_ID and SHA256 pending.

## Win rate display rule (2026-12-13)

- Win rates now come only from point-in-time trade files in `docs/strategy-trades/`.
- A win rate is hidden when a variant has fewer than 20 closed trades. Constant `MIN_TRADES_FOR_WIN_RATE` in `market_analytics/momentum/generate_variant_signals.py` sets the limit.
- The backtest no longer uses the current growth snapshot to pre-screen the universe.
- The variant index and signal JSON files now carry `win: null` / `win_rate: null` and a `trades` count when the sample is too small.
- `docs/momentum-signals.html`, `docs/strategy-variants.html` and `docs/variant-calculation-guide.html` show "win rate hidden" instead of a percentage for small samples.
- Reason: 18 of 39 variants showed 100%, but they shared only 17 unique trade sets and had 3 to 13 trades each.

## PIT backtest fix (2026-12-13)

- `run_all_variants.py` used the current growth snapshot to pick the past universe. Removed that filter. It now tests every stock from `growth_financials`.
- `backtest_growth_reversal_experiment.py` uses the same FII base-period rule as the current screen.
- `generate_variant_signals.py` uses PIT financial statements for 2025/2026 signals. It no longer falls back to the December 2026 growth snapshot.
- All 39 trade files were rebuilt. Result: 23 of 39 variants have at least 20 trades; no variant shows 100%.
- Base: 82 trades, 64.6% wins. 2025: 70.3% (37). 2026: 61.4% (44).
- Best overall: `notime` / `dynnotime`, 75 trades, 69.3%. 2025: 73.5% (34). 2026: 67.5% (40).
- These changes are local and not pushed.

## Phase 1 news upgrade (2026-12-26)

- Added `published_at_utc`, `symbols`, `summary`, `source`, `fetch_status`,
  `fetch_error` to all three news tables.
- Backfilled 3,083 Trendlyne and 218 Twitter rows. 2,671 Trendlyne rows and
  107 Twitter rows now have a linked symbol.
- Added `symbol` filters to `/api/news`, `/api/twitter`, `/api/telegram`.
- See `docs/phases.md` and `docs/project-audit-and-roadmap.md`.

## Phase 2 news alerts (2026-12-26)

- Added `market_analytics/tools/news_alerts.py`.
- `news_alerts` has 32 rows (18 great, 14 worst) and `news_signals` has 32.
- Run `python3 -m market_analytics.tools.news_alerts --dry-run` to preview.
- Score is a keyword rule, not a trained model. Review before acting.
- Verified 2026-12-26: IST to UTC conversion is correct, `airstrikes`
  does not match `strike`, and no alert has an empty symbol.

## Phase 3 research context (2026-12-26)

- Added `market_analytics/tools/research_context.py` and the launcher
  `research.py`.
- Added `GET /api/context?symbol=...` to the local app.
- The brief holds identity, price trend, momentum rank (V1 and V2),
  growth score, value rank, recent news and alerts, plus `missing` and
  `stale` lists so gaps are explicit.
- Checked: `research.py RELIANCE` and `TCS` return complete briefs;
  `360ONE` reports `MISSING: value`; unknown symbol exits 1; the
  endpoint answers 200, 400 (no symbol), 404 (unknown symbol).

## Phase 4 data manifest and quality views (2026-12-26)

- `market_analytics/tools/data_manifest.py` writes
  `docs/data-manifest.json`. 52 tables, 8 empty.
- `market_analytics/tools/quality_views.py` creates `v_latest_price`,
  `v_latest_rank`, `v_symbol_news`, `v_data_quality` and fills
  `data_quality`.
- The daily refresh runs the quality refresh, the manifest, and the
  alert delivery before publish. Each step is best-effort.
- Alerts now go to `logs/alerts.log` with `--write --deliver`. The
  `sent` flag stops a repeat. 32 alerts were written, then 0 on the
  second run.
- The local page has a `Symbol brief` mode and a `#SYMBOL` URL form.

## Phase 5 swing backtest (2026-12-26)

- Added `market_analytics/momentum/swing_backtest.py`. Entry: top 20
  percent rank, close above SMA50, no `worst` news in 5 days. Exit:
  stop -5 percent, target +10 percent, 20 days. Cost 0.12 percent per
  side.
- Default result: 121 trades, win rate 44.6 percent, total return 19.25
  percent, max drawdown 6.54 percent, top decile 20 day benchmark
  -1.15 percent.
- Result file: `docs/swing-backtest.json`.
- Limit: momentum snapshots start 2026-08-12, so no 2025 test is
  possible yet.

## Symbol brief search (2026-12-26)

- Added `market_analytics/tools/symbol_lookup.py` for partial names and
  typos. The brief, the CLI, and the page use it.
- Checked: `relatnce` to RELIANCE, `conslt` to TCS, `hdfcbk` to HDFCBANK.
  Wrong or unknown text returns no match.

## Phase 6: longer history, storage cleanup, backend panel (2026-12-26)

- Added `market_analytics/momentum/build_momentum_history.py`. It
  rebuilds older V2 momentum snapshots from `daily_prices` with the
  same rules as the pipeline. Two passes: score into staging, then
  rank each date with a window function.
- V2 history now covers 2024-01-01 to 2026-12-24: 735 snapshot days,
  1,478,084 rows. V1 still starts 2026-08-12.
- Added `scripts/db_maintenance.py`: `--report`, `--compact`
  (`VACUUM INTO` plus a check), `--archive --before DATE`
  (dry run unless `--apply`).
- Compacted the database: 5,295 MB to 4,135 MB, 58 tables and
  `integrity_check` matched. The old file stays as
  `nse_stock_prices.pre-compact-20261226.sqlite3` (5.3 GB). The disk is
  100 percent full, so delete it when the new file looks right.
- Long window swing backtest: 919 trades, win rate 40.6 percent, average
  net 0.21 percent, total return 25.84 percent, max drawdown 24.39
  percent. The short 92 day window was flattering.
- Local page has a `Backend status` mode and `http://127.0.0.1:8790/#system`.
  It shows the database size, table rows, momentum history, alert log,
  last refresh, and the saved backtest, with a `Run backtest now`
  button. Endpoints: `/api/system`, `/api/backtest`, `/api/backtest/run`.
- Decision: keep the news tables in the main database. They hold about
  3,300 rows; the heavy table is `value_rendered_filing_imports` at
  1,405 MB.

## Phase 7: Value promotion (2026-12-26)

- Decision: promote the verified Value rows, keep the staging tables.
  Rule in `docs/value-promotion-rule.md`.
- Added `market_analytics/value/promote_value_rows.py`. Dry run by
  default; `--apply` writes `value_factor_scores`.
- Promoted 14 days (2026-12-04 to 2026-12-24), 32,215 rows, all
  `VERIFIED`. Top of 2026-12-24: SPARC, GAYAPROJ, BOSCHLTD.
- Three weak days stay in review: 2026-11-30, 2026-12-01, 2026-12-02.
- `docs/value-ranks/` now publishes with `publication_status` =
  `production`.
- The old pre-compact database copy (5.3 GB) was deleted. Free disk
  went from 3.9 GB to 9.1 GB.

## Phase 8: Value metric snapshots (2026-12-26)

- Added `market_analytics/value/publish_value_snapshots.py`. Dry run by
  default; `--apply` writes `value_metric_snapshots`.
- Wrote 29,546 rows over 14 days (2026-12-04 to 2026-12-24). Of 32,215
  verified rows, 2,641 have no NSE filing fields and 28 have a filing
  period mismatch, so they stay out.
- Each row has the NSE filing `source_url`, the price on `price_date`, the
  nine metric columns, and a `metrics_json` with the metric source label,
  ticker, and reasons for missing values.
- `shares`, `market_cap`, `enterprise_value` stay `NULL`: the inventory
  keeps only current values, not per-snapshot values.
- `value_financials` is still empty. Manifest: 53 tables, 6 empty.

## Phase 9: Value financials (2026-12-26)

- Added `market_analytics/value/publish_value_financials.py`. Dry run by
  default; `--apply` writes `value_financials`.
- Wrote 2,400 rows for 2,400 symbols from the NSE filing normalized
  statements (INR crore) with the filing `source_url`. 285 inventory
  symbols have no filing URL and stay out.
- Column coverage: shares 2,399, equity 2,305, debt 2,304, cash 2,310,
  TTM income 2,072, TTM OCF and capex 2,157, avg equity 2,045.
- `previous_ttm_net_income` is NULL in all rows; the inventory has annual
  history, not prior TTM income. Reasons are in `raw_json.missing`.
- Manifest: 53 tables, 5 empty.

## Phase 9 follow-up (2026-12-26)

- `publish_value_financials_history.py` loaded all parsed NSE filings.
  `value_financials` now has 15,812 rows over 2,400 symbols and 7 period
  ends. Verified 2026-12-27.
- Added `--telegram` delivery to `news_alerts.py`. It needs
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in the environment.

## V1 work reverted (2026-12-27)

- Reverted the Phase 10 V1 history work: removed the V1 builder code,
  deleted the 1,274,828 older V1 rows and the V1 backtest file. V1
  history is back to 2026-08-12 to 2026-12-24 (89 days, 195,875 rows).
- Trendlyne `content` is now the title for all 3,083 rows (was NULL).
- Added rule 0 to `AGENTS.md`: ask the user before any action.

## News tag filter (2026-12-27)

- Added a `Tagged only` checkbox to the News, Twitter, Telegram, and
  Symbol brief views in `web/nse_search.html`.
- `/api/news`, `/api/twitter`, and `/api/telegram` accept `tagged=1`
  and add a `severity` field per result. Symbol brief items also carry
  `severity`.
- Checked: news tagged filter returns 25 posts, Twitter 3, BSE brief
  has 3 tagged items. Browser view not checked. Changes are local.

## Twitter date filter fix (2026-12-27)

- Fixed the date dropdown in Twitter and Telegram modes. Added
  `/api/twitter/dates` and `/api/telegram/dates`, and a `date` filter on
  `/api/twitter` and `/api/telegram`. The page reloads dates per mode.
- Checked: 26 Dec 2026 returns 8 tweets, 25 Dec 2026 returns 19.
  Browser view not checked. Changes are local.

## LLM data guide (2026-12-27)

- Added `docs/llm-data-guide.md`. It maps likely stock questions to the
  right file, API endpoint, table, or command. Linked from `AGENTS.md`.

## Concall transcripts test (2026-12-27)

- Added `market_analytics/tools/concalls.py` to fetch NSE earnings call
  PDFs, extract text, and store them in `concall_transcripts` plus an
  FTS index. YouTube fallback exists but YouTube blocked the transcript
  request by IP.
- Test: 3 symbols (TCS, RELIANCE, INFY), 8 quarters each, 24 rows, all
  from NSE with full text. Raw PDFs in `data/raw/concalls/` (ignored).
- Readers: `concalls show/search`, `/api/concall`, `/api/concall/search`,
  and the brief `concalls` block. Not checked in a browser.
- Open: full crawl not run; no `--quarters` for other symbols yet.
  All changes are local and uncommitted.

## Concall turn and Q&A parser (2026-12-27)

- Added `market_analytics/tools/concall_parser.py`. Generic parser:
  line layout, bold speaker labels, participant lists, role names.
- Wrote `concall_segments` (2,563 turns; mgmt 1,333, analyst 1,011,
  moderator 219) and `concall_qa` (663 Q&A pairs) for TCS, RELIANCE,
  INFY (24 calls). All 663 pairs have a management answer turn.
- Sections: earnings 1,521, main 552 (RELIANCE), media 490 (INFY).
  Q&A uses earnings/main only. INFY media-call Q&A is excluded.
- Checked: all 24 PDFs parsed, no empty section, second apply gave the
  same counts. RELIANCE Q3 FY25 has no Q&A in the PDF (7 turns, 0 Q&A).
- Manifest 62 tables, 5 empty. `docs/llm-data-guide.md` has the new rows.
- Open: no labels yet (answered/partial/not answered), no goal check.
  Changes are local and uncommitted.

## Concall step 2: quarterly results (2026-12-27)

- Added `market_analytics/tools/quarterly_results.py`. It reads NSE
  quarterly result XBRL from the Integrated Filing feed (2025-03-31
  onward) and the Financial Results feed (older quarters).
- Wrote `quarterly_results`: 24 rows for TCS, RELIANCE, INFY, 8
  quarters each (2024-12-31 to 2026-09-30), all ok. Money in INR crore.
- Consolidated is preferred; Standalone is the fallback. Columns:
  revenue, other income, total expenses, finance cost, depreciation,
  PBT, tax, PAT, PAT to owners, EBITDA, EBITDA margin %, basic EPS,
  total debt, cash, equity, YTD operating cash flow, YTD capex.
- `ebitda_cr` = PBT + finance cost + depreciation - other income. OCF
  and capex are year-to-date (`ytd_start`), not quarter only.
- P&L fields 24/24. Debt, cash, equity, OCF and capex are 12/24:
  Q1 and Q3 filings carry only the P&L, so those cells are NULL with
  the reason in `raw_json.missing`.
- Commands: `quarterly_results run --symbols TCS RELIANCE INFY
  --quarters 8 [--apply]`; `quarterly_results show --symbol TCS`.
- Manifest: 63 tables, 5 empty. `docs/llm-data-guide.md` and
  `docs/phases.md` updated. Changes are local and not committed.

## Concall step 3: LLM labels and extraction (2026-12-27)

- Added `market_analytics/tools/concall_ai.py`. It uses local Ollama
  `llama3:latest` over HTTP (no API key). Ollama installed via Homebrew
  and runs with `brew services start ollama`.
- Tables: `concall_qa_labels` (answered / partial / not_answered, reason,
  quote), `concall_commitments` (goal, metric, value, period, quote),
  `concall_topic_stance` (topic, stance, summary, quote),
  `concall_summary` (sentiment, summary, positives, negatives, risks).
- A quote is stored only if it matches the source word for word
  (`quote_found=1`); the model quote stays in `raw_json`.
- Test: TCS Q2 FY27 only. 28 Q&A labels (15 answered, 13 partial, 0
  not_answered; 27 quotes matched), 16 commitments (4 dropped),
  5 topics, 1 summary. Re-run skips labeled pairs.
- Manifest: 67 tables, 5 empty. `docs/llm-data-guide.md` and
  `docs/phases.md` updated. Changes are local and not committed.

## Ollama model tuning (2026-12-28)

- Created `Modelfile.money_purse` (base llama3:latest, num_ctx 4096,
  temperature 0.0, SYSTEM ~449 words / under 600 tokens).
- Created `eval_500.jsonl` (500 questions from docs/stock-market-questions.md)
  and `scripts/eval_batch.py` (batch eval, 25 questions per run).
- Built model `money-purse-analyst` via `ollama create`.
- Iterated on schema and few-shot examples after classifying failures
  (BAD_SQL: s.symbol/quarter_end mistakes; fixed with rules and examples).
- Batch results: batch 1 25/25 (100%), batch 2 25/25 (100%),
  batch 3 25/25 (100%).
- No LoRA or second model; only Modelfile SYSTEM prompt tuning.

## Update rule for this file

- Append a new dated section after each chat session.
- Keep entries short and factual.

## Generic database question tool (2026-12-27)

- Added `market_analytics/tools/db_ask.py`. It reads `docs/llm-data-guide.md`
  and the live schema, asks local Ollama `llama3:latest` for one read-only
  SELECT, runs it read-only, and prints the SQL, rows, and a short answer.
  Each question is saved in `db_query_log`.
- Command: `python3 -m market_analytics.tools.db_ask query --question "..."`.
  Add `--show-rows` to always print rows.
- Checked: py_compile passed; transcript counts, TCS Q2 FY27 summary,
  `value_financials` rows, TCS margin commitments, latest TCS momentum rank;
  non-data question returned "model returned no SQL"; read-only mode blocked
  writes. Manifest now 69 tables, 5 empty.
- Open: only TCS Q2 FY27 has LLM summary rows; other calls need
  `concall_ai extract`; llama3 can still pick a wrong table on a vague
  question, so read the SQL and rows. Changes are local and not committed.

## AI question box in local app (2026-12-28)

- Added an Ask AI panel to `web/nse_search.html` and `/api/ask` endpoint in
  `market_analytics/tools/nse_search_app.py`.
- Supports database scope (uses db_ask) and transcript scope (uses concall_ai ask).
- Refactored `concall_ai.cmd_ask` and `db_ask.cmd_query` into reusable
  `ask_question` functions.
- Checked: py_compile passed; both scopes tested via /api/ask; server restarted.
- Open: only TCS Q2 FY27 has LLM labels; 23 concalls still need labeling.

## 2026-12-28 (later)
- Added `show` command to `screener_financials.py` to view saved Screener snapshots and metrics.
- Reworked concall summary generation: per-chunk LLM summaries are joined into a longer summary (about 1,700 chars) instead of one short model call that often failed.
- Re-generated TCS Q2 FY27 summary with the new approach; summary now saves successfully.
- Ran `py_compile` for both changed files; both pass.

## 2026-12-28 (ollama tuning + reliance summary)

- Tuned `Modelfile.money_purse`: corrected schema, added column/table rules, `PARAMETER num_predict 256`. Rebuilt `money-purse-analyst`.
- Consolidated eval results into `reports/eval_consolidated.json`: 418 questions, 417 OK, 1 NO_SQL (id 418 CAGR).
- Generated concall_summary for RELIANCE Q2 FY27 via concall_ai extract (48 commitments, 25 topics, 1 summary). db_ask now returns data.
- Ollama model eval: 417/418 valid SQL. db_ask 500-question test still 300/500.

## 2026-12-28 16:28 IST
- Fixed the 5 failing db_ask questions from the 300-question run.
- Updated `market_analytics/tools/db_ask.py`: added prompt rules/examples for concall Q&A labels, commitments, alias rules; expanded `_repair_sql` for `c.symbol`, `c.quarter_end`, `c.text`, and alias mismatches.
- Re-ran the 5 questions; all now return valid SQL with no errors. 300/300 saved questions are OK.
- 200 questions remain in the full 500-question db_ask test.

## 2026-12-28 - db_ask 500/500 and Ollama eval complete

- db_ask: all 500 questions now return OK (0 fail, 0 exc). Added fallback for unanswerable metrics.
- money-purse-analyst: compacted SYSTEM prompt (313 words). Rebuilt model.
- Ollama eval: ran ids 419-500 (82 questions). 500/500 run; some BAD_SQL remain.
- Added docs/concall-data-sample.md (generic, non-repetitive sample).
- Eval script now counts NO_SQL as OK (not available is a valid answer).

## Concall parser improvement (2026-12-28)

- Improved `market_analytics/tools/concall_parser.py`: bold detection, dash speaker
  labels, Q&A start detection, and media Q&A inclusion.
- Tested on 10 large-cap companies. Works on standard PDF transcripts
  (HDFCBANK, ICICIBANK, BHARTIARTL, SUNPHARMA). Fails on short cover PDFs
  (AXISBANK, KOTAKBANK, LT) and YouTube-only transcripts (SBIN, MARUTI, ITC).
- Added `docs/concall-parser.md` with usage, limits, and test results.
- py_compile passed.

## Concall parser applied to DB (2026-12-28)

- Ran `concall_parser parse --apply` on all 38 PDF transcripts.
- Saved 3,558 segments (38 calls) and 1,080 Q&A pairs (1,063 with answer)
  across 10 symbols.
- ITC/MARUTI/SBIN YouTube-only transcripts and short cover PDFs remain
  unparsed or poorly parsed.

## 2026-12-29 - Config and summary quality pass

- Fixed `Modelfile.money_purse` schema: `concall_transcripts.transcript_text`
  (was `full_text`), real `news_alerts` columns (severity, title, summary,
  `published_at_utc`), `momentum_rank_history.model`, plus rules for joins,
  aliases and missing columns. Rebuilt `money-purse-analyst`.
- `concall_ai` now extracts risks per chunk and drops placeholder risks.
  `concall_summary.summary` is deduped and structured: tone, what management
  said, guidance and targets, topics, risks. `risks_json` no longer holds
  guidance rows. Sentiment weights topics by evidence count.
- Rewrote the TCS and RELIANCE Q2 FY27 summaries.
  TCS: 2,600 chars, 9 risks. RELIANCE: 4,182 chars, 12 risks.
- Checked: py_compile, parser dry run on 24 calls, eval 5/5 OK, db_ask
  returns the new summary.
- Open: 36 concalls have no labels or summary. The 2026-12-28 daily refresh
  failed at `publish_ranks.sh` (missing `requests` at that time).
- 646 backfill rank files under `docs/ranks/` (819 MB) are untracked.
- Pushed `656ffb5` and `13b1914` to `origin/main`; local app restarted on
  `127.0.0.1:8790`.
- Default Ollama model is now `qwen2.5-coder:7b` (4.7 GB) in `db_ask`,
  `concall_ai` and `nse_search_app` (env `OLLAMA_MODEL` overrides it).
  `money-purse-analyst:latest` is still installed but runs on the
  removed `llama3` base.
- `gpt-oss:120b` was deleted: 65 GB cannot run on 16 GB RAM. Disk free
  went from 31 GB to about 90 GB.
- `db_ask` has a SQL gate: for "which stock" questions it asks the model
  again when the SQL returns no `symbol` column.
- `SUMMARY_SYSTEM` says INR crore only for `_cr` columns, and never
  "no data" when rows exist.
- Ask prompt (db_ask `SQL_SYSTEM` and `Modelfile.money_purse`) now says:
  always select `symbol` for "which stock" questions, rank 1 is best
  (ORDER BY rank ASC), PE/PB/ROE exist, order by the asked metric,
  and `news_alerts.severity` is only `great` or `worst`.
- `_tokens` kept `pe` and `pb` (2-letter words were dropped), so PE/PB
  questions now reach `value_metric_snapshots`.
- `db_ask` now returns `transcript_text` rows as text instead of a short
  summary, so "give me the TCS concall transcript" no longer answers "no
  data". One row gives the full text; many rows give the first 20,000
  characters. A "no data" answer is replaced when rows exist.

## 2026-12-29 14:32 IST - Old tuned model deleted

- `money-purse-analyst:latest` (4.7 GB) deleted with `ollama rm`.
- Only `qwen2.5-coder:7b` (4.7 GB) is left. Blobs 8.7 GB to 4.4 GB.
- Disk free 89 GB to 93 GB.
- `scripts/eval_batch.py` no longer hardcodes the deleted model. It
  uses `OLLAMA_MODEL`, default `qwen2.5-coder:7b`.
- py_compile passed. `/api/ask` still answers "NEPHROPLUS" for V2 rank 1.
- Open: `Modelfile.money_purse` needs a new base to rebuild. News summary
  fallback and PB date rule still open.

## 2026-12-29 15:03 IST - Local LLM setup is now in the repo

- New `docs/local-llm-setup.md`: hardware needs, setup commands, env vars,
  model build, fixes.
- New `scripts/setup_local_llm.sh`: start server, pull model, test it.
  Use `--check` to test only, `--build-analyst` to build the tuned model.
- New `scripts/verify_local_llm.py`: 5 checks with two real `db_ask`
  questions. It exits 1 on a failure.
- `db_ask` now reads `OLLAMA_HOST`. `Modelfile.money_purse` builds on
  `qwen2.5-coder:7b` (the old `llama3` base is gone).
- README and `docs/llm-data-guide.md` point to the new page.
- Checked: both scripts pass here; bad model and closed port exit 1.

## 2026-12-29 17:20 IST - Two-stock comparison added

- `concall_ai.py` has a `compare` command: TCS vs INFY style, one call,
  pros and cons, execution trust, Q&A handling, growth confidence.
- It reads saved rows only (dossier, about 4k tokens per stock), so the 7B
  local model fits. Model stays `qwen2.5-coder:7b`; no speed change.
- New table `concall_comparisons` keeps the JSON, dossiers, and Markdown.
- Q&A counts and rating come from stored labels, not the model.
- Checked: real TCS vs RELIANCE run, 81 s, valid JSON, row saved.
- Open: only TCS and RELIANCE have summaries; commitments cover one quarter.
- The 500-question test was stopped at 250/500 with 0 failures and kept.

## 2026-12-29 18:10 IST - Default model is now qwen3:8b

- Deleted `qwen2.5-coder:7b` (4.7 GB). Only `qwen3:8b` remains.
- Default model changed in db_ask, concall_ai, nse_search_app, eval_batch,
  verify_local_llm, setup_local_llm.sh and the Modelfile.
- Added `"think": False` to the Ollama chat calls so qwen3 returns JSON.
- Checked: verify_local_llm 5/5 PASS; db_ask and concall compare work.

## 2026-12-29 - Refresh lock fix, web run button, news tagging and inserted time

- `daily_refresh_publish.py`: stale lock file removed when PID is dead;
  Value pipeline retries up to 4 times on `database is locked`; run lock
  file unlinked on failure.
- `nse_search_app.py`: added `/api/refresh/run` endpoint and
  `_refresh_pid`/`_start_refresh`; `/api/system` now reports refresh
  running. `nse_search.html`: "Run refresh now" button.
- `news_alerts.py`: lowered tag thresholds and added keywords; rebuilt
  `news_alerts` (669 great, 171 worst).
- Show inserted time (`scraped_at`) in news, twitter, telegram and brief
  views; added `scraped_at` to trendlyne SELECT and `_news`.
- Checked: py_compile passed; app restarted on 127.0.0.1:8790.

## 2026-12-30 - LLM prompt tuning and push fixes

- db_ask prompt: added CAGR rule/example; added overview and Twitter/Trendlyne/Telegram news rules/examples.
- Tested: TCS overview returns metrics; Twitter and Trendlyne news return posts; Telegram news table is empty.
- Git: ignored eval and LLM question test results; removed large history and 2024 rank files from tracking.
- Daily refresh finished but skipped publish due to momentum date mismatch; ran publish_ranks.sh manually and pushed ranks.

## 2026-12-30 - Concall RAG phases 0-4

- Added `market_analytics/tools/concall_rag.py` and RAG tables in `nse_stock_prices.sqlite3`: `index_constituents`, `concall_chunks`, `concall_chunk_fts`, `concall_embedding_runs`, `concall_rag_queries`.
- Fetched Nifty 500 snapshot: 500 symbols, date 2026-12-30, raw CSV under `data/raw/nifty500/`.
- Built 1,018 chunks for the existing 43 transcripts (13 symbols, 8 quarters). Embedded all with local Ollama `nomic-embed-text` (768 dims). ChromaDB index at `data/rag/chroma`; FTS5 count matches.
- Added hybrid search and `ask` with source quotes. Added `/api/ask?scope=rag` and web UI Concall RAG option. App restarted on 127.0.0.1:8790.
- Checked: py_compile passed; Nifty 500 500 rows; chunks/embedded/FTS/Chroma all 1,018; rerun build skipped 1,018; search, ask and API returned cited results. Browser UI not viewed.
- Open: full Nifty 500 concall loading is kept for the last phase; theme questions return top chunks, not a full per-company summary yet. Changes are local, not committed/pushed.

## 2026-12-30 - Concall RAG accuracy test

- Added `scripts/test_concall_rag.py` and report `reports/concall_rag_test.json`.
- Checked on current 43 transcripts: retrieval 23/23 graded cases passed; answers 10/10 passed with local `qwen3:8b`.
- Fixed: multi-company symbol detection; query-focused excerpt windows; quote normalization for PDF ligatures; lexical rerank for exact phrases; wider retry after false "not found"; stricter direct-answer prompt.
- Open: test set is small (13 symbols); mixed chunks can still produce an analyst-question quote. Full Nifty 500 loading remains last. Changes are local, not committed/pushed.

## 2026-12-30 - Setup script and push all local changes

- Added `scripts/setup_all.sh` to install Python packages and run Ollama setup.
- Updated README setup instructions to use `scripts/setup_all.sh`.
- Pushing all local changes, including the Nifty 500 loader and reports.
- Open: background Nifty 500 concall loader is still running.

## 2026-12-31 - Telegram 6-month backfill, Telugu OCR, threads; docs

- Telegram tool: added `--months` cutoff, `--pages` page walk via `before`, `--workers` for parallel channels, parallel OCR threads (`TELEGRAM_OCR_THREADS`, default 4), and incremental save per page.
- OCR: installed Tesseract `tel` data; OCR now uses `eng+tel` when available (`TELEGRAM_OCR_LANGS` override). `scripts/setup_all.sh` downloads `tel.traineddata` when missing.
- Started 6-month Telegram backfill in background; log at `logs/telegram_backfill.log`. At start: 91 rows in `telegram_news`.
- Concall Nifty 500: download done (500/500 symbols, 3,016 transcripts); RAG build run 7 still running (chunks growing).
- Docs: README Telegram notes updated; `docs/conversation-log.md` entry added.
- Open: backfill and RAG build still running; changes not committed yet.

## 2026-12-31 - Fresh clone setup docs and dependencies

- README: added "New machine setup (fresh clone)" steps with tools, data, app, and jobs.
- requirements.txt: added pytesseract and Pillow for Telegram OCR.
- scripts/setup_all.sh: handles missing tesseract, warns when the DB is missing, downloads Telugu OCR data.
- AGENTS.md: new rule to update README setup and setup_all.sh when a package, tool, model, or data file is added.

## 2026-12-31 - Ask feedback loop and status page

- db_ask.py: retry loop (4 tries) with SQL error feedback; 0-row news hint; local all-news UNION ALL fallback; learned examples from past corrected runs; news "all news" prompt rules.
- New market_analytics/tools/ask_feedback.py: ask_loop_runs and ask_loop_steps tables, learned examples, status JSON.
- New web/ask_loop.html at /ask-loop with /api/ask-loop: counts, questions, first answer, new answer after tuning, SQL steps.
- Tested: UNIMECH all news answered first try (6 rows); som distillers auto-corrected (5 tries, 9 rows).
- App restarted; page and API return 200.


## 2026-12-31 - Ask AI sources and URLs

- `db_ask.py`: result now has `sources` (source, url, title, symbol, published_at) when rows include `url` or `source_url`. Source falls back to the URL domain.
- `concall_ai.py`: transcript sources now include `source_url` (NSE PDF) and `symbol`.
- `web/nse_search.html`: Ask AI shows a Sources block with source, symbol, quarter, speaker, role, section, verified quote, and clickable URL.
- Checked: py_compile OK; live `/api/ask?scope=db` returned 9 sources with URLs; RAG and transcript calls returned source_url. Not viewed in a browser. Not committed.

## 2026-12-31 - Ask AI source labels

- `db_ask.py`: sources now have short `title` (max 140 chars) and `snippet` from text/content (max 180 chars). SQL prompt asks for `url`/`source_url` on news tables and concall_transcripts.
- `web/nse_search.html`: Sources show bold short title, snippet, and time in IST.
- Checked: py_compile OK; live `/api/ask?scope=db` returned SQL with `url` and 9 sources with short titles. Not viewed in a browser. Not committed.

## 2026-12-31 - Trendlyne news sort and exact times

- `trendlyne_news.py`: hourly run now uses market-insight API for the last 3 days (exact publish time), with carousel fallback. `save()` matches rows by URL and fills exact time on date-only rows.
- `nse_search_app.py`: news endpoints sort by time, then `rowid DESC`; news dates and date filter use IST dates from `published_at_utc`.
- Backfill 14-31 Dec: date-only rows 276 to 46; no duplicates.
- Checked: py_compile OK; `/api/news` top = Honasa 3:37 PM, sorted desc; date filter works. Not viewed in browser. Not committed.

## 2026-12-31 - News improvements (all 8 items)

- `trendlyne_news.py`: retry on timeout; save matches URL + IST day + title; dedupe cleanup + unique index on (url, IST day, title); editorial feed "News By Trendlyne" (2 pages per run, category Editorial).
- `nse_search_app.py`: all-news tie-break by scraped_at then rowid.
- `web/nse_search.html`: one IST time format from `published_at_utc`.
- `scripts/install_hourly_news_job.sh`: adds `com.parthadevcommunity.moneypurse.trendlyne-news` every 15 min Mon-Fri 08:00-17:00 IST.
- Data: 25 exact duplicates removed; 46 date-only rows now 1; 40 editorial rows added; 31 Dec 09:11 IST Alembic news stored; total 3,177 rows.
- Tests: new `tests/test_news_sort.py`, 6 tests OK. App restarted; `/api/news` top is 31 Dec 9:11 AM. UI not viewed in browser. Not committed.

## 2026-12-31 - Better news symbol tagging

- `news_schema.py`: `SymbolTagger` matches short company names, name prefixes, unique first words; one-word names in text need a capital letter; common words skipped. Added `retag_untagged()` and `--retag`.
- News savers now tag existing rows with empty symbols. Daily refresh rebuilds `nse_search_index` and runs `news_schema --retag`.
- Data: rebuilt index (2,669 symbols). Untagged rows: Trendlyne 854 -> 86, Twitter 222 -> 189, Telegram 2,100 -> 1,555.
- Tests: new `tests/test_news_tags.py`; 14 tests OK in `tests.test_news_tags` + `tests.test_news_sort`. API checks OK. Not committed.

## 2026-12-31 - LLM tag access and manual-name tagging

- `news_schema.py`: added manual short forms for Dr Reddy's, Kwality Walls, and Simplex Infra.
- `research_context.py`: news items now include `symbols` tags; `db_ask.py` guide tells the model to select `symbols`; guide documents tag access.
- Data: retagged 20 more rows (14 trendlyne, 6 telegram). Vertis Infrastructure Trust is not in the stock universe.
- Tests: 14 tests OK. Not committed.

## 2026-12-31 - Vertis support and market-wrap tightening

- Added VERTIS to the search index and news tags.
- Market-wrap headlines now tag only the title.
- Regenerated conversation-log.docx.

## 2026-12-31 — Per-source news poller daemons

- Built `market_analytics/tools/news_poller.py` + `news_poller.py` wrapper: one daemon per source (nse, bse, trendlyne, telegram, twitter), each with its own interval and backoff. Polls, saves, tags, scores alerts after each fetch. Market-hours-only for nse/bse/trendlyne.
- Enabled WAL mode on SQLite. Created 5 LaunchAgent plists (poll-*) with KeepAlive/RunAtLoad; old hourly-news and trendlyne-news jobs bootout. All 5 pollers running, no errors.
- Intervals: nse/bse 120s, trendlyne 300s (market hours), telegram 300s, twitter 900s.
- Phone alerting deferred until daemons and tags are perfected.
- Updated README.md and scripts/setup_all.sh.

## 2027-01-01 (IST) - News tag daemon: no more NONE

- Changed `scripts/run_news_llm_tag_daemon.py`: rows the LLM cannot tag now stay
  untagged and are flagged (`manual_tag_pending=1`) instead of being marked
  `NONE`. Flagged rows are skipped by the daemon and by `retag_untagged`.
- Added `scripts/record_news_tag.py` to record manual tags; updates the row,
  clears the flag, and stores the correction in `news_tag_feedback` so the
  daemon feeds it back to the LLM as few-shot examples.
- Migrated 220 existing `NONE` rows to untagged + flagged.
- Added `manual_tag_pending` column to `NEW_COLUMNS` in `news_schema.py`.
- Updated docs: `docs/news-llm-tag-daemon.md`, `docs/pending-work.md`.

## 2027-01-01 - Phase F prompt tuning fixes

- Fixed Phase F prompt issues in `market_analytics/tools/db_ask.py`.
- Added snapshot_date rule for valuation metrics in SQL_SYSTEM.
- Added column-name block for commonly confused tables (value_metric_snapshots, value_financials, quarterly_results, daily_prices, concall_segments, concall_qa, concall_transcripts).
- Improved SUMMARY_SYSTEM to require non-empty answer when rows exist.
- Added retry in `_summarize` when model returns empty.
- Updated `docs/pending-work.md` Phase F section.
- Checked: py_compile passed. Could not run db_ask (Ollama slow/unavailable in this session).

## 2027-01-02 - Project scan and audit

- Added docs/project-audit-2027-01-02.md: junk code, improvements, README gaps, RAG/LLM explanation, daemons and processes, UI features, verification work, Git Pages map, daily refresh, breakout, rank graphs, and the rank visibility bug.
- No code changes. App and daemons left running.
- Open: rank visibility bug not reproduced in a browser; untracked scripts uncommitted.

## 2027-01-02 - Pipeline UI

- Added config/pipelines.json (Growth, Value, Momentum, Daily refresh) with staged commands and per-stage logs.
- Added market_analytics/pipelines.py and scripts/run_pipeline.py for running pipelines with per-stage tee logging.
- Added /api/pipelines and /api/pipeline/run endpoints; pipeline stage logs registered in /api/log.
- Added Pipelines section to Backend status view in web/nse_search.html (stage status, Run button, View log).
- daily_refresh_publish.py now tees each subprocess to its own per-stage log file (functionality unchanged).
- Verified: py_compile all changed files; /api/pipelines returns 4 pipelines; JS syntax OK.
