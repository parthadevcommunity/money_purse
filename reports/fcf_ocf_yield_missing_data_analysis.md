# FCF / OCF Yield Missing-Data Analysis

Date: 2026-12-08  
Scope: non-financial Value universe (financial/bank sectors excluded by design).  
Source: `nse_stock_prices.sqlite3` → `value_metric_input_inventory`, `stock_classifications`, `value_rendered_filing_imports`, `yahoo_fundamentals_history`, `upstox_fundamentals_history`.

## Summary

- Inventory size: 2,656 symbols.
- Non-financial symbols missing at least one cash-flow yield: **77** (54 missing both FCF and OCF yield; 18 FCF-only; 5 OCF-only).
- FCF yield missing (non-financial): **72**; OCF yield missing: **59**.
- The dominant cause is **missing trailing-twelve-month (TTM) cash-flow inputs**, not missing market data:
  - 31 symbols have **no parsed NSE filing** at all.
  - 39 symbols have a parsed filing but **TTM periods are incomplete** (the TTM formula needs the FY-ended March filing plus the matching prior-year YTD filing).
  - 2 symbols have TTM OCF but **TTM capex** could not be derived.
- Yahoo supplies operating cash flow (mostly annual, via `info.operatingCashflow`) for ~48 of the 54 non-financial both-missing symbols, but **market capitalisation is missing for the same set** (no shares outstanding), so OCF yield still cannot be computed; capex is also unavailable, so FCF yield cannot be computed.
- Upstox payloads exist for 71 of 77 symbols and expose annual "Cash flow from Operations", but **no CapEx line** and only annual (not TTM) periods, so they cannot supply TTM FCF or TTM OCF yield.
- Market capitalisation is the binding constraint for the Yahoo path: 29 symbols lack shares (all of which also lack an NSE filing), and Yahoo `info.marketCap` is absent for the same 29. For the remaining symbols market cap exists but cash-flow inputs are missing.
- A filing-period (single-period) FCF/OCF yield is already computed and available for **26** of the 54 both-missing symbols, but the ranking currently uses only TTM yields.

## Coverage impact

Non-financial coverage distribution (weight points out of 100):

| Coverage | Symbols |
|---|---:|
| 100 | 2,280 |
| 95 | 17 |
| 90 | 1 |
| 85 | 15 |
| 80 | 4 |
| 75 | 51 |
| ≤50 | 7 |

- 51 non-financial symbols sit at **75% coverage** (both FCF + OCF yield missing) and are therefore `INCOMPLETE` at the current 80% `MINIMUM_COVERAGE`.
- 15 symbols at 85% coverage (FCF only) already pass the 80% threshold and rank, just without the FCF factor.
- Lowering `MINIMUM_COVERAGE` 80 → 75 would make the 51 both-missing symbols rankable without any data backfill, but their cash-flow factors would be silently ignored.

## Root causes in detail

1. **No NSE filing (31 symbols).** No rendered filing import exists, so OCF, capex, debt, equity and TTM are all unavailable from NSE. Yahoo supplies OCF for ~24 of these but no capex; Upstox supplies annual OCF only.
2. **TTM periods incomplete (39 symbols).** The `_ttm_cash_flows` / `_ttm_income_statement` functions require three aligned filings (FY-ended March + current YTD + matching prior-year YTD) with consistent basis, currency, scale, audit status and capex definition. Missing the prior-year quarter filing is the usual blocker (`two_nse_annual_pat_periods_missing`, `nse_income_ttm_periods_incomplete`).
3. **TTM capex gap (2 symbols).** TTM OCF is available but TTM capex could not be derived (capex definition mismatch across periods).
4. **EV gap (4 OCF-only symbols).** Market cap present but enterprise value missing because total debt or cash is missing.

## Why the existing fallbacks do not rescue FCF

