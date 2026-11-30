# Money Purse: NSE Momentum Scanner

This repository contains a momentum scanner for NSE-listed stocks, a local CSV dashboard, and related data utilities.

## Value stock ranking (separate from Momentum)

`value_fundamentals.py` is the filings-first Value calculation path. It reads accepted financial records from SQLite and writes Value metric snapshots and ranks to Value-specific tables in `nse_stock_prices.sqlite3`; Momentum tables and calculations are separate.

`python3 -m value.upstox_loader --resume` fetches live Upstox fundamentals and stores the full raw endpoint responses plus parsed fields in `upstox_fundamentals_history`. The token is read from the ignored local `.env` file and is never stored in SQLite. The loader uses the latest date in `daily_prices`, keeps one row per symbol/date, commits each completed stock, skips unchanged responses, and stops the batch on HTTP 429. Rerun after Upstox allows requests again; `--resume` skips symbols already saved for that market date. Four Upstox calls are made per stock: key ratios, yearly consolidated income statement, consolidated balance sheet, and consolidated cash flow.

`python3 -m value.upstox_value_metrics` collects daily prices using the official Upstox NSE instrument master and Full Market Quotes V3 (`GET /v3/market-quote/quotes?instrument_key=...`). The master is cached in SQLite for seven days. Quote requests batch up to 500 unique NSE equity instrument keys. Use `--limit N` for a small refresh or `--dry-run` to estimate batches without network access. A successful run is skipped for the rest of that India market date unless `--force` is supplied. Quote snapshots (including Upstox symbol, last trade time, response timestamp and raw response), batch statuses, missing instruments, run summaries, and persistent request timestamps are stored in SQLite. The migration only adds columns or creates new quote-collection tables; existing data is retained. The collector uses a shared SQLite reservation limiter with safety thresholds of 45 requests/second, 450/minute, and 1,800/rolling 30 minutes for V3 quotes. It retries HTTP 429 and temporary server failures with exponential backoff and `Retry-After`, resumes failed/interrupted batches, and refuses overlapping runs.

Market quotes are separate from financial statement refreshes. The existing fundamentals loader continues to use its own conservative shared request pacing; the V3 rolling-window limits are not applied to those endpoints. For a weekday scheduled refresh on macOS/Linux, add `15 16 * * 1-5 cd /Users/parthagundarpi/Documents/money_purse && python3 -m value.upstox_value_metrics >> value_quotes.log 2>&1` to the user's crontab. The collector's SQLite run lock prevents overlapping scheduled and manual runs.

Upstox currently supplies P/E, P/B, EV/EBITDA, ROE, ROCE, annual profit history, and operating cash flow for some stocks. The detailed statements inspected so far do not separately report capex or total debt, and Upstox shareholding data reports ownership percentages rather than shares outstanding. Therefore `fcf_yield`, `ocf_ev_yield`, and `debt_equity` are not eligible for calculation from the current responses. No Value rank should be generated until those required inputs are sourced and validated; no zero or proxy values are used. Raw Upstox data remains in the local database and is not exported by this loader.

The stored Cash Flow response does contain `Cash (End of the year)`; Balance Sheet total equity is derived only when `Total Equity & Liabilities`, `Current Liabilities`, and `Non-Current Liabilities` exist in the same period and statement basis. The current balance-sheet payload has no separate debt line, and the Cash Flow payload has no CapEx line. Quotes V3 provides price but not shares outstanding. As a result, after the V3 integration, the three ratios remain unavailable and Value ranking coverage remains incomplete. Live validation on 2026-11-30 collected quotes for 673 of the 735 symbols in two requests. Sixty-two symbols had no valid NSE equity key in Upstox's instrument master; those are logged as missing. This does not validate the missing financial inputs.

The filing collector records NSE Integrated Filing rows, preserves original documents, inspects XBRL structure, and caches explicitly referenced taxonomy resources. Facts remain in `value_xbrl_fact_staging` with `REVIEW` status; no taxonomy-to-financial mapping or automatic insertion into normalized financial rows is enabled. `python3 -m value.rendered_filing_ingest` uses the public filing feed loaded by NSE's Integrated Filing webpage and parses each selected iXBRL rendering into `value_rendered_filing_imports`. NSE does not publish API documentation for that feed, so the collector is isolated and may need updates if NSE changes the page. The import stores original labels, displayed values, source hashes, and review-only candidate calculations; it does not promote them to `value_financials`, snapshots, or ranks. Value weights and thresholds remain provisional.

