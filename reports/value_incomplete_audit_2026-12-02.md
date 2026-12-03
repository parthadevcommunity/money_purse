# Value incomplete-stocks audit

- Audit generated: 2026-12-02 (Asia/Kolkata)
- Rank/input snapshot: 2026-12-01
- Current preview: 1,886 `PROVISIONAL_REVIEW`, 472 `INCOMPLETE`, 2,358 total sector stocks (rebuilt 2026-12-02).
- Row groups are mutually exclusive: each currently incomplete symbol appears exactly once below. Metric and normalization causes can overlap within a row.
- Rank coverage requires at least 80 of 100 weighted points. A missing NSE filing is not itself a ranking blocker when metric inputs are available from another source. Negative P/E, P/B, EV/EBITDA, and debt/equity values are valid inputs and count toward coverage; they receive the lowest score for those metrics. Zero-denominator ratios remain undefined.
- `NO_IMPORT` means the local database has no row in `value_rendered_filing_imports` for that symbol. The collector does not persist a per-symbol “no feed match” outcome, so this does not prove NSE has no filing.

## Work completed in this pass

The inventory previously preferred the latest Consolidated filing even when its matched TTM chain was incomplete. It now tries another basis only when that basis has a complete, unit/period-checked TTM cash-flow chain and TTM income chain. It keeps the selected basis consistent across the current filing and all matched periods.

- Applied the fallback to 57 symbols with an alternative complete filing chain; 53 now pass the 80% gate and have a provisional rank.
- 4 more selected the complete alternative chain but remain incomplete due to other missing metrics.
- No production Value scores were written. The preview is review-only.

### Newly ranked by the basis fallback

| Rank | Symbol | Company | Coverage | Selected basis |
|---:|---|---|---:|---|
| 14 | WEBELSOLAR | Websol Energy System Limited | 100% | Standalone (complete matched TTM chain) |
| 43 | KHAITANLTD | Khaitan (India) Limited | 100% | Standalone (complete matched TTM chain) |
| 91 | PATINTLOG | Patel Integrated Logistics Limited | 100% | Standalone (complete matched TTM chain) |
| 265 | WANBURY | Wanbury Limited | 100% | Standalone (complete matched TTM chain) |
| 280 | DATAPATTNS | Data Patterns (India) Limited | 100% | Standalone (complete matched TTM chain) |
| 281 | DHANUKA | Dhanuka Agritech Limited | 100% | Standalone (complete matched TTM chain) |
| 292 | JAGSNPHARM | Jagsonpal Pharmaceuticals Limited | 100% | Standalone (complete matched TTM chain) |
| 303 | VAISHALI | Vaishali Pharma Limited | 100% | Standalone (complete matched TTM chain) |
| 320 | NAVNETEDUL | Navneet Education Limited | 100% | Standalone (complete matched TTM chain) |
| 351 | DALMIASUG | Dalmia Bharat Sugar and Industries Limited | 100% | Standalone (complete matched TTM chain) |
| 380 | MODTHREAD | Modern Threads (India) Limited | 100% | Standalone (complete matched TTM chain) |
| 404 | ROHLTD | Royal Orchid Hotels Limited | 100% | Standalone (complete matched TTM chain) |
| 457 | GMBREW | GM Breweries Limited | 100% | Standalone (complete matched TTM chain) |
| 474 | AMDIND | AMD Industries Limited | 100% | Standalone (complete matched TTM chain) |
| 517 | GULFPETRO | GP Petroleums Limited | 100% | Standalone (complete matched TTM chain) |
| 564 | MOIL | MOIL Limited | 100% | Standalone (complete matched TTM chain) |
| 632 | HECPROJECT | HEC Infra Projects Limited | 100% | Standalone (complete matched TTM chain) |
| 736 | MANAKALUCO | Manaksia Aluminium Company Limited | 100% | Standalone (complete matched TTM chain) |
| 744 | RUBYMILLS | The Ruby Mills Limited | 100% | Standalone (complete matched TTM chain) |
| 778 | VIKRAN | Vikran Engineering Limited | 95% | Standalone (complete matched TTM chain) |
| 849 | GROBTEA | The Grob Tea Company Limited | 100% | Standalone (complete matched TTM chain) |
| 852 | SHANTIGOLD | Shanti Gold International Limited | 95% | Standalone (complete matched TTM chain) |
| 945 | STOVEKRAFT | Stove Kraft Limited | 100% | Standalone (complete matched TTM chain) |
| 947 | DIVGIITTS | Divgi Torqtransfer Systems Limited | 100% | Standalone (complete matched TTM chain) |
| 972 | MAGNUM | Magnum Ventures Limited | 85% | Standalone (complete matched TTM chain) |
| 975 | RPGLIFE | RPG Life Sciences Limited | 100% | Standalone (complete matched TTM chain) |
| 1033 | DSKULKARNI | DS Kulkarni Developers Limited | 80% | Standalone (complete matched TTM chain) |
| 1091 | TIMKEN | Timken India Limited | 100% | Standalone (complete matched TTM chain) |
| 1136 | AHCL | Anlon Healthcare Limited | 100% | Standalone (complete matched TTM chain) |
| 1155 | KSHITIJPOL | Kshitij Polyline Limited | 100% | Standalone (complete matched TTM chain) |
| 1168 | NARMADA | Narmada Agrobase Limited | 100% | Standalone (complete matched TTM chain) |
| 1198 | NDLVENTURE | NDL Ventures Limited | 100% | Standalone (complete matched TTM chain) |
| 1227 | TIRUMALCHM | Thirumalai Chemicals Limited | 85% | Standalone (complete matched TTM chain) |
| 1256 | SHREEPUSHK | Shree Pushkar Chemicals & Fertilisers Limited | 100% | Standalone (complete matched TTM chain) |
| 1276 | UTLSOLAR | Fujiyama Power Systems Limited | 95% | Standalone (complete matched TTM chain) |
| 1281 | GLOTTIS | Glottis Limited | 95% | Standalone (complete matched TTM chain) |
| 1363 | DCI | Dc Infotech And Communication Limited | 100% | Standalone (complete matched TTM chain) |
| 1381 | VSTL | Vibhor Steel Tubes Limited | 100% | Standalone (complete matched TTM chain) |
| 1490 | TTL | T T Limited | 100% | Standalone (complete matched TTM chain) |
| 1499 | STEELXIND | STEEL EXCHANGE INDIA LIMITED | 100% | Standalone (complete matched TTM chain) |
| 1550 | DAVANGERE | Davangere Sugar Company Limited | 85% | Standalone (complete matched TTM chain) |
| 1575 | E2E | E2E Networks Limited | 100% | Standalone (complete matched TTM chain) |
| 1587 | DIAMONDYD | Prataap Snacks Limited | 100% | Standalone (complete matched TTM chain) |
| 1615 | GVPTECH | GVP Infotech Limited | 85% | Standalone (complete matched TTM chain) |
| 1631 | RATNAVEER | Ratnaveer Precision Engineering Limited | 100% | Standalone (complete matched TTM chain) |
| 1650 | TARACHAND | Tara Chand InfraLogistic Solutions Limited | 100% | Standalone (complete matched TTM chain) |
| 1672 | ORIENTTECH | Orient Technologies Limited | 85% | Standalone (complete matched TTM chain) |
| 1673 | VHLTD | Viceroy Hotels Limited | 100% | Standalone (complete matched TTM chain) |
| 1675 | GUJTHEM | Gujarat Themis Biosyn Limited | 100% | Standalone (complete matched TTM chain) |
| 1688 | VGL | VARVEE GLOBAL LIMITED | 85% | Standalone (complete matched TTM chain) |
| 1700 | ATHERENERG | Ather Energy Limited | 85% | Standalone (complete matched TTM chain) |
| 1720 | ASIANHOTNR | Asian Hotels (North) Limited | 85% | Standalone (complete matched TTM chain) |
| 1721 | SGIL | Synergy Green Industries Limited | 85% | Standalone (complete matched TTM chain) |

## Current NSE discovery diagnosis

Checked 228 no-import symbols against NSE on 2026-12-02T10:13:30+05:30 (Asia/Kolkata): 2,640 rows in the active equity master and 31,595 rows in the current Integrated Filing–Financials feed.

