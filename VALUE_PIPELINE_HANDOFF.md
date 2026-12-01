# Value Data Pipeline Handoff

Updated: 2026-11-30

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
python3 -m value.population_pipeline --step all
python3 -m value.population_pipeline --step populate --history-limit 10000
python3 -m value.population_pipeline --step normalize
python3 -m value.population_pipeline --step rank
```

## Current run

A direct collector run is active in the user's terminal session (exec session
ID 18001):

```bash
python3 -m value.rendered_filing_ingest --history-limit 10000 --progress-every 25
```

Latest-filing pass completed with progress index 4,025; 1,771 parsed, 2,254
skipped as already staged with current parser, zero failures, zero no-filing
cases. The displayed denominator says 2,650 but the feed index exceeds it; the
collector summary at completion is authoritative. Historical backfill then
started: latest checkpoint 275 of 7,817 candidate historical filings processed,
273 parsed and 2 failed. The process was started with one-time network
escalation because sandbox DNS access to NSE initially failed. Continue polling
session 18001 if available. If the session is gone, query
`value_rendered_filing_imports` and rerun the resumable pipeline; parsed
current-version rows are skipped.

Before this run, `value.input_inventory` rebuilt 2,652 symbol records. A preview
was written for 2026-11-30: 2,356 stocks had sectors, 0 met current provisional
ranking eligibility. Maximum observed factor coverage was 65%; TTM yield and
debt/equity peer groups were too sparse. 20MICRONS had all nine candidate metrics
but only 65% peer-supported coverage, so it was marked INCOMPLETE. RELIANCE had
debt/equity but lacked Upstox valuation/profitability factors and TTM history.
Rebuild inventory and preview after historical import completes.

## Next steps

1. Let the active latest-filing pass and historical backfill finish; capture the
   final import summary and distinct parsed-symbol count.
2. Run normalization and ranking, preferably through:
   `python3 -m value.population_pipeline --step normalize` then
   `python3 -m value.population_pipeline --step rank`.
3. Inspect preview coverage/status distributions and missing metrics; confirm
   the universe list used for Nifty 500 validation is available and current.
4. Build/execute the Nifty 500 validation report, identify parser/layout failure
   patterns, fix generic rules, and rerun only affected stages.
5. Add daily scheduling only after this pipeline is stable and the user asks to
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
