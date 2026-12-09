# Ranking data sources and refresh guide

One-page reference for the three ranking pipelines: what each published column is
made from, which source wins, how often it refreshes, and how to re-run or publish
a date.

## 1. Source precedence

Both financial pipelines merge in this order (first non-null wins unless noted):

| Priority | Source | Stored in | Notes |
|---:|---|---|---|
| 1 | **Yahoo Finance** (yfinance) | `yahoo_fundamentals_history` | Newest annual/quarterly statements + `info` ratios. Basis is **not labelled** by Yahoo (`yahoo-unspecified`). |
| 2 | **NSE filings** (official results PDF/XML, rendered tables) | `value_rendered_filing_imports`, TTM tables | Parsed consolidated/standalone statements; used for TTM accumulation and annual growth. |
| 3 | **BSE verified facts** (human-reviewed JSON) | `value_external_financial_facts` | Only `status='VERIFIED'` rows whose URL/label mentions bseindia. **Currently zero such rows exist.** |
| 4 | **Upstox archived payloads** | `upstox_fundamentals_history` → `growth_financials` | Legacy archive; growth keeps it only for fiscal years Yahoo does not cover. |
| Price | **Momentum close** | `daily_prices` | Used with share count to build market cap; not a fundamentals source. |

Growth reads the merged rows from `growth_financials`; Value reads the merged
`inputs_json` in `value_metric_input_inventory`. Value's metric-level precedence
is explicitly Yahoo → NSE-derived → verified BSE → Upstox
(`input_inventory.py`, "Metric-level precedence" block).

## 2. Growth rank columns

Source: `market_analytics/growth/growth_ranking.py`, published by
`market_analytics/publishing/publish_growth_ranks.py` to `docs/growth-ranks/`.

| Column | Formula / rule | Primary source | Fallback |
|---|---|---|---|
| Rank | Descending `final_score`, only `eligible` rows | computed | — |
| Symbol / Company / Sector | Latest observation row; sector from `stock_classifications` | universe/NSE | Unclassified |
| Final Growth Score | `Σ percentile(metric) × weight / 100`, weights: revenue 15, EBITDA 15, PAT 15, EPS 10, OCF 10, ROE 10, ROCE 10, margin Δ 10, D/E 5. Missing metrics contribute 0 (never rescaled). | computed | — |
| Revenue Growth | Blend of YoY and CAGR over the last ≤3 annual rows | Yahoo → NSE → BSE → Upstox row values | — |
| EBITDA Growth | same growth function | same | — |
| PAT Growth | same, but halved when revenue growth is missing and forced to 0 when PAT rises while revenue falls | same | — |
| EPS Growth | same; suppressed across detected split/bonus/rights | same | — |
| OCF Growth | same | same | — |
| ROE | `annual PAT ÷ average opening/closing equity × 100` (`_derive_annual_roe`) | NSE/Yahoo equity pair | reported Upstox ROE only when equity pair unavailable |
| ROCE | Latest non-null ROCE; NSE-derived `EBIT ÷ (debt + equity)` | NSE row, Yahoo `Invested Capital` path | Upstox reported ROCE |
| Operating Margin Improvement | Latest margin − margin 3 observations back (EBIT/revenue) | Yahoo EBIT/revenue or NSE EBIT line | Upstox operating profit/EBIT only if explicitly supplied |
| Debt/Equity | Latest `total_debt / total_equity` | Yahoo/NSE balance sheet | BSE total debt+equity pair |
| Data Coverage | Non-null scored metrics / 9 | computed | — |
| Source Validation | `YAHOO_STATEMENT_BASIS_UNSPECIFIED`, `BSE_VERIFIED_STAGED`, `UPSTOX_ARCHIVED`, or the NSE filing status (`PARSED`/`REVIEW_REQUIRED`) | row audit | `NOT_RECORDED` |
| Financial Year / Basis | Latest `growth_financials` row | merged | — |

Eligibility: coverage ≥ 60% **and** at least 5 metrics actually scored against
≥ 5 sector peers.

## 3. Value rank columns

