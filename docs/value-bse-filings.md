# Reusable BSE result-filing ingestion

`value/bse_filings.py` discovers BSE result announcements for the symbols
whose latest Value inventory says no NSE filing was parsed. It matches the
official active BSE equity list by ISIN, saves each attachment to the filing
registry, downloads the original PDF under `data/raw/bse_filings/`, and stores
searchable PDF text plus financial-row candidates in
`value_bse_pdf_extractions`.

Run the full current target set and resume existing downloads with:

```sh
python3 -m market_analytics.value.bse_filings
```

Run a small symbol pilot, or limit discovery while diagnosing:

```sh
python3 -m market_analytics.value.bse_filings --symbol 3BBLACKBIO
python3 -m market_analytics.value.bse_filings --limit 10 --discover-only
python3 -m market_analytics.value.bse_filings --retry-failed
```

The source URL and PDF SHA-256 are retained in the shared filing registry.
After extracted text and candidates commit to SQLite, the local PDF is deleted
to avoid accumulating binaries; it can be fetched again from its source URL if
needed. Reruns deduplicate on symbol, filing metadata and attachment URL. The
parser extracts text and candidate rows but deliberately does not mark any amount as
verified or write it to `value_external_financial_facts`. A reviewer or a
subsequent approved parser must confirm company, statement, basis, period,
currency/scale and audit status before facts can feed rankings. Image-only PDFs
are flagged `OCR_REQUIRED`; they need an OCR stage before automated extraction.

BSE's public result-announcement endpoint rejects broad date windows, so the
scanner queries overlapping-safe 350-day segments for the requested lookback.

## Review and stage ranking facts

Export the extracted candidates and filing provenance into a human-review queue:

```sh
python3 -m market_analytics.value.bse_filings --export-review-queue /tmp/bse_review.json
```

After checking the PDF itself, prepare a JSON list of reviewed facts. Each fact
must include `filing_id`, ISO `period_end`, supported `metric`, numeric `value`,
`statement_basis` (`STANDALONE` or `CONSOLIDATED`), `currency`, `source_scale`,
`audit_status`, `source_label`, `raw_values`, `reviewed_by`, and a specific
`verification_note`. Currency and scale must use an explicit INR unit or
`NOT_APPLICABLE` for ratios. Supported metrics are PE, PB, EV_EBITDA,
FCF_YIELD/FCF_YIELD_TTM_PCT, OCF_EV_YIELD/OCF_EV_YIELD_TTM_PCT, ROE, ROCE,
DEBT_EQUITY, EARNINGS_GROWTH, SHARES_OUTSTANDING and LEASE_LIABILITIES.

Then stage only that reviewed list:

```sh
python3 -m market_analytics.value.bse_filings --stage-reviewed-facts /path/to/reviewed_facts.json
```

The importer checks that each filing was extracted from an official BSE URL and
stores the fact as `VERIFIED` with its source URL and review trail. The Value
inventory uses these facts only when the equivalent NSE-derived metric is
missing. Raw statement line items are not direct ranking metrics: cash-flow
yields and TTM-derived income metrics still need a period-aligned calculation
path before they can safely fill ranking gaps.
