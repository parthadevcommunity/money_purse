# Money Purse: NSE Momentum Scanner

This repository contains a momentum scanner for NSE-listed stocks, a local CSV dashboard, and related data utilities.

## Package layout

Application code is organized under `market_analytics/`:

- `momentum/`: price collection, scanner, backtesting, and dashboard
- `growth/`: Growth ranking and NSE gap auditing
- `value/`: filings, normalization, inventory, and Value ranking
- `publishing/`: rank-history and static-page exporters
- `macro/`: Nifty factor and macro data
- `scheduling/`: daily refresh orchestration
- `tools/`: transcript and YouTube utilities

Preferred commands use package module paths, for example
`python3 -m market_analytics.growth.growth_ranking` and
`python3 -m market_analytics.value.population_pipeline --step all`.
Legacy root scripts remain as compatibility launchers.

Supporting files are grouped separately: runnable shell scripts are in
`scripts/`, the local dashboard page is in `web/`, the dated AMFI reference
input is in `data/reference/`, and generated rank exports are in `outputs/`.
GitHub Pages source files remain in `docs/`.

## New machine setup (fresh clone)

Steps to run this project after `git clone` on a new machine:

1. Clone and enter the folder:

   ```bash
   git clone <repo-url> money_purse
   cd money_purse
   ```

2. Install system tools:
   - Python 3.11 or newer.
   - Ollama (for local ask and embeddings). Install it from
     https://ollama.com/download, or on macOS with Homebrew:
     `./scripts/setup_local_llm.sh --install`.
   - Tesseract (for Telegram image OCR):
     `brew install tesseract` on macOS,
     `sudo apt-get install -y tesseract-ocr` on Ubuntu/Debian.

3. Run the setup script:

   ```bash
   ./scripts/setup_all.sh
   ```

   It installs Python packages, adds Telugu OCR data if Tesseract is
   present, starts Ollama, and pulls `qwen3:8b` and `nomic-embed-text`.

4. Add the data. `nse_stock_prices.sqlite3` is not in Git. Two options:
   - Download the ready data archive (recommended, about 8 GB):
     ```bash
     ./scripts/get_data.sh
     ```
     This downloads from Google Drive, verifies the checksum, and extracts
     into the project root.
   - Or copy `nse_stock_prices.sqlite3` from another machine, or rebuild
     the needed tables with the commands in this README.

5. Check the local model, then start the web app:

   ```bash
   python3 scripts/verify_local_llm.py
   python3 nse_search_app.py   # http://127.0.0.1:8790
   ```

6. Optional jobs and data loads:
   - Hourly news (Trendlyne, Twitter, Telegram), plus Trendlyne every 15
     minutes on weekdays 08:00-17:00 local time:
     `python3 hourly_news.py`, or install both jobs with
     `scripts/install_hourly_news_job.sh`.
   - Telegram channels: edit `telegram_channels.txt` (one public channel
     per line).
   - Nifty 500 concalls and RAG index:
     `python3 -u scripts/load_nifty500_concalls.py`.

## Docker (optional)

Run the app in a container with Ollama:

```bash
docker-compose up -d
```

On first run the container downloads the data archive if the database is
missing. Data and models are stored in Docker volumes.

Note: on macOS, Ollama in Docker runs on CPU only. For better speed, run
Ollama on the host and set `OLLAMA_HOST=http://host.docker.internal:11434`
in `docker-compose.yml`, and comment out the `ollama` service.

## Local LLM (ask path)

The ask tools (`db_ask`, `concall_ai`, the web app) use a local Ollama model
and need no API key. On a new machine, run this once:

```bash
pip3 install -r requirements.txt
./scripts/setup_all.sh          # installs packages, starts Ollama, pulls qwen3:8b and nomic-embed-text, tests it
python3 scripts/verify_local_llm.py   # full check with two database questions
```

Model and server come from `OLLAMA_MODEL` (default `qwen3:8b`) and
`OLLAMA_HOST` (default `http://127.0.0.1:11434`). Full commands, hardware
needs and fixes: `docs/local-llm-setup.md`.

`git clone` gives you the code, not the data. The SQLite database,
raw files, logs, and RAG index are not in Git. Copy `nse_stock_prices.sqlite3`
from another machine or rebuild the tables with the commands below.

## Site map and feature index

See `docs/site-map.md` for the full GitHub Pages site map, the local app feature index, key endpoints, and daemon start/stop commands.

## Local web app

Start the main web app:

```bash
python3 nse_search_app.py
```

