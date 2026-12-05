# Value Data Pipeline Handoff

Updated: 2026-12-03

## User's requested order

1. Populate latest NSE filings and historical periods for the stock universe.
2. Normalize the staged filing inputs and calculate TTM metrics.
3. Produce a provisional ranking preview.
4. Validate Nifty 500 coverage and values, fix recurring parser patterns, then repeat.
5. Add the completed pipeline to daily jobs later. Do not schedule it yet.

The production scoring engine, accepted financial records, Value production ranks,
and Momentum tables must remain untouched during these stages. NSE extracted
records stay in REVIEW staging; ranking output goes only to the provisional
preview tables.

## Code changes in this work

- `value/population_pipeline.py`: new resumable CLI for `populate`, `normalize`,
  `rank`, or `all` in dependency order. `all` collects latest filings and up to
  10,000 missing FY/prior-YTD filings per run, rebuilds the input inventory,
  then writes a review-only provisional ranking preview.
- `value/provisional_ranking.py`: writes only
  `value_provisional_rank_preview` and `value_provisional_peer_stats`; it does
  not write production rank tables.
- `value/input_inventory.py` and `value/rendered_filing_ingest.py`: existing
  parser/normalization work from earlier turns; historical import supports
  resumable batches.
- `README.md`: documents the repeatable pipeline command.

Useful commands:

```bash
python3 -m market_analytics.value.population_pipeline --step all
python3 -m market_analytics.value.population_pipeline --step populate --history-limit 10000
python3 -m market_analytics.value.population_pipeline --step normalize
python3 -m market_analytics.value.population_pipeline --step rank
```

## Current run

### Upstox backfill and provisional ranking (2026-12-02)

The targeted Upstox fundamentals refresh attempted 763 stocks missing at least
one earnings, ratio, cash-flow, or balance-sheet field; 748 were present in the
current NSE listing directory. It wrote a snapshot row for all 748, but many
rows contain partial endpoint responses. The refresh summary's zero-failure
count was misleading: `fetch_company` caught endpoint errors internally, so
the outer worker counted partial records as successful. A post-run audit found
endpoint errors in all 748 rows, including HTTP 429 throttling; only 220 rows
had a `key_ratios` response, while 528 had not reached that endpoint after the
request pacer stopped the batch.

Among the 748 saved rows, non-null key-ratio values were present for P/E (219),
P/B (219), EV/EBITDA (204), ROA (219), ROE (218), and ROCE (203). These are
partial-batch counts, not full-universe coverage. The incomplete endpoint data
must be retried before treating the Upstox ratio backfill as complete.

The loader has since been updated against Upstox's published Standard API
limits (50/sec, 500/min, 2,000 per rolling 30 minutes): it now applies
persistent SQLite request reservations with lower local ceilings (45/sec,
450/min, 1,800/30 minutes), defaults to one worker and a 1.25-second gap,
records partial endpoint failures distinctly, and makes `--resume` retry
incomplete current-date payloads. HTTP 429 stops new requests and records
`Retry-After` when provided. Access/token setup and safe run commands are in
`docs/upstox-access.md`.

After the download, the input inventory was rebuilt with NSE → verified BSE →
Upstox fallback precedence, then the review-only provisional ranking preview
was rebuilt. The latest price snapshot is 2026-12-01: 2,358 stocks had sector
data, 1,886 qualified for the provisional preview, and 472 remained incomplete.
The rebuilt inventory has at least one Upstox ranking-metric source for 319
stocks (1,403 metric entries). Upstox values remain fallback data with source
and period provenance; this preview does not promote facts or alter production
ranks.

Captured run output (the zero-failure summary counts only uncaught worker
exceptions; it does not indicate all endpoints succeeded):

```text
Upstox refresh: 748 symbols queued; missing_only=False, workers=4, minimum request gap=0.23s.
Upstox refresh progress: 740/748 symbols; 740 new date rows, 0 same-day updates, 0 unchanged, 0 failed, 0 paused.
Bulk refresh finished: {"failed_symbols": 0, "new_date_rows": 748, "paused_symbols": 0, "same_day_updates": 0, "symbols_seen": 748, "unchanged_symbols": 0}
[value-refresh] inventory rebuilt: 2654 symbols
[value-refresh] provisional ranking preview: {"incomplete": 472, "provisional_ranked": 1886, "snapshot_date": "2026-12-01", "stocks_with_sector": 2358}
```

Post-run endpoint audit:

```text
[audit] Upstox rows on 2026-12-02: 748
[audit] rows with hidden endpoint errors: 748
[audit] endpoint error categories: {'has_endpoint_errors': 748, 'other': 216, 'HTTP 429': 4, 'paused': 528}
[audit] key-ratios endpoint status: {'available': 220, 'not_attempted': 528}
[audit] nonnull Upstox DB ratio fields: {'pe': 219, 'pb': 219, 'ev_ebitda': 204, 'roa': 219, 'roe': 218, 'roce': 203}
```

The preview counts above reflect the earlier 2026-12-01 snapshot. A later
database snapshot dated 2026-12-02 showed 340 stocks missing P/E; among those,
332 had an Upstox history row, 331 had no key-ratios payload, and one payload
was an empty list. Eight had no Upstox history row.

