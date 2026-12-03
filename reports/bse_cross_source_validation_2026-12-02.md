# BSE cross-source validation

- Review date: 2026-12-02
- Method: compare BSE filing values with company-hosted documents and independent financial-data sources; preserve period, basis, units, and rounding.
- Result: two filings reviewed. No raw statement facts were written to the ranking inventory because the current BSE PDF parser does not preserve reliable row/column mappings.

## INDOKEM — validated at displayed precision

Filing: quarter and half-year ended 2026-09-30; unaudited consolidated results; amounts in ₹ lakh. BSE filing attachment: `0fcda22c-3ea4-ec0c-8dd9-4981a7be5f46.pdf`.

| Consolidated measure | Filing | Converted | Independent comparison | Outcome |
|---|---:|---:|---:|---|
| Q2 income from operations | 4,725 lakh | ₹47.25 crore | Screener Sep 2026 sales ₹47.25 crore | Match |
| Q2 profit before tax | 43 lakh | ₹0.43 crore | Screener Sep 2026 PBT ₹0.43 crore | Match |
| Q2 profit after tax | 43 lakh | ₹0.43 crore | Screener Sep 2026 net profit ₹0.43 crore | Match |

The issuer-hosted PDF reproduces the BSE result and confirms the consolidated basis and units. Screener independently matches the Q2 headline values after conversion. Its displayed Sep 2026 consolidated series is therefore suitable as a cross-check, not as a substitute for the filing. The PDF also reports H1 PAT of ₹150 lakh; no independent H1 match was established in this pass, so that number remains filing-only.

## HBPOR — matched at ₹0.01 crore precision; one provider outlier

Filing: quarter and half-year ended 2026-09-30; unaudited consolidated results; amounts in ₹ lakh. BSE attachment recorded in the review queue: `081cb74d-f2a3-479e-8cba-3c76af04a1b0.pdf`.

| Consolidated measure | BSE filing extraction | Converted | Independent comparison | Outcome |
|---|---:|---:|---|---|
| Q2 revenue from operations | 477.54 lakh | ₹4.7754 crore | Screener and Trendlyne ₹4.78 crore; S&P Capital IQ syndicated result ₹47.75 million | Matches at displayed precision |
| Q2 profit before tax | (23.98) lakh | (₹0.2398 crore) | Screener (₹0.24 crore); Business Standard table rounds to (₹0.26 crore) | Screener matches; Business Standard is an outlier |
| Q2 profit after tax | (28.27) lakh | (₹0.2827 crore) | Screener and Trendlyne (₹0.28 crore), EPS (₹0.26); S&P Capital IQ syndicated result net loss ₹2.79 million | Matches at ₹0.01 crore precision; S&P number is ₹0.37 lakh higher |

The full filing-sourced summary reports ₹477.54 lakh revenue, ₹23.98 lakh loss before tax, ₹28.27 lakh loss after tax, and EPS of (₹0.26). Screener independently matches PBT and PAT when rounded to ₹0.01 crore; Trendlyne independently matches PAT and EPS. S&P Capital IQ's syndicated result is slightly higher on loss after tax (₹27.90 lakh), while Business Standard shows PBT loss as ₹26 lakh; do not silently blend these provider values. For inventory use, revenue and PAT are corroborated at ₹0.01 crore precision, while exact lakh-level PAT and PBT should retain the filing values and source-note the provider discrepancies. The consolidated review note says one subsidiary was reviewed by another auditor and five subsidiaries plus one associate were not auditor-reviewed; preserve this qualification.

## Disposition

- INDOKEM Q2 consolidated income from operations, PBT, and PAT: cross-source validated at displayed precision.
- HBPOR Q2 consolidated revenue: cross-source validated at displayed precision.
- HBPOR Q2 consolidated PBT: provider discrepancy remains (Screener rounds filing value to ₹0.24 crore; Business Standard reports ₹0.26 crore loss).
- HBPOR Q2 consolidated PAT: corroborated at ₹0.01 crore precision by Screener and Trendlyne; S&P Capital IQ syndicated value differs by ₹0.37 lakh.
- No facts were staged as `VERIFIED` in the ranking database. Current ingestion accepts only selected reviewed metrics, and the flattened extraction cannot safely establish row/column coordinates for these statement facts. Preserve the external checks as evidence until layout-aware extraction or manual structured review is available.

## Sources

- INDOKEM investor page and official September 2026 results PDF: https://www.indokem.co.in/investors.php
- INDOKEM consolidated quarterly series (Screener): https://www.screener.in/company/INDOKEM/consolidated/
- HBPOR consolidated filing summary (Trendlyne): https://trendlyne.com/latest-news/BSE-Announcements/3817/HBPOR/hb-portfolio-ltd/
- HBPOR consolidated quarterly figures (Screener): https://www.screener.in/company/HBPOR/consolidated/
- HBPOR consolidated quarterly table (Business Standard): https://www.business-standard.com/amp/companies/quarterly-results/hb-portfolio-ltd-quarterly-results-22371
- HBPOR results (S&P Capital IQ syndicated by MarketScreener): https://in.marketscreener.com/news/hb-portfolio-limited-reports-earnings-results-for-the-second-quarter-and-six-months-ended-september-ce785fd3db80f522