Open [http://127.0.0.1:8790](http://127.0.0.1:8790). It includes stock search,
Momentum/Value/Growth views, news, Twitter, Telegram, symbol brief, and the
ask box. The ask box has three modes:

- Database: answers from SQLite with SQL.
- Concall RAG: searches concall transcripts and returns quoted sources.
- Transcript: answers from one selected transcript.

The app reads `nse_stock_prices.sqlite3`. It does not change ranks unless you
use the refresh button.

## Ask feedback loop and status page

The Database ask path has a self-correcting feedback loop. Every ask is saved
in `ask_loop_runs` and its attempts in `ask_loop_steps` inside the SQLite
database. The loop:

- Retries SQL errors up to 4 times and sends the error text back to the model.
- Retries 0-row news questions with a hint to search all 3 news tables.
- Runs a local UNION ALL fallback over Trendlyne, Twitter, and Telegram news
  by text and symbol.
- Reuses past corrected runs as SQL style examples for later questions.

Open [http://127.0.0.1:8790/ask-loop](http://127.0.0.1:8790/ask-loop) to see
loop counts, each question, the first answer, and the new answer after
tuning. The API is `/api/ask-loop`. Check it from the terminal with:

```bash
python3 -m market_analytics.tools.ask_feedback --limit 20
```

## Load Nifty 500 concalls

Download transcripts, parse them, delete PDFs, and build the RAG index:

```bash
python3 -u scripts/load_nifty500_concalls.py
```

The loader resumes from `reports/nifty500_concalls_progress.json`. Use
`--limit N` for a small pilot. It deletes a PDF after a successful parse.

## Concall RAG (local search and answers)

`market_analytics/tools/concall_rag.py` builds chunks and local embeddings
(ChromaDB plus FTS5) for concall transcripts. SQLite stays the source of
truth. The current index covers the existing transcripts; full Nifty 500
concall loading is a later phase. See `docs/concall-rag.md`.

```bash
python3 -m market_analytics.tools.concall_rag nifty500 --apply
python3 -m market_analytics.tools.concall_rag build --apply
python3 -m market_analytics.tools.concall_rag ask "What did TCS say about demand?" --symbol TCS
```

## News capture (Trendlyne, Twitter, Telegram)

Run all news sources once:

```bash
python3 hourly_news.py
```

Run one source:

```bash
python3 trendlyne_news.py
python3 twitter_news.py --handles REDBOXINDIA
python3 telegram_news.py --channels @moneypurseadv
```

Backfill older Telegram posts (walks back with Telegram's `before` paging):

```bash
python3 -m market_analytics.tools.telegram_news --channels-file telegram_channels.txt --months 6 --pages 2000
```

News is stored in `trendlyne_news`, `twitter_news`, and `telegram_news`.
You can filter by symbol in the web app or API: `/api/news?symbol=TCS`,
`/api/twitter?symbol=TCS`, `/api/telegram?symbol=TCS`.

Trendlyne notes:

- The hourly run reads the last 3 days from the `market-insight` API, so each
  item gets its exact publish time. It falls back to the markets-today
  carousel page when the API fails.
- Each run also reads up to 2 pages of the "News By Trendlyne" editorial feed
  (`/api/stock/news-by-trendlyne/`). These rows have category `Editorial`.
- `save()` matches rows by URL, same IST day, and same title. Exact repeats
  are removed and a unique index on those 3 fields stops new repeats.
- Network calls retry once after a short timeout.
- Trendlyne news order: newest first. When times match, the newer row comes
  first.
- `python3 -m unittest tests.test_news_sort` checks news sort, the IST date
  filter, and Trendlyne row dedupe.

Symbol tagging notes:

- Tags are added when a news row is saved. The daily refresh also rebuilds
  `nse_search_index` and runs
  `python3 -m market_analytics.tools.news_schema --retag` to tag untagged rows.
- A company hint can use a short name ("Honasa Consumer"), the start of a
  name ("Great Eastern"), or a unique first word ("Alembic Pharma").
- A one-word company name in text matches only when it starts with a capital
  letter and is not a common English word. All-caps tickers always match.
- `python3 -m unittest tests.test_news_tags` checks the tagger and retag step.

Telegram notes:

- Only public channels work.
- Image-only posts are downloaded and read with OCR. OCR uses English and Telugu when Tesseract has the `tel` language pack. Set `TELEGRAM_OCR_LANGS=eng` to force English only.
- Set `TELEGRAM_OCR_THREADS` (default 4) to change OCR workers. Image posts on one screen are read in parallel.
- `--workers N` crawls N channels in parallel. It only matters with more than one channel.
- Each screen is saved as soon as it is read, so a long backfill keeps its progress if it stops early.
- `--months 6` stops at posts older than 6 months. `--pages N` sets the maximum screens to read.
- Redbox posts that duplicate a Twitter post are skipped and removed.
- Add channels to `telegram_channels.txt` for the hourly job.
- Telugu OCR data install: download `tel.traineddata` into the Tesseract `tessdata` folder, for example `/opt/homebrew/share/tessdata/`.

Run news alerts:

```bash
python3 -m market_analytics.tools.news_alerts --write
python3 -m market_analytics.tools.news_alerts --write --deliver
```

Install the news jobs:

```bash
./scripts/install_hourly_news_job.sh
```

This installs two macOS launchd jobs:

- `com.parthadevcommunity.moneypurse.hourly-news`: all news sources, every hour.
- `com.parthadevcommunity.moneypurse.trendlyne-news`: Trendlyne only, every
  15 minutes from Monday to Friday, 08:00 to 17:00 local time (IST on this
  machine). Logs: `logs/trendlyne_news.log` and `logs/trendlyne_news_error.log`.

## Value stock ranking (separate from Momentum)

`value_fundamentals.py` is the filings-first Value calculation path. It reads accepted financial records from SQLite and writes Value metric snapshots and ranks to Value-specific tables in `nse_stock_prices.sqlite3`; Momentum tables and calculations are separate.

`growth_ranking.py` is a separate Growth pipeline. It uses cached Yahoo annual statements first, fills available gaps from parsed NSE annual filings, then verified BSE facts staged in `value_external_financial_facts`, and finally archived Upstox observations. Yahoo rows identify their statement basis as unspecified because the Yahoo response does not label it; source, period, currency, and other filing provenance are retained in the row audit. Yahoo data is only used for INR statements, with monetary values normalized from rupees to crore and EPS left per share. The pipeline writes Growth-only `growth_scores` and `growth_refresh_log` tables, `outputs/growth/NSE_Growth_Ranking.csv`, and `outputs/growth/NSE_Growth_Missing_Data.csv`. Running Growth itself makes no network calls; refresh its Yahoo cache separately with `python3 -m market_analytics.yahoo_fundamentals`, or use the Value pipeline's `--step yahoo`. Run `python3 -m market_analytics.growth.growth_ranking`; sector peer minimum defaults to 5 and minimum data coverage to 60%, configurable with `--min-peer-count` and `--min-coverage`. Missing factors reduce the final score without rescaling. YoY/CAGR growth combines valid annual observations and caps extremes; positive PAT growth unsupported by revenue is discounted. EPS comparisons are suppressed across detected split, bonus, rights, or subdivision events. EBITDA is derived only when annual revenue, expenses, finance costs, and depreciation are explicit; operating margin uses EBIT/revenue. The CSV and published Growth table expose source validation; Yahoo basis is explicitly unverified, and NSE filings can be marked `REVIEW_REQUIRED`, so check provenance before relying on scores. Some inputs remain unavailable because the local cache does not contain complete annual statements for every issuer; do not substitute zeros or quarterly figures to force 100% coverage. Review the missing-data worklist and `growth_refresh_log` before interpreting ranks.

### Run Growth and publish only Growth data

Run these commands from the repository root. The first builds the local Growth score/CSV; the second exports Growth JSON into `docs/growth-ranks/`:

```bash
python3 -u -m market_analytics.growth.growth_ranking
python3 -u -m market_analytics.publishing.publish_growth_ranks
```

The Growth exporter updates local files only. To make them visible on GitHub Pages, publish the resulting `docs/growth-ranks/` changes through the normal branch and review workflow. `scripts/publish_ranks.sh` is not Growth-only: it runs other exporters and pushes to `main`.

To refresh Yahoo before reranking, start with a small pilot or a single company:

```bash
python3 -u -m market_analytics.yahoo_fundamentals --limit 20
python3 -u -m market_analytics.yahoo_fundamentals --symbol RELIANCE --symbol TCS
```

The collector serializes endpoint requests, pauses one second between endpoints by default, records each symbol's snapshot/errors in SQLite, and stops when Yahoo reports rate limiting. Available or partial snapshots are reused (7 days by default for this command); after a rate limit, the affected symbol is retried after a six-hour cooldown. Yahoo does not publish a fixed request interval in the reviewed documentation, so this pacing is a conservative client setting, not a guaranteed quota. A first full-universe run can take several hours; do not start one just to run Growth. Growth reads the cache and does not fetch fundamentals itself. Momentum already uses Yahoo price history; this collector adds fundamentals for Growth and Value.

Growth and Value use shared calculation helpers for statement-derived ROE, ROCE, debt/equity, and the underlying single-period earnings-growth formula. Their inputs and aggregation remain ranking-specific: Growth uses annual observations and blends YoY/CAGR growth, while Value uses TTM inputs (and annual earnings growth in its provisional inventory). Growth and Value also retain their existing vendor-ratio fallbacks when statement inputs are unavailable, so source selection and resulting values are not guaranteed to match. ROE is net income divided by average opening and closing equity, multiplied by 100; period-aligned equity is required for statement-derived ROE.

Run `python3 growth_nse_gap_scan.py` to check Growth gaps against live NSE filings. By default it refreshes the latest filings for scored symbols with gaps and active companies not yet ranked, asks the existing NSE importer to backfill up to 2,500 missing historical reports, refreshes Growth, then writes timestamped CSV and log files under `reports/`. Live filing data remains in review staging. Use `--local-only` to scan cached data, `--symbol SYMBOL` to restrict the scan, `--history-limit N` to change the backfill cap, or `--output PATH --log PATH` to choose exact destinations. The log records retrieval errors and the final per-metric gap counts; the CSV lists relevant filing URLs, dates, statement lines, units, and extraction validation status. NSE may block automated requests; a failed live run exits with status 2 and preserves the local audit output.

The legacy `python3 -m market_analytics.value.upstox_loader` command can archive Upstox fundamentals. The Value pipeline does not start a refresh automatically; it uses an already archived Upstox metric only as the last fallback when NSE and a verified staged BSE metric are unavailable.

`python3 -m market_analytics.value.upstox_value_metrics` collects daily prices using the official Upstox NSE instrument master and Full Market Quotes V3 (`GET /v3/market-quote/quotes?instrument_key=...`). The master is cached in SQLite for seven days. Quote requests batch up to 500 unique NSE equity instrument keys. Use `--limit N` for a small refresh or `--dry-run` to estimate batches without network access. A successful run is skipped for the rest of that India market date unless `--force` is supplied. Quote snapshots (including Upstox symbol, last trade time, response timestamp and raw response), batch statuses, missing instruments, run summaries, and persistent request timestamps are stored in SQLite. The migration only adds columns or creates new quote-collection tables; existing data is retained. The collector uses a shared SQLite reservation limiter with safety thresholds of 45 requests/second, 450/minute, and 1,800/rolling 30 minutes for V3 quotes. It retries HTTP 429 and temporary server failures with exponential backoff and `Retry-After`, resumes failed/interrupted batches, and refuses overlapping runs.

Market quotes are separate from financial statement refreshes. The fundamentals loader follows the [Upstox standard API rate limits](https://upstox.com/developer/api-documentation/rate-limiting/): it reserves requests persistently in SQLite, uses local safety ceilings of 45 requests/second, 450/minute, and 1,800 per rolling 30 minutes, and defaults to a 1.25-second gap with one worker. HTTP 429 stops new requests; partial endpoint failures are reported as partial and `--resume` retries incomplete payloads for the current snapshot date. Full fundamentals refreshes are intentionally slow because they make multiple requests per company. See [Upstox access and refresh instructions](docs/upstox-access.md) before running a bulk refresh. For a weekday scheduled quote refresh on macOS/Linux, add `15 16 * * 1-5 cd /Users/parthagundarpi/Documents/money_purse && python3 -m market_analytics.value.upstox_value_metrics >> value_quotes.log 2>&1` to the user's crontab. The quote collector's SQLite run lock prevents overlapping scheduled and manual quote runs.

The inventory derives P/E, P/B, EV/EBITDA, ROA, ROE, ROCE, debt/equity, FCF yield, and OCF/EV yield from Yahoo, NSE, verified staged BSE facts, and archived Upstox data in that priority order. Cash-flow yields prefer TTM values; when both aligned TTM cash-flow periods are unavailable, they fall back to an aligned filing-period value and record `TTM` or `FILING_PERIOD` in `sources_json` under `selected_cash_flow_yield_basis`. Yahoo-derived statement amounts require an explicit INR currency and are converted from rupees to crore; missing or unsupported values remain NULL. Yahoo's statement basis is not labeled, so it is recorded as unspecified rather than claimed to be consolidated or standalone. The BSE fallback is not an automatic filing downloader: BSE states that structured corporate financial data feeds require registration, a data plan, pricing/agreement and access; public BSE filing links can be staged with source metadata. The exchange requires listed entities to file Integrated Filing–Financial in XBRL through its Listing Centre. Per-metric source/date and formulas are recorded in `normalized_financials_json` and `sources_json`. EV/EBITDA and ROCE depend on the chosen statement definitions and may differ from vendor ratios. Annual earnings growth remains unavailable where two annual PAT filings cannot both be normalized to a known common unit. See [BSE Self Data Feed](https://marketdata.bseindia.com/) and [BSE filing circular](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=6b163bb8-fbe3-4e14-be9a-47b99f2cfaaf&id=20250523-40).

The filing collector records NSE Integrated Filing rows, preserves original documents, inspects XBRL structure, and caches explicitly referenced taxonomy resources. Facts remain in `value_xbrl_fact_staging` with `REVIEW` status; no taxonomy-to-financial mapping or automatic insertion into normalized financial rows is enabled. `python3 -m market_analytics.value.rendered_filing_ingest` uses the public filing feed loaded by NSE's Integrated Filing webpage and parses each selected iXBRL rendering into `value_rendered_filing_imports`. NSE does not publish API documentation for that feed, so the collector is isolated and may need updates if NSE changes the page. The import stores original labels, displayed values, source hashes, and review-only candidate calculations; it does not promote them to `value_financials`, snapshots, or ranks. Value weights and thresholds remain provisional.

For a small latest-filing pilot, use `python3 -m market_analytics.value.rendered_filing_ingest --symbol 20MICRONS --symbol RELIANCE`. For selected historical comparisons, `python3 -m market_analytics.value.rendered_filing_ingest --history-symbol 20MICRONS --period-end 2026-03-31 --period-end 2025-09-30` stages only those requested periods. `market_analytics.value.input_inventory` builds TTM cash flows only when it has an annual filing, current YTD filing, and matching prior-year YTD filing with the same basis, known units, and expected period starts. It uses FY + current YTD − prior-year YTD and labels pre-disposal and post-disposal FCF separately; otherwise TTM fields remain NULL with a reason.

`python3 -m market_analytics.value.input_inventory` rebuilds `value_metric_input_inventory` from the latest parsed NSE filings and latest Momentum daily close per symbol. Use `--symbols 20MICRONS RELIANCE` to rebuild selected records while preserving the rest of the inventory, and `--price-date 2026-12-08` to price a historical snapshot with that date's close instead of the latest close. Its `normalized_financials_json` stores monetary candidates in INR crore, with per-field source, period, basis, source scale, and conversion metadata; missing fields remain NULL. NSE flows retain their reported start/end dates and YTD status. It keeps PPE disposal proceeds, other bank balances, lease liabilities, and lease-liability payments separate; FCF before and after PPE disposal proceeds are distinct candidates. EV is calculated both excluding and including lease liabilities, deducting cash equivalents only and not other bank balances. The filing audit status and consolidation basis are preserved. It derives approximate shares from NSE paid-up share capital divided by face value; a separately verified exact share-count fact takes precedence when available. Market cap uses the selected share count and latest Momentum close, with source and date recorded. No normalized records are promoted to accepted financials; the command does not publish production ranks.

Use `--history-limit N` on `value.rendered_filing_ingest` to backfill up to N missing FY/prior-YTD source filings in one bounded batch. Repeated runs skip periods already staged with the current parser version. Records remain in review staging until explicitly accepted.

For a repeatable staged workflow, run `python3 -m market_analytics.value.population_pipeline --step all`. It executes six resumable stages in order: reparse staged NSE filings, populate latest and missing historical NSE filings, stage BSE fallback filings, refresh the paced Yahoo cache, rebuild the input inventory using Yahoo → NSE → verified staged BSE → Upstox precedence, then write a review-only provisional ranking preview. Yahoo snapshots are reused for 30 days by this pipeline. Use `--step yahoo --limit 20` for a small pilot, or `--step yahoo` to refresh stale symbols across the database; the first full refresh can take several hours. Other stages can be run individually with `--step reparse`, `--step populate`, `--step bse`, `--step normalize`, or `--step rank`. Use `--limit N` for a smaller population batch and `--history-limit N` to control historical backfill size. This does not run Nifty 500 validation, promote data, write production Value ranks, or enter the daily schedule.

### Value pipeline commands

Run these from the project root. The `all` command reparses and populates NSE filings, rebuilds the fallback-aware inventory, then creates a provisional ranking preview. It writes no accepted financials or production ranks.

```bash
# Run all six stages and show output in the terminal
python3 -u -m market_analytics.value.population_pipeline --step all

# Run all stages and save/print a fresh log
python3 -u -m market_analytics.value.population_pipeline --step all 2>&1 | tee value_pipeline.log

# Run all stages and append output to the existing log
python3 -u -m market_analytics.value.population_pipeline --step all 2>&1 | tee -a value_pipeline.log

# Run only one resumable stage
python3 -u -m market_analytics.value.population_pipeline --step populate --history-limit 10000
python3 -u -m market_analytics.value.population_pipeline --step normalize
python3 -u -m market_analytics.value.population_pipeline --step rank

# Small population pilot; then normalize and preview that staged inventory
python3 -u -m market_analytics.value.population_pipeline --step populate --limit 20 --history-limit 40
python3 -u -m market_analytics.value.population_pipeline --step normalize
python3 -u -m market_analytics.value.population_pipeline --step rank

# Follow a saved log while a run is active
tail -f value_pipeline.log
```

Population is resumable: already parsed latest filings and historical periods with the current parser version are skipped on rerun. `--history-limit` bounds how many missing historical filing periods are attempted in that run; repeat `--step populate` until the final import summary shows no remaining eligible history work. The log from an already-running command cannot be recovered if it was started without `tee`; its output is available only in that terminal/session. Nifty 500 validation and daily scheduling are later steps and currently have no pipeline command.

Collector commands:

```bash
python3 -m market_analytics.value.filing_discovery --refresh-universe --pilot-limit 20
python3 -m market_analytics.value.rendered_filing_ingest --limit 20
python3 -m market_analytics.value.rendered_filing_ingest
python3 -m market_analytics.value.rendered_filing_ingest --retry-missing-inputs
python3 -m market_analytics.value.rendered_filing_ingest --reparse-staged
python3 -m market_analytics.value.rendered_filing_ingest --history-symbol 20MICRONS --period-end 2026-03-31 --period-end 2025-09-30
python3 -m market_analytics.value.filing_downloader --filing-id <filing-id>
python3 -m market_analytics.value.xbrl_inspector --filing-id <filing-id>
python3 -m market_analytics.value.taxonomy_registry --retry-missing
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

The scanner reads the NSE equity symbol list, updates the SQLite price cache at `nse_stock_prices.sqlite3`, calculates momentum, and writes its CSV/XLSX output files under `outputs/momentum/`, including `NSE_All_Stocks_Momentum_V2.csv`.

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

The script fetches quarterly real GDP growth from MoSPI, household inflation expectations from RBI's IESH release, and two daily 10-year G-Sec par yields from FBIL. These observations and the decision history are stored in the existing `nse_stock_prices.sqlite3`; only the compact `docs/macro-momentum.json` snapshot is published. `scripts/publish_ranks.sh` runs the refresh before exporting site data.

The decision function is `nifty_factor_decision()` in `macro_factor_data.py`. GDP is Up at 6% or above and Down at 5% or below; PMI above 50 signals expansion and PMI below 50 signals slowdown (above 55 is strong expansion). Growth is Up or Down only when GDP and PMI agree. Inflation expectations below 5% signal easing and above 6% signal rate pressure. Yield direction compares the latest five-session FBIL average with the preceding five-session average; ten consecutive sessions listed by FBIL are required from the same yield series. Rates are Up/Down only when inflation and yield signals agree. Growth Up + high inflation + rising yields gives confirmed Value; with flat or unavailable yield trend, the result is Provisional Value; with falling yields, the signals conflict and there is no confirmed pick. The remaining matrix is Growth Up + Rates Down → Momentum; Growth Down + Rates Down → Quality. Growth Down + Rates Up and mixed/neutral combinations have no confirmed recommendation. Default freshness limits are 150 days for GDP and inflation, 60 days for PMI, and 10 days for the yield observations; configure them with `MACRO_MAX_AGE_GDP_DAYS`, `MACRO_MAX_AGE_PMI_DAYS`, `MACRO_MAX_AGE_INFLATION_DAYS`, and `MACRO_MAX_AGE_BOND_YIELD_DAYS`.

PMI is read from `data/macro/pmi.csv` (or `PMI_CSV_PATH`) with `observation_date,publication_date,release_type,value` columns; the latest valid Final release is preferred, with Flash used only when no valid Final release exists. PMI release type and publication date are retained in SQLite and the JSON snapshot, and a Flash cannot overwrite a saved Final for the same period. Conflicting PMI values with the same observation date, release type and publication date are rejected. On `docs/macro.html`, enter the survey observation date, publication date, release type and headline value to preview the calculation, then use **Download pmi.csv** to save the row. Replace the local CSV, run `python3 macro_factor_data.py`, and publish the refreshed snapshot. The page links to S&P Global's public release archive; use an authorized PMI release. The script does not scrape PMI. Thresholds can be configured with `NIFTY_GDP_UP_PCT`, `NIFTY_GDP_DOWN_PCT`, `NIFTY_PMI_EXPANSION`, `NIFTY_PMI_STRONG`, `NIFTY_INFLATION_UP_PCT` and `NIFTY_INFLATION_DOWN_PCT`. If the RBI release page changes, set `RBI_IESH_URL`; the parser validates the explicit Table 3 headers and fails closed if they change. MoSPI's API omits publication dates; add verified publication dates and release URLs to `GDP_RELEASES`, or set both `GDP_PUBLICATION_DATE` and `GDP_SOURCE_URL` for a manually verified release. Run the logic test suite with `python3 -m unittest discover -s tests`.

The scanner imports market-cap categories into the database from [`data/reference/amfi_market_cap_2026-06.csv`](data/reference/amfi_market_cap_2026-06.csv). Categories come from AMFI's six-month average market capitalization list dated June 30, 2026. Symbols without a match are shown as `Unclassified`, except that the daily refresh first runs `backfill_market_cap_categories.py`, which reclaims AMFI rows listed with `-` instead of a symbol by company name, bands the rest from Yahoo market cap using the AMFI Large/Mid floors, and records recent IPOs with neither source as Small Cap. Each row's `source` column says which of those applied, so the assumption stays auditable. The same pass also fills blank sector classifications from cached Yahoo sector data. See [AMFI's stock categorisation page](https://www.amfiindia.com/otherdata/categorisation-of-stocks) for the source list. AMFI publishes a new list twice a year, as at 30 June and 31 December; the 30 June 2026 file is still the latest published, so refreshing means re-downloading that page's Excel file after the December list appears and re-importing it. The included classification file is a dated snapshot and does not update automatically.

## Publish rank snapshots with GitHub Pages

The static site is in [`docs/`](docs/). Momentum, Value, and Growth ranks are exported as JSON files under `docs/`; visitors can select a snapshot and search, filter, and sort stocks. Growth ranks are displayed at `growth.html`. The SQLite database and price history are not published.

To publish the page, configure GitHub Pages once under **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**. The Actions workflow uploads the static `docs/` site and deploys it. To update rank data, run the scanner and push changed `docs/` files to `main`; that push triggers deployment. The page URL is `https://parthadevcommunity.github.io/money_purse/`.

To refresh local prices and ranks, then export, commit, and push the saved snapshots to GitHub Pages, run both commands from the project folder:

```bash
python3 new_code_transcipt_load_only.py
./scripts/publish_ranks.sh
```

The scanner updates the SQLite database and local ranking files. The publishing script exports the saved Momentum, Value, and Growth ranks and pushes the static files. The push triggers the Pages deployment workflow.

### Schedule the daily refresh

Install the 5:00 pm Asia/Kolkata weekday job on this Mac with:

```bash
./scripts/install_daily_job.sh
```

To run Momentum, Value, and Growth manually in sequence, use `python3 daily_refresh_publish.py`.

The LaunchAgent checks NSE's official Cash Market holiday calendar and skips weekends and listed market holidays. If it cannot verify the calendar, it skips the run and logs the reason. Value refresh runs using the latest available completed-session prices even if Momentum fails or has no rank for that session. Growth ranks are then refreshed from archived Upstox fundamentals and staged NSE filings; `scripts/publish_ranks.sh` exports the refreshed Growth snapshot with the Momentum and Value data. Publishing waits until Momentum matches the latest completed NSE session. Logs are written to dated files such as `logs/daily_refresh_publish_YYYY-MM-DD.log` and the matching `_error.log`. To check today's holiday status without running the scanner, use `python3 daily_refresh_publish.py --check-only`.

The Momentum scanner checkpoints each processed symbol in SQLite. If a scan stops, rerun `python3 daily_refresh_publish.py`; it resumes from the first uncheckpointed symbol. A resumed scan keeps its original price-date cutoff. If it resumes an older date, it completes that snapshot and then scans today's universe before the Value refresh and publish. Runs that failed before checkpoint support was installed cannot be resumed and must start from the beginning.

To remove the scheduled job:

```bash
launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.parthadevcommunity.moneypurse.daily-refresh.plist"
```

### News pollers (real-time-ish news daemons)

Five per-source daemons poll news on short intervals and score alerts after each fetch. They run as macOS LaunchAgents with `KeepAlive`.

```bash
# Intervals: nse/bse 120s (market hours), trendlyne 300s (market hours),
# telegram 300s, twitter 900s.
for s in nse bse trendlyne telegram twitter; do
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.parthadevcommunity.moneypurse.poll-$s.plist"
  launchctl kickstart -k "gui/$(id -u)/com.parthadevcommunity.moneypurse.poll-$s"
done
```

Logs: `logs/poll_<source>.log`. To stop one source: `launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.parthadevcommunity.moneypurse.poll-<source>.plist"`.

## Other files

- `python3 -m market_analytics.growth.growth_nse_gap_scan --local-only` — audit Growth gaps against locally staged filings without NSE requests. This writes a CSV and log under `reports/`; the normal live mode may download filings and refresh Growth.
- `python3 -m market_analytics.momentum.backtest_momentum_history --days 365` — reconstruct historical ranks from cached prices; writes rank snapshots to SQLite.
- `python3 -m market_analytics.momentum.extend_price_history` — downloads older price history and updates SQLite; network and database writes.
- `python3 -m market_analytics.momentum.retry_stock_data` — retries pending ticker downloads and updates SQLite; network and database writes.
- `python3 -m market_analytics.momentum.recalculate_v2_history` — recalculates saved V2 scores in SQLite.
- `python3 nifty_stock-data_donwload.py` — legacy Nifty 50 scanner; downloads prices and writes CSV/XLSX files under `outputs/momentum/`.
- `python3 -m market_analytics.tools.download_transcript VIDEO_URL [--output PATH]` and `python3 -m market_analytics.tools.youtube_scraper PLAYLIST_URL [--output DIR]` — transcript utilities; contact YouTube and write local files.
- `python3 -m market_analytics.value.upstox_resume_incomplete --dry-run` and `python3 -m market_analytics.value.upstox_value_metrics --dry-run` — read-only previews for Upstox refresh targets and quote batches. Omit `--dry-run` only when you intend to make API requests.
- `python3 -m market_analytics.value.nse_upstox_data_probe --symbol 20MICRONS` — read-only comparison of one symbol's archived Upstox fundamentals against staged NSE filing inputs.
- `python3 -m market_analytics.value.bse_earnings_growth --limit 10` — network-backed BSE filing discovery; writes a discovery report and does not automatically accept financial facts.
- `python3 -m market_analytics.value.provisional_ranking` — builds a review-only Value preview in SQLite. `python3 -m market_analytics.value.value_stock_scoring` is a separate legacy scorer for a caller-supplied `fundamentals_snapshot` table.
- `python3 daily_refresh_publish.py --check-only` checks the NSE holiday calendar without running the refresh. A normal scheduled run can update SQLite, refresh data, and publish.
- `python3 daily_refresh_publish.py --kill` stops a refresh that is already running (it checks the PID in `logs/daily_refresh_publish.lock` and terminates the process tree). Each run now writes its own dated log file under `logs/` (for example `logs/daily_refresh_publish_2026-12-21.log`).
- `scripts/publish_ranks.sh` exports data and commits/pushes `docs/`; it has no dry-run mode. `scripts/install_daily_job.sh` installs a macOS LaunchAgent and should only be run when scheduling is intended.
- `momentum_dashboard.py` and `web/momentum_dashboard.html` — local SQLite-backed web dashboard with ranking correctness results.

The CSV/XLSX exports under `outputs/` are local reports, not the GitHub Pages data source, and have no in-repository readers. The dashboard reads SQLite. The Pages exporters read rank tables from SQLite and write JSON into `docs/`. Omit generating the exports if they are not needed.

Generated rank exports are written under `outputs/` and excluded from Git. The local dashboard HTML is kept under `web/`; published static pages remain under `docs/`.

The CLI `--help` checks and the commands explicitly marked `--dry-run`, `--local-only`, or `--check-only` are safe previews. Price-history extension/retry, rank recalculation, the full scanner, data refreshes, and the publishing/install scripts do not all provide dry-run modes; they can write to SQLite, fetch remote data, change the LaunchAgent, or push Git commits. Review their effects before running them.


## Project summary

Money Purse is a research tool for NSE stocks. It has Momentum, Growth, and Value rankings. It captures news and alerts. It stores concall transcripts and supports search and Q&A. It has a local web app with a question box that uses a local LLM. It publishes a static site in `docs/` on GitHub Pages.

## RAG and the local LLM

RAG means retrieval-augmented generation. The app answers questions over concall transcripts. It splits transcripts into chunks, stores them in SQLite and ChromaDB, and embeds them with Ollama `nomic-embed-text`. On a question it finds the most relevant chunks and sends only those to the model with a prompt that asks for a cited answer. It returns the answer plus source quotes, symbols, quarters, and URLs.

A RAG summary is a per-company, per-quarter summary stored in `concall_rag_summary`. The daemon `scripts/run_concall_rag_summary_all.py` builds one summary per (symbol, quarter). It is resumable and skips done pairs.

The local LLM (`qwen3:8b` by default) is used for:
- Database ask: turns a question into one read-only SQL SELECT, runs it, and summarizes the rows.
- Concall AI: extracts Q&A labels, commitments, topic stance, and a summary from a transcript.
- RAG ask: answers a question from retrieved chunks with citations.
- Comparison: compares two stocks from saved rows.
- News tagging daemon: tags untagged news rows with NSE symbols.

Model override: `OLLAMA_MODEL`. Host override: `OLLAMA_HOST` (default `http://127.0.0.1:11434`).

## Daemons and processes

Manual daemons (start from the app UI or terminal):
- tag_daemon: `scripts/run_news_llm_tag_daemon.py`, log `logs/news_llm_tag_daemon.log`.
- rag_summary: `scripts/run_concall_rag_summary_all.py`, log `logs/concall_rag_summary_all.log`.
- rag_summary_parallel: `scripts/run_concall_rag_summary_parallel.py`, log `logs/concall_rag_summary_parallel.log`.
- llm_batch: `scripts/run_concall_llm_all.py`, log `logs/concall_llm_all.log`.
- parallel_llm: `scripts/run_concall_llm_parallel.py`, log `logs/concall_llm_parallel.log`.

Launchd daemons (macOS, auto-start): 5 news pollers (nse, bse, trendlyne, telegram, twitter), daily refresh, nse-search app, and two legacy news jobs. See `docs/site-map.md`.

Start/stop:
- Launchd: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<plist>` to start; `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/<plist>` to stop.
- Manual: run the script with `>> logs/<name>.log 2>&1 &`; stop with `pkill -f <script>.py`.
- Ollama: `ollama serve` to start; `pkill -f "ollama serve"` to stop.
- Web app: `python3 nse_search_app.py` to start; `pkill -f nse_search_app.py` to stop.

Check processes:
- `ps aux | grep -E "news_poller|nse_search_app|ollama|run_concall" | grep -v grep`
- `launchctl list | grep moneypurse`
- Logs: `tail -f logs/<name>.log`
- App UI: Backend status page and `/ask-loop`.

## Verification

- Python edits: `python3 -m py_compile <file>`.
- Tests: `python3 -m unittest discover -s tests`.
- Data edits: one focused SQL query, show the result.
- LLM: `python3 scripts/verify_local_llm.py`.
- News: `python3 -m unittest tests.test_news_sort tests.test_news_tags`.

## Site map

See `docs/site-map.md` for the full GitHub Pages site map, local app feature index, key endpoints, and daemon commands.
