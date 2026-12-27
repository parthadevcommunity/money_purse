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

## Update rule for this file

- Append a new dated section after each chat session.
- Keep entries short and factual.