- **225** are in the current active equity master but have **no matching financial-filing row in the feed**. This rules out a parser error for this check because there was no matching record to fetch. It does not prove the company has no financial filing on other NSE pages or BSE.
- **3** are absent from the current NSE active equity master: `LAL` and `UMIYA-MRO` (no local company/ISIN mapping), and `RAJVIR` (local label Rajvir Industries Limited; ISIN `INE011H01014`). RAJVIR’s ISIN was also absent from today’s active NSE master; none of the three has a local Upstox instrument-master mapping. Verify symbol history/listing status before financial backfill.
- Of the active no-feed group, **96** have an archived Upstox snapshot; **95** currently supply at least one scoring input. The other **130** have zero scoring coverage in the preview.

### Spelling and URL recheck (2026-12-02)

Rechecked the same 228 no-import symbols against a second fetch of NSE's active equity master and Integrated Filing–Financials feed. The second feed contained 31,531 rows and 2,459 unique symbols.

- Exact symbol matches: **0**. Exact company-name matches: **0**.
- The feed response has no ISIN field. Fuzzy company-name search found candidates for 31 symbols (62 candidates checked); **0** candidates had the same ISIN in the active equity master. The apparent near-matches are therefore not safe spelling corrections.
- For the **225 active symbols with no feed record**, there is no filing URL in this feed to download or retry. No NSE URL is currently identified for them through this endpoint. Finding filings for those symbols requires checking alternate NSE filing pages or BSE.
- Rechecked all **20** historical `FETCH_FAILED` import records elsewhere in the database against the current feed. All 20 have current filing metadata. Four old iXBRL URLs (`SAMBHV`, `SHREEPUSHK`, `TIRUMALCHM`, `TOTAL`) now return HTTP 200 on retry; their import rows still show `FETCH_FAILED`, so the successful response has not yet been parsed and staged. The other four iXBRL URLs (`GANGAFORGE`, `GPTHEALTH`, `KRITI`, `LINC`) still return 404. Their current feed XBRL alternatives return HTTP 200, but the rendered-filing importer does not parse those XML files. The remaining 8 historical failures had blank old URLs; the current feed provides XBRL URLs that responded successfully, which also need an XBRL import path.
- The 20 historical failures are not members of the 225-symbol no-feed group. A successful HTTP download is not counted as a repaired import until the filing is parsed, validated, and stored.

### BSE cross-check (2026-12-02)

Matched all 225 active NSE/no-feed symbols to BSE's active Equity scrip list by ISIN. **All 225 are also active on BSE**, so these are dual-listed companies, not BSE-only companies. The 3 other no-import symbols did not have an ISIN in the local universe and were not part of this ISIN match.

Queried BSE financial-result announcements for the last 365 days (the endpoint returned HTTP 400 for a three-year range). **208 of 225** had one or more result announcements; **17** had no result returned by that query: `ANKITMETAL`, `CRYSTALCP`, `EMPIND`, `FEL`, `FELDVR`, `FLFL`, `GENSOL`, `GOLDENTOBC`, `HDIL`, `IL&FSTRANS`, `LAKPRE`, `MAHACOAL`, `MEP`, `MORARJEE`, `ORTEL`, `UPHOT`, `VADILENT`.

This confirms BSE has an alternate filing trail for most of the 225. The reusable downloader/parser was added in `value/bse_filings.py` and run against this set:

- **845** attachment links were discovered for the 225 symbols; **752** currently return 404 and are stored as retryable `FETCH_FAILED` rows.
- **103** PDFs downloaded and had searchable text extracted; the database contains 86 with financial-row candidates and 17 with no matching financial rows. Filing periods were identified from announcement text for 648 of 855 BSE registry rows; the remaining subjects need document-level period extraction. Extracted text, candidate values, URL and checksum are stored in SQLite; the local PDFs were deleted after the database write.
- No extracted amount has been marked verified or written into `value_external_financial_facts`. Table basis, period alignment and units still need structured validation before financial values can affect rank inputs.

The discovery-only BSE result scan is saved at `/tmp/bse_results_check_2026-12-02.json`. The reusable commands and data handling are documented in `docs/value-bse-filings.md`.

## Negative ratio handling (2026-12-02)

The ratio formulas retain signed results when a denominator is negative; a zero denominator remains undefined and is kept missing. Examples: positive market cap divided by negative TTM PAT produces negative P/E; positive EV divided by negative EBITDA produces negative EV/EBITDA. Negative growth, return and yield values keep their ordinary numeric ordering, so they rank below positive values.

For P/E, P/B, EV/EBITDA and debt/equity, a negative value signals losses or negative equity. Those observations now count toward coverage but receive the bottom metric score (0) rather than winning the “lower multiple is better” percentile. Positive observations are compared against the nonnegative peer cohort. Rebuilding the 2026-12-01 provisional preview retained 311 negative P/E, 149 negative EV/EBITDA, 75 negative P/B and 67 negative debt/equity observations. These values are not listed as missing. The latest preview has **1,886** provisional ranks and **472** incomplete rows; the remaining incomplete stocks lack other metrics or sufficient sector coverage.

## Current incomplete stocks (2026-12-02 rebuild)

Only metrics that are actually unavailable appear in each group. Negative P/E, P/B, EV/EBITDA, or debt/equity values are present inputs; they count toward coverage and receive the lowest score for those metrics. A stock with a negative value remains listed only when it has other missing metrics.