Source: `market_analytics/value/provisional_ranking.py` (preview) or
`value_stock_scoring.py` (production snapshot), published by
`publish_value_ranks.py` to `docs/value-ranks/`. Banks/financials are excluded.

| Column | Formula / rule | Primary source | Fallback |
|---|---|---|---|
| Rank | Descending `value_score` among `PROVISIONAL_REVIEW` rows (coverage ≥ 80%, price present) | computed | — |
| Value score | Weighted percentile within sector, rescaled by available weight: PE 15, PB 10, EV/EBITDA 15, FCF yield 15, OCF/EV 10, ROE 10, ROCE 10, D/E 10, earnings growth 5 | computed | — |
| P/E | Market cap ÷ TTM PAT | Yahoo TTM net income | NSE TTM PAT; Upstox; BSE `PE` fact |
| P/B | Market cap ÷ latest owner equity | Yahoo equity | NSE equity; BSE `PB` |
| EV/EBITDA | (Market cap + debt − cash) ÷ TTM EBITDA | Yahoo statements | NSE EV ÷ TTM (PBT+finance cost+depreciation); BSE `EV_EBITDA` |
| FCF yield / OCF-EV | TTM FCF (or OCF) ÷ market cap (or EV) × 100; aligned filing-period value when TTM periods are incomplete | Yahoo TTM cashflow | NSE TTM rows; NSE filing-period fallback; BSE `FCF_YIELD`/`OCF_EV_YIELD` |
| ROE | TTM PAT ÷ average opening/closing owner equity × 100 | NSE `_ttm_income_statement` + two balance dates | Yahoo average quarterly equity; Upstox ratio; BSE `ROE` |
| ROCE | TTM EBIT ÷ (owner equity + borrowings) × 100 | NSE TTM | Yahoo invested capital; Upstox; BSE `ROCE` |
| D/E | Latest total debt ÷ total equity | Yahoo balance sheet | NSE; Upstox; BSE `DEBT_EQUITY` |
| Earnings growth | Latest annual PAT vs prior annual PAT ÷ abs(prior) × 100 | NSE annual PAT history | Yahoo `earningsGrowth`; BSE `EARNINGS_GROWTH` |
| Market cap | `shares × Momentum close` | shares: Yahoo → NSE paid-up capital ÷ face value (approx) | Yahoo `marketCap` if no price/share |
| Market cap band | AMFI bands from `market_cap_categories` | AMFI reference CSV + price | Unclassified |
| Sector momentum | 1-day change of the mapped sector index ≤ snapshot | `index_daily_prices` | blank |
| Data coverage | Sum of weights with a usable peer percentile (0–100) | computed | — |

Peer minimum: 3 per sector (Value), 5 (Growth).

## 4. Momentum (for context)

`publish_rank_history.py` exports `momentum_rank_history` V2 snapshots to
`docs/ranks/`, plus sector breadth in `docs/sector-breadth.json`. Price,
liquidity and trend factors only; no fundamentals.

## 5. Current database state (read 2026-12-06)

| Metric | Count |
|---|---|
| Universe symbols / active | 2,653 / 2,641 |
| Inventory rows | 2,655 |
| Value preview rows (2026-12-04) | 2,358 |
| Value **ranked** / incomplete | 1,915 / 443 |
| Symbols with none of the 9 Value metrics | 10 |
| Growth symbols scored (2026-12-06) | 2,619 |
| Growth **ranked** / ineligible | 2,518 / 101 |
| Growth symbols with no revenue, PAT or EBITDA | 1 |
| Value `D/E` missing | 364 |
| Value `FCF yield` / `OCF-EV yield` missing | 567 / 573 |
| Growth `PAT` cells missing | 62 of 10,224 |
| Yahoo rows in database | **0** (`yahoo_fundamentals_history` does not exist) |
| Verified BSE facts | **0** (2 unrelated facts: lease liabilities, share count) |

Growth rows currently come from Upstox alone (6,288), Upstox + NSE filing
fallback (3,904), or NSE-only (32). No growth row has ever come from Yahoo or BSE.

## 6. Why BSE parsing produces poor data

Evidence from `nse_stock_prices.sqlite3` and the ingest code:

1. **86% of discovered attachments can never be downloaded** — 852 of 990
   registry rows are `FETCH_FAILED`, essentially all
   `404 .../corpfiling/AttachLive/<uuid>.pdf`. BSE's `AttachLive` URLs expire;
   the registry stores only that URL. After the PDF is deleted
   (`parse_downloaded_pdf` unlinks it) there is no recovery path.
2. **The text parser cannot pair labels with values.** PDF text extraction emits
   one table cell per line (label line, then six number lines). `_row_candidates`
   (`bse_filings.py:332`) scans line-by-line and requires numbers on the same
   line as the label. Example: a 1,444-line filing produced **2** candidates, both
   header lines containing a date. Across the 116 extracted documents the median
   is 12 candidates, but 27 of 73 documents that contain "Revenue from
   operations" have no candidate for it.
3. **No row/column coordinates, period, or basis at extraction time.** Every
   value is flattened into `numeric_tokens`; quarterly, YTD and prior-year columns
   are indistinguishable, `basis_markers` is only a word count, and the stager
   requires a human to supply period/basis/units per fact.
4. **The staging allow-list excludes the growth metrics.** `stage_reviewed_facts`
   accepts PE, PB, EV_EBITDA, yield ratios, ROE, ROCE, D/E, earnings growth,
   shares, leases — but growth consumes `revenue`, `ebitda`, `pat`, `eps`,
   `operating_cash_flow`, `total_debt`, `total_equity`. There is no supported path
   to stage the statement facts `enrich_from_bse_facts` reads.
5. **Period is missing for 241 of 990 rows** (37 even among parsed docs) because
   `_period_end` depends on an announcement `PERIOD`/subject field that is
   sometimes blank.
6. **Duplicates and revisions are not resolved.** 24 symbol+period groups have
   2–3 filings (e.g. original + revision); `enrich_from_bse_facts` keeps the last
   fact by `period_end, recorded_at`, so a revised or wrong filing can silently
   win.
7. **Numeric OCR/font corruption.** Extracted text contains values like
   `279t.L6`, `2423.5C`, `!051.47`, `l1) Current tax`, so even a row-aware parser
   would need character repair.
8. **Discovery paginates only page 1** (`pageno: 1` in `_result_rows`), so long
   per-scrip result histories can be silently truncated.
9. **Zero facts were ever staged.** The 2026-12-02 cross-source validation
   explicitly concluded the flattened extraction could not establish row/column
   coordinates, so no BSE fact entered the ranking.

Net effect: BSE contributes **nothing** to current Growth or Value ranks, and the
daily BSE stage mostly burns time re-discovering dead links.

## 7. Yahoo status

Code is wired end-to-end:

- `market_analytics/yahoo_fundamentals.py` fetches `info` plus annual income,
  balance and cash-flow statements, quarterly balance sheet, TTM income and TTM
  cash-flow (`STATEMENT_ATTRS`), caches payloads in `yahoo_fundamentals_history`.
- `population_pipeline.py --step all` runs step 4/6 `yahoo`
  (`refresh_yahoo_fundamentals`, 30-day cache, 1 s pacing).
- `growth_ranking._extract_yahoo_observations` turns cached annual rows into
  `growth_financials` rows with basis `yahoo-unspecified`; Upstox skips fiscal
  years Yahoo covers. `input_inventory` merges Yahoo value metrics first.
- `daily_refresh_publish.py` calls the Value pipeline with `--step all`, so Yahoo
  **is** in the daily refresh.

But the database has **no `yahoo_fundamentals_history` table**, and no Growth row
has a Yahoo source. Either the Yahoo stage has never completed on this database,
or it fails before writing (the stage is not wrapped in try/except, unlike BSE,
so one unexpected error aborts `normalize`/`rank`). The serial design is also
slow: ~7 calls per symbol with 1 s delays ≈ 4+ hours for 2,600 symbols, so a daily
run can be cut off long before completion.

Recommended check on the running machine:
`python3 -m market_analytics.yahoo_fundamentals --limit 5` and inspect
`yahoo_fundamentals_history` before trusting Yahoo-based columns.

## 8. How to re-run ranks for an older date

Value (preview pipeline):

