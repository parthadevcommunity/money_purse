# Value promotion rule

Date: 2026-12-26
Phase: 7

## Decision

Promote the verified Value rows. Do not archive the staging tables.

Why: the staging snapshot for 2026-12-24 has 2,399 symbols, 2,345 with the
review status, and 2,312 with full input coverage. Every sector and metric
peer group is READY. The data is good enough to be a production rank.

The three first days (2026-11-30, 2026-12-01, 2026-12-02) are weak: 17%, 76%
and 81% of the symbols have full coverage. They stay in review and are not
published as production ranks.

## Row rule

A row in `value_provisional_rank_preview` goes to `value_factor_scores` only
when all of these are true:

1. `score_status` = `PROVISIONAL_REVIEW`
2. `data_coverage` = 100 (all nine metrics used, every sector has peers)
3. `value_score` and `value_rank` are not NULL
4. `price_date` is not NULL (the price is not stale)

The promoted row gets `score_status` = `VERIFIED`.

## Snapshot rule

A day is promoted only when all of these are true:

1. Every `value_provisional_peer_stats` row for that day is `READY`
2. At least 500 rows pass the row rule
3. Those rows are at least 90% of the rows in the preview for that day

If a day fails, none of its rows are promoted. The day stays in the preview
table with status `INCOMPLETE` or `PROVISIONAL_REVIEW`. No row is deleted. A
later data fix can promote it.

## Ranks

Promoted rows are ranked again inside the verified set, so production ranks
start at 1 and have no gaps. Top of 2026-12-24: SPARC 94.64, GAYAPROJ 90.85,
BOSCHLTD 90.67.

## Result

- 14 days promoted: 2026-12-04 to 2026-12-24.
- `value_factor_scores`: 32,215 rows, all `VERIFIED`.
- `docs/value-ranks/index.json`: `publication_status` is now `production`.
- 3 days stay in review: 2026-11-30, 2026-12-01, 2026-12-02.

## What is not promoted yet

- `value_metric_snapshots` and `value_financials` stay empty. They need one
  source URL for each metric, and the preview does not keep it. The metric
  values are in `metrics_json` of `value_factor_scores`.
- The staging tables stay. They are small (about 40,000 rows), and the big
  storage item is `value_rendered_filing_imports` (about 1.4 GB), which is
  input data, not staging.

## How to run

```bash
# See the decision only (default)
python3 -m market_analytics.value.promote_value_rows

# Write the production rows
python3 -m market_analytics.value.promote_value_rows --apply

# Publish to GitHub Pages
python3 -m market_analytics.publishing.publish_value_ranks
```

Options: `--min-verified-rows`, `--min-verified-share`, `--snapshot DATE`.
