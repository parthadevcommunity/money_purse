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

## Update rule for this file

- Append a new dated section after each chat session.
- Keep entries short and factual.