### Missing: DEBT_EQUITY, EARNINGS_GROWTH, EV_EBITDA, FCF_YIELD, OCF_EV_YIELD, PB, PE, ROCE, ROE (149 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `FELDVR` | Future Enterprises Limited | 0% | 2026-11-27 | none |
| `HALDYNGL` | Haldyn Glass Limited | 0% | none | none |
| `HAZOOR` | Hazoor Multi Projects Limited | 0% | none | none |
| `HEADSUP` | Heads UP Ventures Limited | 0% | none | 2026-06-30 / Consolidated |
| `IL&FSTRANS` | IL&FS Transportation Networks Limited | 0% | none | none |
| `IMPEXFERRO` | Impex Ferro Tech Limited | 0% | none | 2026-06-30 / Standalone |
| `INDOKEM` | Indokem Limited | 0% | none | none |
| `INVPRECQ` | Investment & Precision Castings Limited | 0% | none | none |
| `IPRINGLTD` | IP Rings Limited | 0% | none | none |
| `ISTLTD` | I S T Limited | 0% | none | none |
| `ITL` | ITL Industries Limited | 0% | none | none |
| `IWP` | The Indian Wood Products Company Limited | 0% | none | none |
| `JENBURPH` | Jenburkt Pharmaceuticals Limited | 0% | none | none |
| `JKSHAH` | J.K.Shah Commerce Education Limited | 0% | none | 2026-06-30 / Standalone |
| `KAMAHOLD` | Kama Holdings Limited | 0% | none | none |
| `KAMANWALA` | Kamanwala Housing Construction Limited | 0% | none | none |
| `KANCHI` | Kanchi Karpooram Limited | 0% | none | none |
| `KANCOTEA` | Kanco Tea & Industries Limited | 0% | none | none |
| `KDGREEN` | KD Green Industries Limited | 0% | none | none |
| `KENNAMET` | Kennametal India Limited | 0% | none | none |
| `KIRLFER` | Kirloskar Ferrous Industries Limited | 0% | none | none |
| `KLBRENG-B` | Kilburn Engineering Limited | 0% | none | none |
| `KMCSHIL` | K M C Speciality Hospitals (India) Limited | 0% | none | none |
| `KOTIC` | Kothari Industrial Corporation Limited | 0% | none | none |
| `KOVAI` | Kovai Medical Center & Hospital Limited | 0% | none | none |
| `KPL` | Kwality Pharmaceuticals Limited | 0% | none | none |
| `KSB` | Ksb Limited | 0% | none | 2026-09-30 / Consolidated |
| `KSE` | KSE Limited | 0% | none | none |
| `LAHOTIOV` | Lahoti Overseas Limited | 0% | none | none |
| `LAKPRE` | Lakshmi Precision Screws Limited | 0% | none | none |
| `LAKSHMIMIL` | Lakshmi Mills Company Limited | 0% | none | none |
| `LAL` |  | 0% | none | none |
| `LEENEE` | Lee & Nee Softwares Exports Limited | 0% | none | none |
| `LOTUSCHO` | Lotus Chocolate Company Limited | 0% | none | none |
| `MADHAVIPL` | Madhav Infra Projects Limited | 0% | none | none |
| `MAFATIND` | Mafatlal Industries Limited | 0% | none | none |
| `MAHACOAL` | Mahanadi Coalfields Limited | 0% | none | none |
| `MAJESAUT` | Majestic Auto Limited | 0% | none | none |
| `MAKERSL` | Makers Laboratories Limited | 0% | none | none |
| `MCCHRLS-B` | Mac Charles India Limited | 0% | none | none |
| `MEDICAPQ` | Medi Caps Limited | 0% | none | none |
| `MENNPIS` | Menon Pistons Limited | 0% | none | none |
| `MEP` | MEP Infrastructure Developers Limited | 0% | none | none |
| `MERCANTILE` | Mercantile Ventures Limited | 0% | none | none |
| `METROGLOBL` | Metroglobal Limited | 0% | none | none |
| `MIIL` | Meghna Infracon Infrastructure Limited | 0% | none | none |
| `MINALIND` | Minal Industries Limited | 0% | none | none |
| `MITSU` | Mitsu Chem Plast Limited | 0% | none | none |
| `MKEXIM` | M.K. Exim (India) Limited | 0% | none | none |
| `MLKFOOD` | Milkfood Limited | 0% | none | none |
| `MMWL` | Media Matrix Worldwide Limited | 0% | none | none |
| `MOHITE` | Mohite Industries Limited | 0% | none | none |
| `MORARJEE` | Morarjee Textiles Limited | 0% | none | none |
| `MPDL` | MPDL Limited | 0% | none | none |
| `MSL` | Mangalam Seeds Limited | 0% | none | none |
| `MYSORPETRO` | Mysore Petro Chemicals Limited | 0% | none | none |
| `NAGAFERT` | Nagarjuna Fertilizers and Chemicals Limited | 0% | none | 2026-06-30 / Consolidated |
| `NATIONSTD` | National Standard (India) Limited | 0% | none | none |
| `NEAGI` | Neelamalai Agro Industries Limited | 0% | none | none |
| `NICCOPAR` | Nicco Parks & Resorts Limited | 0% | none | none |
| `NILE` | Nile Limited | 0% | none | none |
| `NIRLON` | Nirlon Limited | 0% | none | none |
| `NITTAGELA` | Nitta Gelatin India Limited | 0% | none | none |
| `NTCIND` | NTC Industries Limited | 0% | none | none |
| `ONEGLOBAL` | One Global Service Provider Limited | 0% | none | none |
| `ONIXSOLAR` | Onix Solar Energy Limited | 0% | none | none |
| `OPTIFIN` | Optimus Finance Limited | 0% | none | none |
| `ORIRAIL` | Oriental Rail Infrastructure Limited | 0% | none | none |
| `ORTEL` | Ortel Communications Limited | 0% | none | none |
| `OSIAHYPER` | Osia Hyper Retail Limited | 0% | none | 2025-12-31 / Standalone |
| `PACIFICI` | Pacific Industries Limited | 0% | none | none |
| `PANCHMAHQ` | Panchmahal Steel Limited | 0% | none | none |
| `PANORAMA` | Panorama Studios International Limited | 0% | none | none |
| `PARNAXLAB` | Parnax Lab Limited | 0% | none | none |
| `PARSVNATH` | Parsvnath Developers Limited | 0% | none | 2025-12-31 / Consolidated |
| `PBMPOLY` | PBM Polytex Limited | 0% | none | none |
| `PERMAGN` | Permanent Magnets Limited | 0% | none | none |
| `PHOENXINTL` | Phoenix International Limited | 0% | none | none |
| `POEL` | POCL Enterprises Limited | 0% | none | none |
| `POLYSPIN` | Polyspin Exports Limited | 0% | none | none |
| `PRADPME` | Pradeep Metals Limited | 0% | none | none |
| `PRAVEG` | Praveg Limited | 0% | none | none |
| `PREMCO` | Premco Global Limited | 0% | none | none |
| `QUINT` | Quint Digital Limited | 0% | none | none |
| `RAIN` | Rain Industries Limited | 0% | none | 2026-09-30 / Consolidated |
| `RAJESHEXPO` | Rajesh Exports Limited | 0% | none | 2026-06-30 / Consolidated |
| `RAJPALAYAM` | Rajapalayam Mills Limited | 0% | none | none |
| `RAJVIR` | Rajvir Industries Limited | 0% | none | none |
| `RKEC` | RKEC Projects Limited | 0% | none | 2025-12-31 / Consolidated |
| `RRECL` | RDB Real Estate Constructions Limited | 0% | none | none |
| `RRIL` | RRIL Limited | 0% | none | none |
| `RSYSTEMS` | R Systems International Limited | 0% | none | 2026-09-30 / Consolidated |
| `RTSPOWR` | RTS Power Corporation Limited | 0% | none | none |
| `SAB` | SAB Industries Limited | 0% | none | none |
| `SAMBANDAM` | Sambandam Spinning Mills Limited | 0% | none | none |
| `SANOFI` | Sanofi India Limited | 0% | none | 2026-09-30 / Standalone |
| `SANOFICONR` | Sanofi Consumer Healthcare India Limited | 0% | none | 2026-09-30 / Standalone |
| `SAPPL` | Shree Ajit Pulp & Paper Limited | 0% | none | none |
| `SAYAJIIND` | Sayaji Industries Limited | 0% | none | none |
| `SCANSTL` | Scan Steels Limited | 0% | none | none |
| `SCHAEFFLER` | Schaeffler India Limited | 0% | none | 2026-09-30 / Consolidated |
| `SEIL` | Shanti Educational Initiatives Limited | 0% | none | none |
| `SEKURITIND` | Saint Gobain Sekurit India Limited | 0% | none | none |
| `SGLRES` | SGL Resources Limited | 0% | none | none |
| `SGRL` | Shree Ganesh Remedies Limited | 0% | none | none |
| `SHBAJRG` | Shri Bajrang Alliance Limited | 0% | none | none |
| `SHERVANI` | Shervani Industrial Syndicate Limited | 0% | none | none |
| `SHILGRAVQ` | Shilp Gravures Limited | 0% | none | none |
| `SHINDL` | Sharat Industries Limited | 0% | none | none |
| `SHIVAAGRO` | Shiva Global Agro Industries Limited | 0% | none | none |
| `SHIVACEM` | Shiva Cement Limited | 0% | none | none |
| `SHRADDHA` | Shraddha Prime Projects Limited | 0% | none | none |
| `SHRIKRISH` | Shri Krishna Devcon Limited | 0% | none | none |
| `SHRJAGP` | Shri Jagdamba Polymers Limited | 0% | none | none |
| `SICAGEN` | Sicagen India Limited | 0% | none | none |
| `SIEL` | Superior Industrial Enterprises Limited | 0% | none | none |
| `SIKA` | Sika Interplant Systems Limited | 0% | none | none |
| `SIMPLXREA` | Simplex Realty Limited | 0% | none | none |
| `SPELS` | SPEL Semiconductor Limited | 0% | none | none |
| `SRIKPRIND` | Sri KPR Industries Limited | 0% | none | none |
| `STLSTRINF` | Steel Strips Infrastructures Limited | 0% | none | none |
| `SUNLOC` | Sunil Healthcare Limited | 0% | none | none |
| `SUNRAKSHAK` | Sunrakshakk Industries India Limited | 0% | none | none |
| `SUNSHIEL` | Sunshield Chemicals Limited | 0% | none | none |
| `SUPTANERY` | Super Tannery Limited | 0% | none | none |
| `SURYALA` | Suryalata Spinning Mills Limited | 0% | none | none |
| `TRITONV` | Triton Valves Limited | 0% | none | none |
| `TUTIALKA` | Tuticorin Alkali Chemicals & Fertilizers Limited | 0% | none | none |
| `ULTRAMAR` | Ultramarine & Pigments Limited | 0% | none | none |
| `UMIYA-MRO` |  | 0% | none | none |
| `UPHOT` | U P Hotels Limited | 0% | none | none |
| `VADILENT` | Vadilal Enterprises Limited | 0% | none | none |
| `VASUPRADA` | Shri Vasuprada Plantations Limited | 0% | none | none |
| `VBL` | Varun Beverages Limited | 0% | none | 2026-09-30 / Consolidated |
| `VEDAVAAG` | VEDAVAAG Systems Limited | 0% | none | none |
| `VEEFIN` | Veefin Solutions Limited | 0% | none | none |
| `VELJAN` | Veljan Denison Limited | 0% | none | none |
| `VESUVIUS` | Vesuvius India Limited | 0% | none | 2026-09-30 / Standalone |
| `VIJSOLX` | Vijay Solvex Limited | 0% | none | none |
| `VIRTUALG` | Virtual Global Education Limited | 0% | none | none |
| `VISHAL` | Vishal Fabrics Limited | 0% | none | none |
| `VIVOBIOT` | Vivo Bio Tech Limited | 0% | none | none |
| `VOITHPAPR` | Voith Paper Fabrics India Limited | 0% | none | none |
| `WATERBASE` | Waterbase Limited | 0% | none | none |
| `WELSPLSOL` | Welspun Specialty Solutions Limited | 0% | none | none |
| `WHBRADY` | WH Brady & Company Limited | 0% | none | none |
| `WPIL` | WPIL Limited | 0% | none | none |
| `YOGI` | Yogi Limited | 0% | none | none |
| `ZFSTEERING` | ZF Steering Gear (India) Limited | 0% | none | none |

