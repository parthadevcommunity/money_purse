# Reusable BSE result-filing ingestion

`value/bse_filings.py` discovers BSE result announcements for the symbols
whose latest Value inventory says no NSE filing was parsed. It matches the
official active BSE equity list by ISIN, saves each attachment to the filing
registry, downloads the original PDF under `data/raw/bse_filings/`, and stores
searchable PDF text plus financial-row candidates in
`value_bse_pdf_extractions`.

Run the full current target set and resume existing downloads with:

```sh
python3 -m value.bse_filings
```

Run a small symbol pilot, or limit discovery while diagnosing:

```sh
python3 -m value.bse_filings --symbol 3BBLACKBIO
python3 -m value.bse_filings --limit 10 --discover-only
python3 -m value.bse_filings --retry-failed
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