- **Yahoo** (`value_candidates`): statement frames are empty for these symbols; `info.operatingCashflow` is present for ~48 of them and `info.freeCashflow` for ~48, but `sharesOutstanding`/`marketCap` are `None` for the same 29 no-shares symbols, so neither OCF yield nor FCF yield can be computed; where shares do exist, capex is still missing so FCF yield stays null.
- **Upstox**: cash-flow statement has no CapEx line (only "Cash flow from Operations" and "Cash flow from Investing"); the module explicitly documents that CapEx/debt/shares are unavailable. Only annual periods are exposed, not quarterly, so TTM cannot be derived.
- **Filing-period yields**: computed (`fcf_yield_filing_period_pct`, `ocf_ev_yield_filing_period_pct`) with period-alignment guards. As of 2026-12-09 the ranking uses them only when the corresponding TTM value is unavailable, and records the selected basis in `sources_json`.

## Implementation status (2026-12-09)

Option 2 is implemented in `market_analytics/value/input_inventory.py` and used by the provisional Value preview:

- TTM remains preferred; the aligned filing-period yield fills only a missing TTM value.
- `sources_json` now carries `selected_cash_flow_yield_basis` with the selected value, TTM value, filing-period value, basis (`TTM` or `FILING_PERIOD`), period end, statement basis, and formula.
- After rebuilding the inventory and the 2026-12-08 preview, the non-financial both-missing count fell from 55 to 29, and 25 additional symbols received a rank (2,317 → 2,342). Five symbols with filing-period yields still fail on other missing metrics or universe coverage.

## Options to improve

| # | Option | Rescues | Effort | Risk / notes |
|---|---|---:|---|---|
| 1 | Lower `MINIMUM_COVERAGE` 80 → 75 | 51 | trivial | Cash-flow factors silently dropped; ranking no longer reflects cash generation for those symbols. Needs explicit product decision (currently deferred). |
| 2 | Use filing-period yields as fallback when TTM yield is missing | 26 | small | Mixes TTM and single-period yields across symbols; must be flagged in `metrics_json` / `missing_metrics`. Period-alignment guards already exist. |
| 3 | Backfill missing prior-period NSE filings and re-parse | 39+ | medium | Requires filing discovery + download + parse for missing quarters; highest fidelity, keeps TTM basis consistent. |
| 4 | Treat Upstox annual OCF as a proxy for TTM OCF | ~26 | small–medium | Annual vs TTM mismatch; capex still missing so FCF remains unavailable. Only helps OCF yield. |
| 5 | Derive capex from investing cash flow (Upstox) | few | medium | Investing cash flow includes non-capex items; not auditable; contradicts verified-filing policy. |
| 6 | Impute missing capex/OCF from sector medians | all | small | Not auditable; rejected by project policy (no unverified facts in ranking). |

## Recommendations

1. **Do not lower the threshold unilaterally** (Option 1) without a product decision; the 80% bar exists to keep cash-flow quality in the score. If the goal is "include more growth names", prefer Option 2 or 3.
2. **Option 2 is implemented** (filing-period fallback): it preserves a cash-flow signal while keeping TTM preferred, and the selected basis is recorded in the source metadata.
3. **Run Option 3 in parallel** for the 39 TTM-incomplete symbols: target the missing prior-year quarter filings (especially September-quarter symbols, which need the prior September filing).
4. **For the 31 no-filing symbols**, attempt NSE filing discovery first. Yahoo annual OCF is present for ~24 of them but cannot produce a yield without shares/market cap, so keep FCF/OCF yield missing rather than imputing.
5. Keep Option 5/6 out of the ranking pipeline; they violate the verified-filing provenance policy.

## Decision points for the user

- Approve lowering `MINIMUM_COVERAGE` 80 → 75, or keep 80 and rely on backfill.
- Approve mixing filing-period yields into the TTM ranking (Option 2) vs. a separate provisional flag.
- Prioritise NSE filing backfill (Option 3) vs. Yahoo annual OCF proxy (Option 4) for the no-filing set.
PY