`python3 -m value.input_inventory` rebuilds `value_metric_input_inventory`, an inputs-only staging table that joins the latest parsed NSE filing, latest Upstox snapshot, and latest Momentum daily close per symbol. Its `normalized_financials_json` stores monetary candidates in INR crore, with per-field source, period, basis, source scale, and conversion metadata; missing fields remain NULL. NSE flows retain their reported start/end dates and YTD status. It keeps PPE disposal proceeds, other bank balances, lease liabilities, and lease-liability payments separate; FCF before and after PPE disposal proceeds are distinct candidates. EV approximation deducts only cash equivalents, not other bank balances, and excludes lease liabilities. The filing audit status and consolidation basis are preserved. It estimates shares as NSE paid-up share capital divided by face value, then estimates market cap as those shares times the latest Momentum close. No normalized records are promoted to accepted financials; the command does not calculate scores or publish ranks. Do not begin scoring until required inputs and mappings are complete.

Collector commands:

```bash
python3 -m value.filing_discovery --refresh-universe --pilot-limit 20
python3 -m value.rendered_filing_ingest --limit 20
python3 -m value.rendered_filing_ingest
python3 -m value.rendered_filing_ingest --retry-missing-inputs
python3 -m value.rendered_filing_ingest --reparse-staged
python3 -m value.filing_downloader --filing-id <filing-id>
python3 -m value.xbrl_inspector --filing-id <filing-id>
python3 -m value.taxonomy_registry --retry-missing
```

The registry and staging tables are created in the existing SQLite database on demand. Raw filings are retained under `data/raw/nse_filings/`; taxonomy files are retained under `data/taxonomy/`. Download records include response headers when available, original filename, format, size and checksum; resumed downloads validate `Content-Range` and byte counts. Taxonomy retrieval is restricted to an explicit HTTPS host allowlist, verifies cached checksums, follows schema/linkbase references, detects cycles and records unresolved dependencies. Staged facts retain their original QName, entity, context, dimensions, precision, source checksum and extraction time. A filing remains awaiting taxonomy resolution when a referenced resource is missing. The XBRL inspector extracts structure and raw facts but does not decide what accounting concepts mean. Verified taxonomy mapping, financial validation, and normalized-row ingestion remain future work; no NSE production filing has been validated through the full pipeline yet.

## Requirements

- Python 3.10 or newer
- The packages listed in [`requirements.txt`](requirements.txt)
- Internet access when running the scanner to retrieve the NSE symbol list and Yahoo Finance price history

Install the dependencies from the project directory:

```bash
python3 -m pip install -r requirements.txt
```

## Refresh the momentum CSV files

Run the scanner:

```bash
python3 new_code_transcipt_load_only.py
```

The scanner reads the NSE equity symbol list, updates the SQLite price cache at `nse_stock_prices.sqlite3`, calculates momentum, and writes its CSV/XLSX output files, including `NSE_All_Stocks_Momentum_V2.csv`.

Stocks that cannot be processed are logged in the SQLite `stock_data_issues` table. It records the symbol, Yahoo ticker, reason, number of traded sessions found, required history, cached date coverage, last price-download error, attempt count, and whether the issue is still pending or has been resolved. A later successful scan marks that symbol's pending issues resolved. To inspect unresolved rows, query `SELECT * FROM stock_data_issues WHERE status='pending'` in the database.

To retry pending downloads with a longer history window, run:

```bash
python3 retry_stock_data.py
```

The retry script saves recovered daily prices to the database. Symbols with at least 200 traded sessions are marked `ready_for_rescan`; run the scanner again to process and rank them. Remaining failures print their ticker, cached date range, session count, and download error for manual review, and stay `pending` in `stock_data_issues`.

Price history is cached in the database. A symbol already checked on the current date is skipped. On a later date, the scanner refreshes recent history with a seven-day overlap; a symbol with no cached prices starts with about 400 calendar days of history. This overlap allows recent price corrections to be applied.

Each scanner run also saves its V1 and V2 ranks in the `momentum_rank_history` table in the same database. This preserves daily rank snapshots for later comparison with future prices. A fresh database gets its first snapshot the next time you run the scanner; past rankings cannot be recovered unless you have their CSV files.