### Missing: EARNINGS_GROWTH, EV_EBITDA, FCF_YIELD, OCF_EV_YIELD, PE, ROCE, ROE (95 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `IGIL` | International Gemological Institute Limited | 20% | none | 2026-09-30 / Consolidated |
| `IGLSPIRITS` | IGL Spirits Limited | 20% | none | 2026-09-30 / Standalone |
| `INA` | Insolation Energy Limited | 20% | none | 2026-09-30 / Consolidated |
| `INDOMIM` | INDO-MIM Limited | 20% | none | 2026-09-30 / Consolidated |
| `INDTONER` | Indian Toners & Developers Limited | 20% | none | 2026-09-30 / Standalone |
| `INNOVISION` | Innovision Limited | 20% | none | 2026-09-30 / Consolidated |
| `JAYKAY` | Jaykay Enterprises Limited | 20% | none | 2026-09-30 / Consolidated |
| `JISLDVREQS` | Jain Irrigation Systems Limited | 20% | none | 2026-09-30 / Consolidated |
| `JNPR` | Juniper Green Energy Limited | 20% | none | 2026-09-30 / Consolidated |
| `JPL` | Jio Platforms Limited | 20% | none | 2026-09-30 / Consolidated |
| `JSIPL` | Jindal Supreme (India) Limited | 20% | none | 2026-09-30 / Standalone |
| `JYOTIRES` | Jyoti Resins & Adhesives Limited | 20% | none | 2026-09-30 / Standalone |
| `KANOHAR` | Kanohar Electricals Limited | 20% | none | 2026-09-30 / Standalone |
| `KARAMTARA` | Karamtara Engineering Limited | 20% | none | 2026-09-30 / Consolidated |
| `KHAZANCHI` | Khazanchi Jewellers Limited | 20% | none | 2026-09-30 / Standalone |
| `KNACK` | Knack Packaging Limited | 20% | none | 2026-09-30 / Consolidated |
| `KUSUMGAR` | Kusumgar Limited | 20% | none | 2026-09-30 / Consolidated |
| `KWIL` | Kwality Wall's (India) Limited | 20% | none | 2026-09-30 / Standalone |
| `LALITHAA` | Lalithaa Jewellery Mart Limited | 20% | none | 2026-09-30 / Consolidated |
| `LANCER` | Lancer Container Lines Limited | 20% | none | 2026-09-30 / Consolidated |
| `LASERPOWER` | Laser Power & Infra Limited | 20% | none | 2026-09-30 / Consolidated |
| `LCCPROJECT` | LCC Projects Limited | 20% | none | 2026-09-30 / Consolidated |
| `LCL` | Lohia Corp Limited | 20% | none | 2026-09-30 / Consolidated |
| `LEAPIND` | LEAP India Limited | 20% | none | 2026-09-30 / Consolidated |
| `LUMINO` | Lumino Industries Limited | 20% | none | 2026-09-30 / Consolidated |
| `MANIKA` | Manika Plastech Limited | 20% | none | 2026-09-30 / Consolidated |
| `MANIPALHOS` | Manipal Health Enterprises Limited | 20% | none | 2026-09-30 / Consolidated |
| `MARSONS` | Marsons Limited | 20% | none | 2026-09-30 / Consolidated |
| `MEESHO` | Meesho Limited | 20% | none | 2026-09-30 / Consolidated |
| `MERCURYEV` | Mercury Ev-Tech Limited | 20% | none | 2026-09-30 / Consolidated |
| `MILKYMIST` | Milky Mist Dairy Food Limited | 20% | none | 2026-09-30 / Consolidated |
| `MKJEWELS` | M. K. Sons Fine Jewels Limited | 20% | none | 2026-09-30 / Standalone |
| `MODINATUR` | Modi Naturals Limited | 20% | none | 2026-09-30 / Consolidated |
| `MODIS` | Modis Navnirman Limited | 20% | none | 2026-09-30 / Consolidated |
| `MOLBIO` | Molbio Diagnostics Limited | 20% | none | 2026-09-30 / Consolidated |
| `MOMSBELIEF` | Rays of Belief Limited | 20% | none | 2026-09-30 / Consolidated |
| `MONEYVIEW` | Moneyview Limited | 20% | none | 2026-09-30 / Consolidated |
| `MPIMANIPAL` | Manipal Payment and Identity Solutions Limited | 20% | none | 2026-09-30 / Consolidated |
| `MVELECTRO` | MV Electrosystems Limited | 20% | none | 2026-09-30 / Standalone |
| `NEPHROPLUS` | Nephrocare Health Services Limited | 20% | none | 2026-09-30 / Consolidated |
| `NIMBSPROJ` | Nimbus Projects Limited | 20% | none | 2026-09-30 / Consolidated |
| `NITYAS` | Nityas Gems and Jewellery Limited | 20% | none | 2026-09-30 / Consolidated |
| `OMNI` | Omnitech Engineering Limited | 20% | none | 2026-09-30 / Consolidated |
| `OMPOWER` | Om Power Transmission Limited | 20% | none | 2026-09-30 / Standalone |
| `ORIENTCABL` | Orient Cables (India) Limited | 20% | none | 2026-09-30 / Consolidated |
| `PARASHLTH` | Paras Healthcare Limited | 20% | none | 2026-09-30 / Consolidated |
| `PARKHOSPS` | Park Medi World Limited | 20% | none | 2026-09-30 / Consolidated |
| `PAUSHAKLTD` | Paushak Limited | 20% | none | 2026-09-30 / Standalone |
| `PERNIASPOP` | Purple Style Labs Limited | 20% | none | 2026-09-30 / Consolidated |
| `PNGSREVA` | PNGS Reva Diamond Jewellery Limited | 20% | none | 2026-09-30 / Standalone |
| `POWERICA` | Powerica Limited | 20% | none | 2026-09-30 / Consolidated |
| `PRANAV` | Pranav Constructions Limited | 20% | none | 2026-09-30 / Consolidated |
| `PRASOLCHEM` | Prasol Chemicals Limited | 20% | none | 2026-09-30 / Standalone |
| `PRIORITY` | Priority Jewels Limited | 20% | none | 2026-09-30 / Consolidated |
| `RAMBHAJO` | Advit Jewels Limited | 20% | none | 2026-09-30 / Standalone |
| `RENTOMOJO` | Rentomojo Limited | 20% | none | 2026-09-30 / Consolidated |
| `RIR` | RIR Power Electronics Limited | 20% | none | 2026-09-30 / Standalone |
| `RMC` | RMC Switchgears Limited | 20% | none | 2026-09-30 / Consolidated |
| `RSL` | Rajputana Stainless Limited | 20% | none | 2026-09-30 / Standalone |
| `RUDRA` | Rudra Global Infra Products Limited | 20% | none | 2026-09-30 / Consolidated |
| `RUNWALENTR` | Runwal Enterprises Limited | 20% | none | 2026-09-30 / Consolidated |
| `SAIPARENT` | Sai Parenterals Limited | 20% | none | 2026-09-30 / Consolidated |
| `SEDEMAC` | SEDEMAC Mechatronics Limited | 20% | none | 2026-09-30 / Standalone |
| `SFCTECH` | SFC Environmental Technologies Limited | 20% | none | 2026-09-30 / Consolidated |
| `SHADOWFAX` | Shadowfax Technologies Limited | 20% | none | 2026-09-30 / Consolidated |
| `SHANKESH` | Shankesh Jewellers Limited | 20% | none | 2026-09-30 / Standalone |
| `SHILCTECH` | Shilchar Technologies Limited | 20% | none | 2026-09-30 / Standalone |
| `SHIPROCKET` | Shiprocket Limited | 20% | none | 2026-09-30 / Consolidated |
| `SHUKRAMED` | Shukra Medtech Limited | 20% | none | 2026-09-30 / Consolidated |
| `SIEMENS` | Siemens Limited | 20% | none | 2026-09-30 / Consolidated |
| `SITINET` | Siti Networks Limited | 20% | none | 2025-09-30 / Consolidated |
| `SKFINDUS` | SKF India (Industrial) Limited | 20% | none | 2026-09-30 / Standalone |
| `SKYWAYS` | Skyways Air Services Limited | 20% | none | 2026-09-30 / Consolidated |
| `SMT` | Sahajanand Medical Technologies Limited | 20% | none | 2026-09-30 / Consolidated |
| `SONA` | Sonaselection India Limited | 20% | none | 2026-09-30 / Consolidated |
| `SRIT` | SRIT India Limited | 20% | none | 2026-09-30 / Consolidated |
| `SRTL` | Shree Ram Twistex Limited | 20% | none | 2026-09-30 / Standalone |
| `SSRETAIL` | SS Retail Limited | 20% | none | 2026-09-30 / Consolidated |
| `SUDARSHAN` | Sudarshan Pharma Industries Limited | 20% | none | 2026-09-30 / Consolidated |
| `SUNSHINE` | Sunshine Pictures Limited | 20% | none | 2026-09-30 / Standalone |
| `TRIVENIPT` | Triveni Power Transmission Limited | 20% | none | 2026-09-30 / Consolidated |
| `UDAYJEW` | Uday Jewellery Industries Limited | 20% | none | 2026-09-30 / Standalone |
| `UMESLTD` | Usha Martin Education & Solutions Limited | 20% | none | 2026-09-30 / Consolidated |
| `VAML` | Vedanta Aluminium Metal Limited | 20% | none | 2026-09-30 / Consolidated |
| `VARMORA` | Varmora Granito Limited | 20% | none | 2026-09-30 / Consolidated |
| `VEDPOWER` | Vedanta Power Limited | 20% | none | 2026-09-30 / Consolidated |
| `VEEGALAND` | Veegaland Developers Limited | 20% | none | 2026-09-30 / Standalone |
| `VISL` | Vedanta Iron and Steel Limited | 20% | none | 2026-09-30 / Consolidated |
| `VNL` | Vishal Nirmiti Limited | 20% | none | 2026-09-30 / Standalone |
| `VOEPL` | Virtuoso Optoelectronics Limited | 20% | none | 2026-09-30 / Consolidated |
| `VOGL` | Vedanta Oil and Gas Limited | 20% | none | 2026-09-30 / Consolidated |
| `VTMLTD` | VTM Limited | 20% | none | 2026-09-30 / Standalone |
| `WAKEFIT` | Wakefit Innovations Limited | 20% | none | 2026-09-30 / Standalone |
| `XTRANET` | Xtranet Technologies Limited | 20% | none | 2026-09-30 / Consolidated |
| `ZETWERK` | Zetwerk Manufacturing Businesses Limited | 20% | none | 2026-09-30 / Consolidated |

