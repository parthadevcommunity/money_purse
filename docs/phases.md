# Phases

Work is split into small phases. Finish and check one phase before the
next. Update this file when a phase is done.

## Phase 1 - News schema and symbol links (DONE 2026-12-26)

- Added common columns to `trendlyne_news`, `twitter_news`, and
  `telegram_news`: `published_at_utc`, `symbols`, `summary`, `source`,
  `fetch_status`, `fetch_error`.
- Backfilled all existing rows. Trendlyne now has 2,671 of 3,083 rows
  linked to a symbol. Twitter has 107 of 218.
- Added `symbol` filters to `/api/news`, `/api/twitter`, and
  `/api/telegram`.
- The UI shows linked symbols.
- Files: `market_analytics/tools/news_schema.py`,
  `trendlyne_news.py`, `twitter_news.py`, `telegram_news.py`,
  `nse_search_app.py`, `web/nse_search.html`.

## Phase 2 - News signals and alerts (DONE 2026-12-26)

- Added `market_analytics/tools/news_alerts.py`.
- `news_signals`: one row per symbol per day with positive and
  negative counts, a net score, and the top item.
- `news_alerts`: one row per post and symbol, with `great` or `worst`
  severity, score, impact, title, and URL.
- Uses word-boundary keyword rules, so "strike" does not match
  "airstrikes".
- Dry run: `python3 -m market_analytics.tools.news_alerts --dry-run`.
- Write: add `--write`.
- Result: 2,345 rows scanned, 32 alerts (18 great, 14 worst), 32
  signals from 28 posts.
- Verified 2026-12-26: timestamps convert to UTC with the IST offset
  (04 Dec 2026 3:23 PM IST becomes 09:53 UTC). Word-boundary rules keep
  "airstrikes" from matching "strike". No alert has an empty symbol.
- Not done yet: send alerts to a log file or Telegram. This is an open
  small step in Phase 4.

## Phase 3 - Research context for AI agents (DONE 2026-12-26)

- Added `market_analytics/tools/research_context.py`. It builds one
  small brief from the database and the value rank files.
- `GET /api/context?symbol=...` returns that brief as JSON. It returns
  400 when the symbol is missing and 404 when the symbol is unknown.
- `python3 research.py SYMBOL` prints a short text brief. Add `--json`
  for the JSON form. It exits 1 on an unknown symbol.
- The brief has these parts, each with `status` `ok`, `stale`, or
  `missing`: `identity`, `price`, `momentum`, `growth`, `value`,
  `news`. Top-level `missing` and `stale` lists name the gaps, so a gap
  is never shown as zero.
- Price part: last close, 1d/1w/1m/3m/1y change, SMA 20/50/200, trend,
  52 week high and low, distance from the high, 20 day volume.
- Momentum part: V1 and V2 rank, universe size, percentile, score,
  status, and 12 signal metrics (RSI, MACD, returns, ATR, and so on).
- Growth part: final score, eligible flag, data coverage in percent,
  revenue/pat/eps growth, ROE, ROCE, debt/equity, financial year.
- Value part: rank, universe, value score, score status, market cap,
  PE, EV/EBITDA, read from `docs/value-ranks/`.
- News part: last 10 posts that link the symbol in the last 30 days,
  alerts with severity, and daily signal counts.
- Check: `RELIANCE` and `TCS` briefs are complete. `360ONE` shows
  `MISSING: value` because it is not in the value list. An unknown
  symbol returns an error and exit code 1. The endpoint answers 200,
  400, and 404 as listed above.

## Phase 4 - Data manifest and quality views (DONE 2026-12-26)

- Added `market_analytics/tools/data_manifest.py`. It writes
  `docs/data-manifest.json` with grain, key, date column, date range,
  row count, and file size for each table.
- Result: 52 tables listed, 8 of them empty (listed in the output).
- Added `market_analytics/tools/quality_views.py`. It creates the
  read-only views `v_latest_price`, `v_latest_rank`, `v_symbol_news`,
  and `v_data_quality`, and it fills `data_quality`.
  - `v_latest_price`: 2,685 rows.
  - `v_latest_rank`: 2,235 rows for V1 and 2,235 for V2.
  - `v_symbol_news`: 2,628 rows over 864 symbols.
  - `v_data_quality`: 11 tables `ok`, 2 `empty` (`telegram_news`,
    `value_factor_scores`).