The scanner saves a `Sector` column for each stock, based on Yahoo Finance company classification, and caches sector classifications in `stock_classifications`. It also saves daily benchmark closes in `index_daily_prices` for comparison with each stock. Large-cap stocks use Nifty 100, mid-cap stocks use Nifty Midcap 150, and small-cap stocks use an ETF tracking Nifty Smallcap 250 (the direct index history is not consistently available from Yahoo Finance). Sector classifications are mapped to corresponding Yahoo Finance NSE sector-index tickers; this is a broad mapping and can be missing for some stocks.

The scanner evaluates saved rankings after 1, 5, 20, and 60 trading sessions and stores results in `rank_forward_outcomes` and `rank_evaluation_runs`. For V2 scores of 75 or higher, a rise is correct, a fall is incorrect, and a flat return is neutral. Below 75, a stock is correct only if its return is lower than both its mapped sector index and market-cap index; a flat stock return is neutral. If required benchmark prices or mappings are unavailable, the result is marked unavailable and excluded from the hit rate. The dashboard's correctness view can filter rank dates by a start/end range and filter or search results by sector; it summarizes correct, incorrect, neutral, and unavailable outcomes for each stock over that range. A horizon remains pending until enough future prices are available.

Sector and benchmark data refresh when the scanner runs. Yahoo Finance ticker coverage can be incomplete. Sector membership and AMFI market-cap classification are not archived by effective date, so historical evaluations apply the currently stored classification to old snapshots. Existing V2 evaluation rows are rebuilt once after this rule update.

To reconstruct up to one year of historical rankings from cached daily prices and backtest them, run:

```bash
python3 backtest_momentum_history.py --days 365
```

This command uses the scanner's V2 scoring rules and does not download prices. Before writing, it compares reconstructed current V2 scores with the saved current snapshot and stops if they differ. Historical ranks can only be created for dates with at least 200 prior traded sessions; exact past NSE membership was not archived. Increase `--days` to use a longer calendar lookback, but that cannot create ranks for dates lacking enough cached history.

With the current cache (prices from October 20, 2025 through November 23, 2026), the backfill creates 70 trading-day rank snapshots from August 12 through November 23, 2026. Earlier dates are skipped because the cache does not yet contain 200 prior trading sessions for eligible stocks. Rebuilding a full year of ranks requires older daily price history before the target year, plus historical NSE listing data for the exact universe.

## Open the local dashboard

Start the dashboard:

```bash
python3 momentum_dashboard.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) in a browser. The dashboard reads the latest V2 rank snapshot from the `momentum_rank_history` table in `nse_stock_prices.sqlite3`. It does not read momentum CSV files. Run the scanner to save a new snapshot, then refresh the page.

The table supports searching, filtering by momentum status and market-cap category, and sorting by any column. The dashboard always shows the latest V2 snapshot; it has no CSV input option.

## Nifty factor macro on GitHub Pages

The compact static dashboard is `docs/macro.html`. It shows the factor result, why it was selected (or withheld), and all four parsed values with source publication dates. Refresh the existing SQLite database and create its public JSON snapshot with:

```bash
python3 macro_factor_data.py
```

The script fetches quarterly real GDP growth from MoSPI, household inflation expectations from RBI's IESH release, and two daily 10-year G-Sec par yields from FBIL. These observations and the decision history are stored in the existing `nse_stock_prices.sqlite3`; only the compact `docs/macro-momentum.json` snapshot is published. `publish_ranks.sh` runs the refresh before exporting site data.

The decision function is `nifty_factor_decision()` in `macro_factor_data.py`. GDP is Up at 6% or above and Down at 5% or below; PMI above 50 signals expansion and PMI below 50 signals slowdown (above 55 is strong expansion). Growth is Up or Down only when GDP and PMI agree. Inflation expectations below 5% signal easing and above 6% signal rate pressure. Yield direction compares the latest five-session FBIL average with the preceding five-session average; ten consecutive sessions listed by FBIL are required from the same yield series. Rates are Up/Down only when inflation and yield signals agree. Growth Up + high inflation + rising yields gives confirmed Value; with flat or unavailable yield trend, the result is Provisional Value; with falling yields, the signals conflict and there is no confirmed pick. The remaining matrix is Growth Up + Rates Down → Momentum; Growth Down + Rates Down → Quality. Growth Down + Rates Up and mixed/neutral combinations have no confirmed recommendation. Default freshness limits are 150 days for GDP and inflation, 60 days for PMI, and 10 days for the yield observations; configure them with `MACRO_MAX_AGE_GDP_DAYS`, `MACRO_MAX_AGE_PMI_DAYS`, `MACRO_MAX_AGE_INFLATION_DAYS`, and `MACRO_MAX_AGE_BOND_YIELD_DAYS`.

PMI is read from `data/macro/pmi.csv` (or `PMI_CSV_PATH`) with `observation_date,publication_date,release_type,value` columns; the latest valid Final release is preferred, with Flash used only when no valid Final release exists. PMI release type and publication date are retained in SQLite and the JSON snapshot, and a Flash cannot overwrite a saved Final for the same period. Conflicting PMI values with the same observation date, release type and publication date are rejected. On `docs/macro.html`, enter the survey observation date, publication date, release type and headline value to preview the calculation, then use **Download pmi.csv** to save the row. Replace the local CSV, run `python3 macro_factor_data.py`, and publish the refreshed snapshot. The page links to S&P Global's public release archive; use an authorized PMI release. The script does not scrape PMI. Thresholds can be configured with `NIFTY_GDP_UP_PCT`, `NIFTY_GDP_DOWN_PCT`, `NIFTY_PMI_EXPANSION`, `NIFTY_PMI_STRONG`, `NIFTY_INFLATION_UP_PCT` and `NIFTY_INFLATION_DOWN_PCT`. If the RBI release page changes, set `RBI_IESH_URL`; the parser validates the explicit Table 3 headers and fails closed if they change. MoSPI's API omits publication dates; add verified publication dates and release URLs to `GDP_RELEASES`, or set both `GDP_PUBLICATION_DATE` and `GDP_SOURCE_URL` for a manually verified release. Run the logic test suite with `python3 -m unittest discover -s tests`.

The scanner imports market-cap categories into the database from [`amfi_market_cap_2026-06.csv`](amfi_market_cap_2026-06.csv). Categories come from AMFI's six-month average market capitalization list dated June 30, 2026. Symbols without a match are shown as `Unclassified`. See [AMFI's stock categorisation page](https://www.amfiindia.com/otherdata/categorisation-of-stocks) for the source list. The included classification file is a dated snapshot and does not update automatically.

## Publish rank snapshots with GitHub Pages

The static site is in [`docs/`](docs/). After each scanner run, the saved V2 rank snapshots are exported as JSON files under `docs/ranks/`; the page lets visitors select a date and search, filter, and sort ranks by sector and market cap. The SQLite database and price history are not published.

To publish the page, configure GitHub Pages once under **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**. The Actions workflow uploads the static `docs/` site and deploys it. To update rank data, run the scanner and push changed `docs/` files to `main`; that push triggers deployment. The page URL is `https://parthadevcommunity.github.io/money_purse/`.

To refresh local prices and ranks, then export, commit, and push the saved snapshots to GitHub Pages, run both commands from the project folder:

```bash
python3 new_code_transcipt_load_only.py
./publish_ranks.sh
```

The scanner updates the SQLite database and local ranking files. The publishing script does not download prices or change the database; it exports the saved ranks and pushes the static files. The push triggers the Pages deployment workflow.

### Schedule the daily refresh

Install the 5:00 pm Asia/Kolkata weekday job on this Mac with:

```bash
./install_daily_job.sh
```

The LaunchAgent checks NSE's official Cash Market holiday calendar and skips weekends and listed market holidays. If it cannot verify the calendar, it skips the run and logs the reason. It also skips publishing unless the new rank snapshot contains prices dated today. Logs are written to `logs/daily_refresh_publish.log` and `logs/daily_refresh_publish_error.log`. To check today's holiday status without running the scanner, use `python3 daily_refresh_publish.py --check-only`.

To remove the scheduled job:

```bash
launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.parthadevcommunity.moneypurse.daily-refresh.plist"
```

## Other files

- `print_sorted_momentum.py` — prints momentum results in ranked order.
- `new_code_transcipt_load_only.py` — downloads/caches NSE stock prices and generates momentum reports.
- `momentum_dashboard.py` and `momentum_dashboard.html` — local SQLite-backed web dashboard with ranking correctness results.

Generated price databases and momentum CSV/XLSX outputs are local data files and are excluded from Git.