### Missing: DEBT_EQUITY, FCF_YIELD, OCF_EV_YIELD (93 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `3BBLACKBIO` | 3B Blackbio Dx Limited | 65% | 2026-11-30 | none |
| `ABAN` | Aban Offshore Limited | 65% | 2026-11-27 | 2026-06-30 / Consolidated |
| `ABB` | ABB India Limited | 65% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ABMKNO` | ABM Knowledgeware Limited | 65% | 2026-11-27 | none |
| `ACCELYA` | Accelya Solutions India Limited | 65% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ACSTECH` | ACS Technologies Limited | 65% | 2026-11-27 | none |
| `ADDIND` | Addi Industries Limited | 65% | 2026-11-27 | none |
| `AGSTRA` | AGS Transact Technologies Limited | 65% | 2026-11-27 | none |
| `AKSHOPTFBR` | Aksh Optifibre Limited | 65% | 2026-11-27 | 2026-06-30 / Consolidated |
| `ALFREDHE` | Alfred Herbert India Limited | 65% | 2026-11-27 | none |
| `ALUFLUOR` | Alufluoride Limited | 65% | 2026-11-27 | none |
| `AMAL` | Amal Limited | 65% | 2026-11-27 | none |
| `AMARJOTHI` | Amarjothi Spinning Mills Limited | 65% | 2026-11-27 | none |
| `AMBALALSA` | Ambalal Sarabhai Enterprises Limited | 65% | 2026-11-27 | none |
| `ANDREWYU` | Andrew Yule & Company Limited | 65% | 2026-11-27 | none |
| `ANSALAPI` | Ansal Properties & Infrastructure Limited | 65% | 2026-11-27 | 2026-06-30 / Standalone |
| `ANSALBU` | Ansal Buildwell Limited | 65% | 2026-11-27 | none |
| `ANTGRAPHIC` | Antarctica Limited | 65% | 2026-11-27 | 2026-06-30 / Standalone |
| `ARCL` | ARCL Organics Limited | 65% | 2026-11-27 | none |
| `ARIHANT` | Arihant Foundations & Housing Limited | 65% | 2026-11-27 | none |
| `ARSHIYA` | Arshiya Limited | 65% | 2026-11-27 | 2025-12-31 / Standalone |
| `ASIANTNE` | Asian Tea & Exports Limited | 65% | 2026-11-27 | none |
| `ASTAR` | Asian Star Company Limited | 65% | 2026-11-27 | none |
| `AUSTENG` | Austin Engineering Company Limited | 65% | 2026-11-27 | none |
| `AVANCE` | Avance Technologies Limited | 65% | 2026-11-27 | none |
| `AZADIND` | Azad India Mobility Limited | 65% | 2026-11-27 | none |
| `BAJAJST` | Bajaj Steel Industries Limited | 65% | 2026-11-27 | none |
| `BATLIBOI` | Batliboi Limited | 65% | 2026-11-27 | none |
| `BEEKAY` | Beekay Steel Industries Limited | 65% | 2026-11-27 | none |
| `BENGALASM` | Bengal & Assam Company Limited | 65% | 2026-11-27 | none |
| `BI` | Bilcare Limited | 65% | 2026-11-27 | none |
| `BIMETAL` | Bimetal Bearings Limited | 65% | 2026-11-27 | none |
| `BIRLAPREC` | Birla Precision Technologies Limited | 65% | 2026-11-27 | none |
| `BLACKROSE` | Black Rose Inds. Limited | 65% | 2026-11-27 | none |
| `BLIL` | Balmer Lawrie Investments Limited | 65% | 2026-11-27 | none |
| `BLUECLOUDS` | Blue Cloud Softech Solutions Limited | 65% | 2026-11-27 | none |
| `BNAGROCHEM` | BN Agrochem Limited | 65% | 2026-11-27 | none |
| `BNALTD` | B & A Limited | 65% | 2026-11-27 | none |
| `BPLPHARMA` | Bharat Parenterals Limited | 65% | 2026-11-27 | none |
| `BRAHMINFRA` | Brahmaputra Infrastructure Limited | 65% | 2026-11-27 | none |
| `BRIGHTBR` | Bright Brothers Limited | 65% | 2026-11-27 | none |
| `BRNL` | Bharat Road Network Limited | 65% | 2026-11-27 | 2026-06-30 / Consolidated |
| `BTTL` | Bhilwara Technical Textiles Limited | 65% | 2026-11-27 | none |
| `CFEL` | Confidence Futuristic Energetech Limited | 65% | 2026-11-27 | none |
| `CGVAK` | CG Vak Software & Exports Limited | 65% | 2026-11-27 | none |
| `CHEMCRUX` | Chemcrux Enterprises Limited | 65% | 2026-11-27 | none |
| `CIEINDIA` | CIE Automotive India Limited | 65% | 2026-11-27 | 2026-09-30 / Consolidated |
| `COMFINTE` | Comfort Intech Limited | 65% | 2026-11-30 | none |
| `COMPEAU` | Competent Automobiles Company Limited | 65% | 2026-11-30 | none |
| `CRAVATEX` | Cravatex Limited | 65% | 2026-11-30 | none |
| `CRSL` | Cressanda Railway Solutions Limited | 65% | 2026-11-30 | none |
| `CRYSTALCP` | Crystal Crop Protection Limited | 65% | 2026-11-30 | none |
| `DAICHI` | Dai-Ichi Karkaria Limited | 65% | 2026-11-30 | none |
| `DECNGOLD` | Deccan Gold Mines Limited | 65% | 2026-11-30 | none |
| `DEEP` | Deep Polymers Limited | 65% | 2026-11-30 | none |
| `DHABRIYA` | Dhabriya Polywood Limited | 65% | 2026-11-30 | none |
| `DHATRE` | Dhatre Udyog Limited | 65% | 2026-11-30 | none |
| `EASTWEST` | East West Freight Carriers Limited | 65% | 2026-11-27 | none |
| `EBIX` | EBIX Limited | 65% | 2026-11-27 | none |
| `ECORECO` | Eco Recycling Limited | 65% | 2026-11-27 | none |
| `EDUCOMP` | Educomp Solutions Limited | 65% | 2026-11-30 | 2025-03-31 / Standalone |
| `EKI` | EKI Energy Services Limited | 65% | 2026-11-27 | none |
| `ELITECON` | Elitecon International Limited | 65% | 2026-11-27 | none |
| `EMPOWER` | Empower India Limited | 65% | 2026-11-27 | none |
| `FEL` | Future Enterprises Limited | 65% | 2026-11-27 | none |
| `FLEXITUFF` | Flexituff Ventures International Limited | 65% | 2026-11-27 | 2026-06-30 / Consolidated |
| `FLFL` | Future Lifestyle Fashions Limited | 65% | 2026-11-27 | none |
| `FOSECOIND` | Foseco India Limited | 65% | 2026-11-30 | 2026-09-30 / Consolidated |
| `FREDUN` | Fredun Pharmaceuticals Limited | 65% | 2026-11-30 | none |
| `GANGAFORGE` | Ganga Forging Limited | 65% | 2026-11-30 | 2026-06-30 / Standalone |
| `GENSOL` | Gensol Engineering Limited | 65% | 2026-11-30 | none |
| `GKB` | GKB Ophthalmics Limited | 65% | 2026-11-30 | none |
| `GNRL` | Gujarat Natural Resources Limited | 65% | 2026-11-30 | none |
| `GOLDENTOBC` | Golden Tobacco Limited | 65% | 2026-11-30 | none |
| `GRAUWEIL` | Grauer & Weil India Limited | 65% | 2026-11-30 | none |
| `GRAVISSHO` | Graviss Hospitality Limited | 65% | 2026-11-30 | none |
| `HBESD` | HB Estate Developers Limited | 65% | 2026-11-30 | none |
| `HDIL` | Housing Development and Infrastructure Limited | 65% | 2026-11-30 | none |
| `HEXT` | Hexaware Technologies Limited | 65% | 2026-11-30 | 2026-09-30 / Consolidated |
| `HINDADH` | Hindustan Adhesives Limited | 65% | 2026-11-30 | none |
| `HINDALUMI` | Hind Aluminium Industries Limited | 65% | 2026-11-30 | none |
| `HRYNSHP` | Hariyana Ship Breakers Limited | 65% | 2026-11-30 | none |
| `HUHTAMAKI` | Huhtamaki India Limited | 65% | 2026-11-30 | 2026-09-30 / Standalone |
| `SVGLOBAL` | S V Global Mill Limited | 65% | 2026-11-27 | none |
| `SWARNSAR` | Swarnsarita Jewels India Limited | 65% | 2026-11-27 | none |
| `SWISSMLTRY` | Swiss Military Consumer Goods Limited | 65% | 2026-11-27 | none |
| `TAALTECH` | Taal Tech Limited | 65% | 2026-11-27 | none |
| `TAMBOLIIN` | Tamboli Industries Limited | 65% | 2026-11-27 | none |
| `TECHNVISN` | TechNVision Ventures Limited | 65% | 2026-11-27 | none |
| `TERAI` | Terai Tea Company Limited | 65% | 2026-11-27 | none |
| `THAKDEV` | Thakkers Developers Limited | 65% | 2026-11-27 | none |
| `TOYAMSL` | Toyam Sports Limited | 65% | 2026-11-27 | none |
| `TRANSPEK` | Transpek Industry Limited | 65% | 2026-11-27 | none |