- `data_quality` has one row per table per run: rows, newest date,
  days behind the newest price day, allowed days, and status `ok`,
  `stale`, `empty`, or `missing`. Stale days are never negative.
- The daily refresh now runs the quality refresh, the manifest, and the
  alert delivery before it publishes. A failure there prints a message
  and does not stop the refresh.
- Alert delivery: `news_alerts.py --write --deliver` appends unsent
  alerts to `logs/alerts.log` as JSON lines, then sets `sent=1`.
  Check: 32 alerts written once, second run delivered 0.
- Commands: `python3 -m market_analytics.tools.data_manifest` and
  `python3 -m market_analytics.tools.quality_views --views --refresh`.

### Symbol brief in the local page

- The page has a new mode `Symbol brief`.
- It shows price, ranks and scores, and news for one symbol.
- A missing part shows a yellow tag such as `value missing`, not a zero.
- Open a brief directly with `http://127.0.0.1:8790/#RELIANCE`.
- An NSE ticker result now has a `brief` link.
- Checked in a headless browser for `RELIANCE`, `360ONE`, and `TCS`.
- The brief search also takes a partial symbol or a small typo, through
  `market_analytics/tools/symbol_lookup.py`. It shows the match and the
  other close matches.
- Checked: `relatnce` finds RELIANCE, `conslt` finds TCS, `hdfcbk`
  finds HDFCBANK, `infosys` finds INFY. `zomato` and `nosuchthingxyz`
  find nothing, because a wrong symbol is worse than no symbol.

## Phase 5 - Swing trade simulation (DONE 2026-12-26)

- Added `market_analytics/momentum/swing_backtest.py`.
- Entry rule, on a momentum snapshot date: rank in the top 20 percent
  of the model, close above the 50 day average, score above
  `--min-score`, no `worst` news alert in the last 5 days, and a free
  slot. The entry fills at the next day's open.
- Exit rule: stop at -5 percent, target at +10 percent, or 20 trading
  days. A gap past the stop or target exits at the open.
- Costs: 0.12 percent per side covers brokerage, tax, and slippage.
- All inputs are point in time: the snapshot rank for that date, news
  published on or before that date, prices only after the entry.
- Default result (V2, 10 positions, 10 lakh): 121 trades, win rate
  44.6 percent, average net 0.94 percent per trade, total return
  19.25 percent, max drawdown 6.54 percent. The top decile 20 day
  forward return for the same window is -1.15 percent.
- Commands: `python3 -m market_analytics.momentum.swing_backtest`, add
  `--json` for the full result. The result is also written to
  `docs/swing-backtest.json`.
- **Limit:** `momentum_rank_history` starts on 2026-08-12, so the test
  covers 2026-08-12 to 2026-12-24 only, not 2025. A longer test needs
  older momentum snapshots.
- **Limit:** only 32 news alerts exist, so the news rule rarely binds.
  With 30 slots it does change the trades (460 without the rule, 473
  with it), which shows the rule works.

## Phase 6 - Storage cleanup and longer momentum history (DONE 2026-12-26)

- Added `market_analytics/momentum/build_momentum_history.py`. It
  rebuilds older V2 momentum snapshots from `daily_prices` with the
  same rules as `recalculate_v2_history.py`: the 8 checks and their
  weights, and the status rule from the momentum pipeline.
- The script works in two passes. Pass 1 scores every symbol and date
  into `momentum_score_staging`. Pass 2 ranks each date with a window
  function and writes `momentum_rank_history`. A symbol needs 252 days
  of prices before the date, because the 52 week high needs them.
- It keeps staging on a crash, so a re-run skips symbols already done.
- Result: `momentum_rank_history` V2 now covers 2024-01-01 to
  2026-12-24, 735 snapshot days and 1,478,084 rows (was 90 days and
  198,100 rows).