```sh
python3 -m market_analytics.value.provisional_ranking --as-of 2026-11-30
python3 publish_value_ranks.py        # or -m market_analytics.publishing.publish_value_ranks
```

Growth:

```sh
python3 -m market_analytics.growth.growth_ranking --snapshot-date 2026-11-30
python3 publish_growth_ranks.py       # or -m market_analytics.publishing.publish_growth_ranks
```

Important limitation: neither run reconstructs point-in-time fundamentals.
`growth_financials` has no as-of dimension and the Value inventory stores one
current merged snapshot. `--as-of` / `--snapshot-date` label the snapshot and, for
Value, choose the price date; the financial inputs are today's values. Genuine
historical ranks require stored dated snapshots (for Value: the existing
`value_provisional_rank_preview` dates).

## 9. Publishing ranks

`scripts/publish_ranks.sh` runs, in order:

```sh
python3 macro_factor_data.py
python3 publish_rank_history.py     # docs/ranks/*.json + ranks-index + sector-breadth
python3 publish_value_ranks.py      # docs/value-ranks/*.json (all DB snapshots)
python3 publish_growth_ranks.py     # docs/growth-ranks/*.json (all growth_scores snapshots)
git add docs && git commit ... && git push origin HEAD:main
```

So publishing is **all-or-nothing per pipeline**: every snapshot present in the
database is re-exported, and `publish_value_ranks` deletes snapshot files that are
no longer in the DB. There is **no per-stock or single-date publish flag**. To
publish one date, export it directly (or temporarily keep only that snapshot).
"Individual ranks" are visible per stock through the search/filter in
`docs/value.html` / `docs/growth.html`, reading the dated JSON row.

Pushing to `main` deploys GitHub Pages — treat `publish_ranks.sh` as a deployment,
not a local build.

## 10. What the daily refresh does

`python3 daily_refresh_publish.py` →
`market_analytics/scheduling/daily_refresh_publish.py`:

1. Skips weekends; fetches the official NSE Cash Market holiday calendar and
   **fails closed** (exit 2) if it cannot verify today's session.
2. Runs the Momentum scanner `new_code_transcipt_load_only.py` (failure is logged
   but does not stop the Value refresh).
3. Runs `market_analytics.value.population_pipeline --step all` with
   `--as-of <latest price date>`: reparse NSE candidates → populate NSE filings →
   BSE fallback (best effort) → **Yahoo refresh** → rebuild inventory → provisional
   ranking.
4. Runs `growth_ranking.py` (extract Yahoo/Upstox rows, NSE filings, BSE facts,
   derived ROE, score, write CSV + DB).
5. Publishes only if the Momentum snapshot and its price date equal the expected
   latest completed NSE session; otherwise exits 3 without publishing.
6. `scripts/publish_ranks.sh` exports all rank JSON and pushes `docs/` to `main`.

Value ranks are rebuilt from the inventory every run; Growth is rebuilt from
`growth_financials` (`extract_observations` deletes and rebuilds it first). Neither
uses the other's scores.

## 11. Known correctness caveats

- **Mixed statement bases across years.** Yahoo rows are `yahoo-unspecified` while
  NSE/Upstox rows are `consolidated`/`standalone`. Growth series can blend bases
  when Yahoo covers only some years, and derived ROE requires the previous year to
  share the latest row's basis.
- **Growth does not rescale for missing metrics; Value does.** A 60%-coverage
  Growth company can never score near 100, while a 80%-coverage Value company is
  rescaled to a 0–100 score. The two scores are not comparable.
- **Composite graph pages** (`growth-value.html`, `combined.html`) only plot stocks
  present in every ranked list, then min-max normalise ranks per source. Current
  overlap is 1,892 (Value∩Growth) and 1,880 (all three), so the graph works but
  ignores the long tail.
- **Coverage units differ by page and are handled:** Growth exports a 0–1 fraction
  (page multiplies by 100); Value exports 0–100.
- **BSE enrichment is effectively inert** until the staging allow-list and parser
  are fixed; do not read "BSE verified" as a live input.
- `docs/growth.html` footer still says sources are only Upstox and NSE filings;
  it predates the Yahoo/BSE integration.