### Missing: FCF_YIELD, OCF_EV_YIELD (58 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `ACEVECTOR` | AceVector Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `ADROITIND` | Adroit Industries (India) Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ADVAIT` | Advait Energy Transitions Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `AEPL` | Artemis Electricals and Projects Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `AEQUS` | Aequs Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `AEROPLANE` | Amir Chand Jagdish Kumar (Exports) Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `AGL` | Allcargo Global Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ALPINETEX` | Alpine Texworld Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `AMAGI` | Amagi Media Labs Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ANNU` | Annu Projects Limited | 75% | 2026-11-27 | 2026-09-30 / Standalone |
| `AONESTEELS` | A-One Steels India Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ARMEE` | ArMee Infotech Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ASMS` | Avio Smart Market Stack Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ASTRON` | Astron Paper & Board Mill Limited | 75% | 2026-11-27 | 2026-03-31 / Consolidated |
| `AUGMONT` | Augmont Enterprises Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `BCPL` | BCPL Railway Infrastructure Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `BONDADA` | Bondada Engineering Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `BONLON` | Bonlon Industries Limited | 75% | 2026-11-27 | 2026-09-30 / Standalone |
| `BUILDPRO` | Shankara Buildpro Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `CAPILLARY` | Capillary Technologies India Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `CEINSYS` | Ceinsys Tech Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `CLEANMAX` | Clean Max Enviro Energy Solutions Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `CMICABLES` | CMI Limited | 75% | 2026-11-30 | 2026-03-31 / Standalone |
| `CMLL` | Caliber Mining and Logistics Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `CMRGREEN` | CMR Green Technologies Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `CORDELIA` | Waterways Leisure Tourism Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `CPL` | Captain Polyplast Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `CSM` | CSM Technologies Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `DCMSIL` | DCM Shriram International Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `DHARAN` | DHARAN INFRA-EPC LIMITED | 75% | 2026-11-30 | 2025-09-30 / Consolidated |
| `DHOOTTRANS` | Dhoot Transmission Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `DSFCL` | DCM Shriram Fine Chemicals Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ELEVATE` | Elevate Campuses Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `ESDS` | ESDS Software Solution Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `FERMENTA` | Fermenta Biotech Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `FRACTAL` | Fractal Analytics Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `FUSIONCX` | Fusion CX Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `GANDHITUBE` | Gandhi Special Tubes Limited | 75% | 2026-11-30 | 2026-09-30 / Standalone |
| `GAUDIUMIVF` | Gaudium IVF and Women Health Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `GENCON` | Generic Engineering Construction and Projects Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `GERMAN` | German Green Steel and Power Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `GLASSWALL` | Glass Wall Systems (India) Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `GPTHEALTH` | GPT Healthcare Limited | 75% | 2026-11-30 | 2026-09-30 / Standalone |
| `GRADIENTE` | Gradiente Infotainment Limited | 75% | 2026-11-30 | 2026-09-30 / Standalone |
| `GSPCROP` | GSP Crop Science Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `GSPLTRANS` | GSPL Transmission Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `GYFTR` | Gyftr Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `HALDER` | Halder Venture Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `HEROMOTORS` | Hero Motors Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `HEXAGON` | Hexagon Nutrition Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `HORIZONIND` | Horizon Industrial Parks Limited | 75% | 2026-11-30 | 2026-09-30 / Consolidated |
| `HTEL` | Hy-Tech Engineers Limited | 75% | 2026-11-30 | 2026-09-30 / Standalone |
| `SYMBIOTEC` | Symbiotec Pharmalab Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `TARIL` | Transformers And Rectifiers (India) Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `TECHNOCRAF` | Technocraft Ventures Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `TEMPSENS` | Tempsens Instruments (India) Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `TONBO` | Tonbo Imaging India Limited | 75% | 2026-11-27 | 2026-09-30 / Consolidated |
| `UNITEDPOLY` | United Polyfab Gujarat Limited | 75% | none | 2026-09-30 / Consolidated |