- Added `scripts/db_maintenance.py` with three jobs:
  `--report` shows the file size, free pages and row counts;
  `--compact` writes and verifies a `VACUUM INTO` copy;
  `--archive --before DATE` moves old rows to
  `archive/nse_archive.sqlite3` and only reports unless you add
  `--apply`.
- Compacted the database on 2026-12-26: 5,295 MB to 4,135 MB, saved
  1,160 MB of free pages left by the history build. All 58 tables and
  `PRAGMA integrity_check` matched before the swap. The old file is
  kept as `nse_stock_prices.pre-compact-20261226.sqlite3`.
- The swing backtest now runs on the longer window:
  `python3 -m market_analytics.momentum.swing_backtest` gives 919
  trades, win rate 40.6 percent, average net 0.21 percent per trade,
  total return 25.84 percent, CAGR 8.02 percent, max drawdown 24.39
  percent. The 92 day window looked much better (19.25 percent total,
  6.54 percent drawdown), so the short window was flattering.
- Backend status in the local page: `GET /api/system` reports the
  database size, table rows, momentum history coverage, alert log and
  the saved backtest. `GET /api/backtest` returns the saved backtest,
  and `GET /api/backtest/run` starts one in the background.
- **Decision on splitting the news tables:** keep one database. The
  news tables hold about 3,300 rows; `value_rendered_filing_imports`
  is the heavy table at 1,405 MB. A split would touch 9 files with 40
  references and save little, so it stays one file.
- **Limit:** only V2 history was rebuilt. V1 still starts 2026-08-12.
- **Limit:** the rebuild ranks a symbol only after 252 days of prices,
  so early 2024 dates hold fewer symbols than late dates.

## Phase 7 - Value promotion decision (DONE 2026-12-26)

- **Decision:** promote the verified Value rows. Do not archive the
  staging tables. The full rule is in `docs/value-promotion-rule.md`.
- Added `market_analytics/value/promote_value_rows.py`. It writes
  `value_factor_scores` only. A dry run is the default; `--apply`
  writes.
- Row rule: a preview row must have `score_status` = `PROVISIONAL_REVIEW`,
  `data_coverage` = 100, a score and a rank, and a `price_date`.
  Promoted rows get `score_status` = `VERIFIED`.
- Snapshot rule: every peer group must be `READY`, at least 500 rows
  must pass the row rule, and those rows must be at least 90 percent of
  the day. A day that fails is not promoted at all.
- Result: 14 days promoted, 2026-12-04 to 2026-12-24, 32,215 rows in
  `value_factor_scores`. Three weak days stay in review: 2026-11-30
  (17 percent), 2026-12-01 (76), 2026-12-02 (81).
- Promoted rows are ranked again inside the verified set, so ranks have
  no gaps. Top of 2026-12-24: SPARC 94.64, GAYAPROJ 90.85, BOSCHLTD
  90.67.
- Republished `docs/value-ranks/`: `publication_status` is now
  `production`, 14 snapshot files, 2,312 rows on the latest day.
- **Limit:** `value_metric_snapshots` and `value_financials` stay empty.
  They need one source URL for each metric, and the preview does not
  keep it. The metric values are in `metrics_json`.

## Phase 8 - Value metric snapshots (DONE 2026-12-26)

- Added `market_analytics/value/publish_value_snapshots.py`. It copies each
  verified row from `value_factor_scores` into `value_metric_snapshots`,
  so the nine Value metrics are readable as columns. A dry run is the
  default; `--apply` writes. A re-run updates the same rows, it does not
  add copies.
- Row rule: the preview row needs `nse_period_end`, `nse_filing_date` and
  `price_date`; the NSE rendered filing needs a `source_url` with the same
  period end and filing date; `daily_prices` needs a close on `price_date`.
  A mismatch is skipped, not guessed.
- `source_url` is the NSE rendered filing URL from
  `value_rendered_filing_imports`. `price` is the `daily_prices.close` on
  `price_date`, in INR per share.