### Rate-limited retry completed and ranking refreshed (2026-12-02)

The ranking-focused retry processed 535 incomplete records from 20:23 to 23:06
India time. It used the persistent documented-window limiter and skipped the
competitors endpoint for this ranking pass. Two stocks had endpoint connection
errors: SHRJAGP on `income_statement_quarterly_standalone` and SHUKRAMED on
`key_ratios`; there were zero HTTP 429 responses. The other requested endpoints
were saved per stock. The completed summary was:

```text
[retry] Upstox refresh finished: {"failed_symbols": 0, "new_date_rows": 0, "partial_symbols": 2, "paused_symbols": 0, "rate_limited_symbols": 0, "same_day_updates": 535, "symbols_seen": 535, "unchanged_symbols": 0}
[value-refresh] inventory rebuilt: 2654 symbols
[value-refresh] provisional ranking preview: {"incomplete": 445, "provisional_ranked": 1913, "snapshot_date": "2026-12-02", "stocks_with_sector": 2358}
```

After normalizing the annual Upstox PAT history newest-first, earnings growth
was calculated for 619 inventory rows from the latest two annual PAT values.
The formula is (latest PAT − prior PAT) ÷ absolute prior PAT × 100; rows with a
zero or unavailable prior PAT remain missing. The 2026-12-02 preview now has 63
stocks missing earnings growth, down from 133, and 456 stocks with at least
one missing ranking metric. Other missing counts are P/E 10, P/B 9, EV/EBITDA
10, ROE 7, ROCE 7, debt/equity 269, FCF yield 445, and OCF/EV yield 450. The
stock-by-stock list is in `reports/value_missing_9_metrics_2026-12-02.md`. The
preview remains a review-only result and does not publish production ranks.

The scheduled Momentum refresh did start on 2026-12-02 at 5:00 pm India time,
but failed before producing a new snapshot or publishing. The scanner stopped
at REMSONSIND (1,911 of 2,640 symbols) after `sqlite3.OperationalError:
database is locked`; the LaunchAgent reports last exit code 1. The latest
successful Momentum rank snapshot remains 2026-12-01. Per-symbol Momentum
checkpoints are now written to `momentum_scan_runs` and
`momentum_scan_results`; rerunning the daily command resumes uncheckpointed
symbols and uses the original scan-date cutoff. If a prior-date run is resumed,
the scanner completes that rank and then starts a fresh scan for the current
date before the Value refresh. This December 2 failure predates the checkpoint
tables and cannot be resumed; the next scan starts from the beginning. The
underlying SQLite lock cause still needs separate diagnosis. Logs are in
`logs/daily_refresh_publish.log` and `logs/daily_refresh_publish_error.log`.
The daily date gate is now based on the latest completed NSE session: before
the 15:30 India equity close it expects the prior session. Value refresh runs
against the latest available price date even after a Momentum error; publishing
waits until Momentum matches the latest completed session.

The following collector-session notes are historical context for a separate
NSE filing run and do not describe a currently running process.

At the time, a direct collector run was active in the user's terminal session
(exec session ID 18001):

```bash
python3 -m market_analytics.value.rendered_filing_ingest --history-limit 10000 --progress-every 25
```

The latest-filing pass completed with progress index 4,025; 1,771 parsed, 2,254
skipped as already staged with current parser, zero failures, zero no-filing
cases. The displayed denominator said 2,650 but the feed index exceeded it; the
collector summary at completion is authoritative. Historical backfill then
started: its latest checkpoint was 275 of 7,817 candidate historical filings processed,
273 parsed and 2 failed. The process was started with one-time network
escalation because sandbox DNS access to NSE initially failed. This is a
historical session note; consult `value_rendered_filing_imports` for its final
status before resuming any NSE filing work.

Before this run, `value.input_inventory` rebuilt 2,652 symbol records. A preview
was written for 2026-11-30: 2,356 stocks had sectors, 0 met current provisional
ranking eligibility. Maximum observed factor coverage was 65%; TTM yield and
debt/equity peer groups were too sparse. 20MICRONS had all nine candidate metrics
but only 65% peer-supported coverage, so it was marked INCOMPLETE. RELIANCE had
debt/equity but lacked Upstox valuation/profitability factors and TTM history.
Rebuild inventory and preview after historical import completes.

## Next steps

1. Inspect the refreshed preview coverage/status distributions and missing
   metrics; confirm the universe list used for Nifty 500 validation is available
   and current.
2. Build/execute the Nifty 500 validation report, identify parser/layout failure
   patterns, fix generic rules, and rerun only affected stages.
3. Add daily scheduling only after this pipeline is stable and the user asks to
   wire it into the daily job.

## Checks and boundaries

- `py_compile` passed for `value/population_pipeline.py`,
  `value/provisional_ranking.py`, `value/input_inventory.py`, and
  `value/rendered_filing_ingest.py`.
- `git diff --check` passed.
- Tests were not run, consistent with the user's earlier instruction that they
  may be ignored.
- No production scoring, accepted financials, Momentum data, daily schedule,
  commit, or push was changed by this work.
- `.vscode/` and `data/fundamentals/` are untracked user data; leave them alone.