### Missing: EV_EBITDA, PE, ROCE, ROE (21 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `HAL` | Hindustan Aeronautics Limited | 50% | none | 2026-09-30 / Consolidated |
| `INDIAMART` | Indiamart Intermesh Limited | 50% | none | 2026-09-30 / Consolidated |
| `INDUSTOWER` | Indus Towers Limited | 50% | none | 2026-09-30 / Consolidated |
| `INFY` | Infosys Limited | 50% | none | 2026-09-30 / Consolidated |
| `KKCL` | Kewal Kiran Clothing Limited | 50% | none | 2026-09-30 / Consolidated |
| `LGBBROSLTD` | LG Balakrishnan & Bros Limited | 50% | none | 2026-09-30 / Consolidated |
| `LLOYDSENGG` | LLOYDS ENGINEERING WORKS LIMITED | 50% | none | 2026-09-30 / Consolidated |
| `MPHASIS` | MphasiS Limited | 50% | none | 2026-09-30 / Consolidated |
| `NOIDATOLL` | Noida Toll Bridge Company Limited | 50% | none | 2026-09-30 / Consolidated |
| `PERSISTENT` | Persistent Systems Limited | 50% | none | 2026-09-30 / Consolidated |
| `RPPL` | Rajshree Polypack Limited | 50% | none | 2026-09-30 / Consolidated |
| `RSSOFTWARE` | R. S. Software (India) Limited | 50% | none | 2026-09-30 / Consolidated |
| `SAKSOFT` | Saksoft Limited | 50% | none | 2026-09-30 / Consolidated |
| `SASKEN` | Sasken Technologies Limited | 50% | none | 2026-09-30 / Consolidated |
| `TTML` | Tata Teleservices (Maharashtra) Limited | 50% | none | 2026-09-30 / Standalone |
| `UNIECOM` | Unicommerce Esolutions Limited | 50% | none | 2026-09-30 / Consolidated |
| `VALIANTLAB` | Valiant Laboratories Limited | 50% | none | 2026-09-30 / Consolidated |
| `VENKEYS` | Venky's (India) Limited | 50% | none | 2026-09-30 / Standalone |
| `VENUSPIPES` | Venus Pipes & Tubes Limited | 50% | none | 2026-09-30 / Standalone |
| `VISAKAIND` | Visaka Industries Limited | 50% | none | 2026-09-30 / Consolidated |
| `WIPRO` | Wipro Limited | 50% | none | 2026-09-30 / Consolidated |

### Missing: DEBT_EQUITY, EARNINGS_GROWTH, FCF_YIELD, OCF_EV_YIELD (19 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `ABBOTINDIA` | Abbott India Limited | 60% | 2026-11-27 | none |
| `ACGL` | Automobile Corporation of Goa Limited | 60% | 2026-11-27 | none |
| `ANKITMETAL` | Ankit Metal & Power Limited | 60% | 2026-11-27 | none |
| `AXTEL` | Axtel Industries Limited | 60% | 2026-11-27 | none |
| `BAYERCROP` | Bayer Cropscience Limited | 60% | 2026-11-27 | none |
| `BENARAS` | Benares Hotels Limited | 60% | 2026-11-27 | none |
| `BONFIG` | Bonfiglioli Transmissions Limited | 60% | 2026-11-27 | 2026-09-30 / Standalone |
| `BRAHMVIRAT` | BRAHM VIRAT INDUSTRIES CORPORATION LIMITED | 60% | 2026-11-27 | none |
| `CASTROLIND` | Castrol India Limited | 60% | 2026-11-27 | 2026-09-30 / Standalone |
| `DICIND` | DIC India Limited | 60% | 2026-11-30 | 2026-09-30 / Standalone |
| `ELANTAS` | Elantas Beck India Limited | 60% | 2026-11-27 | none |
| `EMPIND` | Empire Industries Limited | 60% | 2026-11-27 | none |
| `ENKEIWHEL` | Enkei Wheels (India) Limited | 60% | 2026-11-27 | none |
| `EVONILE` | Evonile Pharma Limited | 60% | 2026-11-27 | none |
| `FRONTSP` | Frontier Springs Limited | 60% | 2026-11-30 | none |
| `GOODYEAR` | Goodyear India Limited | 60% | 2026-11-30 | none |
| `HAWKINCOOK` | Hawkins Cookers Limited | 60% | 2026-11-30 | none |
| `TGVSL` | TGV Sraac Limited | 60% | 2026-11-27 | none |
| `TIMEX` | Timex Group India Limited | 60% | 2026-11-27 | none |

### Missing: EARNINGS_GROWTH, FCF_YIELD, OCF_EV_YIELD (19 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `AASTHA` | Aastha Spintex Limited | 70% | 2026-11-30 | 2026-09-30 / Consolidated |
| `AGOL` | Ashapuri Gold Ornament Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `ARDEE` | Ardee Industries Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `BCSSL` | Bombay Coated and Special Steels Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `BELDING` | Belding India Limited | 70% | 2026-11-27 | 2026-09-30 / Consolidated |
| `BELLACASA` | Bella Casa Fashion & Retail Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `BHARATCOAL` | Bharat Coking Coal Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `BLEL` | Behari Lal Engineering Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `BLSPOLY` | BLS Polymers Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `CMPDI` | Central Mine Planning & Design Institute Limited | 70% | 2026-11-30 | 2026-09-30 / Standalone |
| `DEEPA` | Deepa Jewellers Limited | 70% | 2026-11-30 | 2026-09-30 / Standalone |
| `ENNATURE` | Ennature Bio Pharma Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `ENRIN` | Siemens Energy India Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `HDFIRE` | HD Fire Protect Limited | 70% | 2026-11-30 | 2026-09-30 / Consolidated |
| `HEGRAPHITE` | HEG Limited | 70% | 2026-11-30 | 2026-09-30 / Standalone |
| `SAATVIKGL` | Saatvik Green Energy Limited | 70% | none | 2026-09-30 / Consolidated |
| `SWASTIKAIN` | Swastika Infra Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `TNTELE` | Tamilnadu Telecommunication Limited | 70% | 2026-11-27 | 2026-09-30 / Standalone |
| `VIDYAWIRES` | Vidya Wires Limited | 70% | none | 2026-09-30 / Consolidated |

### Missing: EARNINGS_GROWTH, EV_EBITDA, FCF_YIELD, OCF_EV_YIELD, PB, PE (6 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `KAUSHALYA` | Kaushalya Infrastructure Development Corporation Limited | 30% | none | 2026-09-30 / Consolidated |
| `MTEDUCARE` | MT Educare Limited | 30% | none | 2026-03-31 / Consolidated |
| `RHETAN` | Rhetan TMT Limited | 30% | none | 2026-09-30 / Standalone |
| `SETUINFRA` | Setubandhan Infrastructure Limited | 30% | none | 2025-03-31 / Standalone |
| `SUDEEPPHRM` | Sudeep Pharma Limited | 30% | none | 2026-09-30 / Consolidated |
| `VIVIMEDLAB` | Vivimed Labs Limited | 30% | none | 2026-03-31 / Consolidated |