- `metrics_json` keeps the nine metric values, the metric source label and
  ticker from `value_metric_input_inventory.sources_json` (for example
  "Yahoo Finance via yfinance (20MICRONS.NS)"), the price date, the price
  source, and the reason for each missing value.
- Result: 29,546 rows over 14 days (2026-12-04 to 2026-12-24). Of 32,215
  verified rows, 2,641 have no NSE filing fields and 28 point to a filing
  with a different period. They stay out of the table.
- `shares`, `market_cap` and `enterprise_value` stay `NULL` for now. The
  inventory keeps only the current values, not the values used on each
  snapshot date, so writing them would mix time. The reason is recorded in
  `metrics_json.missing`.
- Fixed the `value_metric_snapshots` entry in
  `market_analytics/tools/data_manifest.py` (key `snapshot_date, symbol`,
  date column `snapshot_date`) and regenerated `docs/data-manifest.json`:
  53 tables, 6 empty.
- Checked: py_compile passed; dry run counts add up (29,546 + 2,641 + 28 =
  32,215); applied, then ran again with the same row count; price and PE
  match `daily_prices` and the preview with 0 mismatches; all rows have
  `source_url`, `pe`, `price` and `isin`.
- **Limit:** `value_financials` stays empty. It needs the raw statement
  values per filing, which the preview does not keep.

## Phase 9 - Value financials (DONE 2026-12-26)

- Added `market_analytics/value/publish_value_financials.py`. It fills
  `value_financials` from `value_metric_input_inventory.normalized_financials_json`
  (NSE rendered filing values in INR crore) and the filing `source_url`
  from `value_rendered_filing_imports`. A dry run is the default; `--apply`
  writes. A re-run updates the same rows.
- One row per symbol and NSE filing. `statement_basis` comes from
  `nse_consolidation` (consolidated or standalone). `shares` comes from
  `share_count` (else the NSE approximate count); the source is kept in
  `raw_json.field_sources`.
- Column map: `ttm_net_income` from TTM net income; `ttm_ebitda` is TTM PBT
  + finance cost + depreciation; `ttm_ebit` is TTM PBT + finance cost;
  `ttm_cfo` and `ttm_capex` from the NSE TTM cash-flow build; `total_equity`,
  `total_debt`, `cash` from the filing; `avg_equity` from the ROE opening and
  closing equity average; `capital_employed` is owner equity (else total
  equity) + total debt.
- Result: 2,400 rows for 2,400 symbols. 285 inventory symbols have no NSE
  rendered filing URL, so they stay out.
- Coverage: shares 2,399, total_equity 2,305, total_debt 2,304, cash 2,310,
  ttm_net_income 2,072, ttm_ebitda 2,072, ttm_ebit 2,072, ttm_cfo 2,157,
  ttm_capex 2,157, avg_equity 2,045, capital_employed 2,304.
- `previous_ttm_net_income` is NULL in all rows. The inventory keeps annual
  net income history, not the prior TTM net income. The reason is in
  `raw_json.missing`.
- Each `raw_json` carries the field sources (including the TTM status
  "AVAILABLE_NOT_INDEPENDENTLY_VERIFIED"), units (`money_unit` =
  `INR_CRORE`), the filing key, and a reason for each NULL value.
- Fixed the `value_financials` entry in `data_manifest.py` and regenerated
  `docs/data-manifest.json`: 53 tables, 5 empty.
- Checked: py_compile passed; dry run 2,400 fillable of 2,685 inventory
  rows (285 have no filing URL); applied twice with the same row count;
  sample rows for 20MICRONS, TCS and SPARC match the source JSON. TCS has
  NULL TTM income because its inventory status is MISSING_INPUTS; the
  reason is recorded.
- **Limit:** only the current filing per symbol is loaded. Older filings
  stay in `value_rendered_filing_imports`, not in `value_financials`.
- Follow-up (2026-12-27): `publish_value_financials_history.py` loaded all
  parsed filings. `value_financials` now has 15,812 rows over 2,400
  symbols and 7 period ends (15,814 filings seen, 2 skipped for missing
  URL). Telegram delivery was added to `news_alerts.py` (`--telegram`),
  but it needs `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to run.