### Missing: EV_EBITDA, FCF_YIELD, OCF_EV_YIELD, PB, PE (6 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `MADHUCON` | Madhucon Projects Limited | 35% | none | 2026-09-30 / Standalone |
| `REPL` | Rudrabhishek Enterprises Limited | 35% | none | 2026-09-30 / Consolidated |
| `SANSTAR` | Sanstar Limited | 35% | none | 2026-09-30 / Standalone |
| `STYLEBAAZA` | Baazar Style Retail Limited | 35% | none | 2026-09-30 / Consolidated |
| `VIKASLIFE` | Vikas Lifecare Limited | 35% | none | 2026-03-31 / Consolidated |
| `ZEELEARN` | Zee Learn Limited | 35% | none | 2026-09-30 / Consolidated |

### Missing: DEBT_EQUITY, EV_EBITDA, FCF_YIELD, OCF_EV_YIELD, PB, PE, ROCE, ROE (2 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `ORISSAMINE` | The Orissa Minerals Development Company Limited | 5% | none | 2026-06-30 / Standalone |
| `TVVISION` | TV Vision Limited | 5% | none | 2026-06-30 / Consolidated |

### Missing: DEBT_EQUITY, EV_EBITDA, OCF_EV_YIELD, PB, ROCE, ROE (2 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `OLIL` | Oneclick Logistics India Limited | 35% | none | 2026-09-30 / Consolidated |
| `SPECTSTM` | Spectrum Talent Management Limited | 35% | none | 2026-09-30 / Consolidated |

### Missing: DEBT_EQUITY, EARNINGS_GROWTH, FCF_YIELD, OCF_EV_YIELD, ROCE, ROE (1 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `COCKERILL` | John Cockerill India Limited | 40% | 2026-11-30 | none |

### Missing: DEBT_EQUITY, EV_EBITDA, OCF_EV_YIELD, ROCE (1 stocks)

| Symbol | Company | Coverage | Upstox snapshot | NSE filing period/basis |
|---|---|---:|---|---|
| `MAMATA` | Mamata Machinery Limited | 55% | none | 2026-09-30 / Consolidated |

## Negative valuation observations

Negative valuation ratios are no longer treated as missing. They remain in the ranking inputs and score at the bottom for the affected lower-is-better metric. On this snapshot, **37 incomplete stocks have negative P/E**, **20 have negative EV/EBITDA**, **10 have negative P/B**, and **7 have negative debt/equity**; each is still incomplete because other metrics are missing and/or coverage is below 80%.

## Why the 472 stocks are still incomplete

The 472 stocks all have a Momentum price date. Their issue is financial inputs, mainly missing cash-flow and earnings periods; the negative-ratio rule and price feed are not the cause.

### TTM income-period diagnosis (169 stocks)

All 169 have an NSE filing marked `PARSED`, but the local database is missing at least one required earlier filing on the selected statement basis. The TTM calculator stops at that period lookup, before unit, audit, or financial-label checks.

- **160** have a current filing ending 2026-09-30 and need matching 2026-03-31 FY and 2025-09-30 prior-YTD filings. On the selected basis, **102** lack both, **57** lack 2025-09-30 only, and **1** lacks 2026-03-31 only.
- Across either basis, **97** have neither historical period available, **60** lack 2025-09-30 only, and **1** lacks 2026-03-31 only. For **2** (ASMS and FOSECOIND), the 2025-09-30 filing exists only on the other basis; mixing it into a consolidated chain would be invalid.
- The other **9** are older current filings: DHARAN and SITINET lack 2024-09-30; ARSHIYA, OSIAHYPER, PARSVNATH, and RKEC lack 2024-12-31; GANGAFORGE and IMPEXFERRO lack 2025-06-30; JKSHAH lacks both 2025-06-30 and 2026-03-31.
- Only **2** required historical imports have a recorded fetch failure: GANGAFORGE (2025-06-30) and GPTHEALTH (2025-09-30), both previously confirmed as HTTP 404. For the other missing periods, the database has no failed-import row or saved “not found” result. Therefore it cannot yet distinguish a filing absent from NSE’s feed from one that was not queued or was skipped by the historical backfill limit.

This is primarily a **historical filing discovery/backfill gap**, not a parse failure in the 169 latest filings. The importer needs to persist a per-symbol, per-period outcome (`FOUND`, `NO_FEED_MATCH`, `FETCH_FAILED`, `PARSED`) so the remaining cases can be separated and retried accurately.

- **Cash-flow yields are the largest gap:** 451 stocks lack OCF/EV yield and 448 lack FCF yield. TTM OCF, CapEx, and FCF are unavailable or cannot be aligned for 433 stocks: 228 have no parsed NSE filing, and another 205 have NSE filings but no complete annual + current YTD + matching prior-year YTD chain. The chain must match reporting basis, period starts, units, and audit status. Another 22 OCF/EV gaps remain when a complete TTM cash-flow value alone is not enough to derive the yield.
- **Annual earnings growth is missing for 289 stocks.** 408 inventories have no two comparable annual PAT periods: 228 are the no-NSE-filing group, and 180 have parsed NSE filings but lack a usable two-year PAT pair. Within the parsed group, 21 have a YTD audit-status mismatch and 20 lack an annual PAT fact or known scale.
- **Other TTM earnings metrics also need matching periods:** 282 lack EV/EBITDA, 279 lack P/E, 271 lack ROCE, and 270 lack ROE. Among parsed NSE filings, 169 have incomplete TTM income periods. Those metrics need TTM PAT/EBITDA/EBIT plus the corresponding equity, debt, or capital-employed inputs.
- **Balance-sheet inputs are absent for a smaller parsed-filing cohort:** 39 parsed stocks lack OCF, CapEx, debt, or the same-period values needed for debt/equity; 38 lack total equity and 36 lack cash. These omissions prevent debt/equity, EV, and return calculations even when an income filing exists.
- **Filing-source coverage is incomplete:** 228 of 472 have no parsed NSE filing (132 of those also have no archived Upstox snapshot). Another 284 of 472 have no Upstox snapshot at all. Where Upstox exists, its stored data often supplies valuation and return ratios, but none of the 188 incomplete stocks with Upstox snapshots has archived Upstox debt/equity, FCF yield, or OCF/EV yield values.
- **149 stocks have 0% metric coverage:** 132 have neither parsed NSE data nor Upstox history; 16 have a filing marked `PARSED` but no recognized normalized ranking inputs; one has an Upstox snapshot whose ranking fields are all empty. The 16 `PARSED` cases need a filing-level label, period, and scale audit—the `PARSED` status only confirms the import completed, not that it yielded usable facts.
- **BSE has not reduced the ranking gaps yet:** 137 PDFs have text extracted, but no BSE facts have been staged into the ranking inventory. They are still review candidates, so they currently fill none of these missing metrics.

The initial group of **62 stocks missing only FCF yield and OCF/EV yield** had 75% coverage. The same-period alternate-basis share-count fallback supplied market cap and EV for six; **four now have provisional ranks** (ATLANTAELE, FILATEX, HAVELLS, and TI), while GENCON and HALDER still lack the TTM cash-flow inputs. The remaining **58** have 75% coverage; either OCF/EV yield (10% weight) or FCF yield (15% weight) would move them above the 80% threshold. The next high-impact work is completing TTM cash-flow chains for that cohort, then using extracted BSE filings to supply facts where NSE data is absent.

### Market-cap mix

Market cap is available for **209 of 472** incomplete stocks. Of those, **147 (70.3%)** are below ₹5,000 crore; 263 cannot be classified because market cap is missing. Among provisional-ranked stocks, all 1,886 have market cap and **1,268 (67.2%)** are below ₹5,000 crore. The known market-cap distributions are similar, so the incomplete group does not show a strong small-cap skew. The 263 unclassified cases prevent a firm conclusion for the full incomplete group.

## Cross-cutting checks

- Incomplete stocks: **472**. Missing-factor counts overlap.
- Current missing-factor counts: `OCF_EV_YIELD` 451, `FCF_YIELD` 448, `EARNINGS_GROWTH` 289, `EV_EBITDA` 282, `PE` 279, `ROCE` 271, `ROE` 270, `DEBT_EQUITY` 267, `PB` 165.
- No incomplete stock is missing its Momentum price date.

## Next checks, in order

1. Backfill compatible current YTD and prior-year YTD cash-flow filings where TTM OCF/CapEx inputs are missing.
2. Backfill comparable annual PAT filings for earnings growth.
3. Continue NSE/BSE filing discovery and parse source statements into period-, basis-, and unit-aligned ranking inputs.
