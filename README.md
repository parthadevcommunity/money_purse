# Money Purse: NSE Stock Research

Money Purse is a research tool for NSE-listed stocks. It has three ranking systems (Momentum, Growth, Value), news capture and alerts, concall transcript search, and a local web app with a question box that uses a local LLM. It publishes a static site on GitHub Pages.

Repository: `/Users/parthagundarpi/Documents/money_purse`

## What is in this repo

- `market_analytics/` — Python package with all application code.
  - `momentum/` — price collection, scanner, backtesting, dashboard.
  - `growth/` — Growth ranking and NSE gap auditing.
  - `value/` — filings, normalization, inventory, Value ranking.
  - `publishing/` — rank-history and static-page exporters.
  - `macro/` — Nifty factor and macro data.
  - `scheduling/` — daily refresh orchestration.
  - `tools/` — transcript, news, search, and LLM tools.
- `scripts/` — runnable shell and Python scripts.
- `web/` — local dashboard pages.
- `docs/` — GitHub Pages source files and generated rank exports.
- `tests/` — unit tests.

## New machine setup (fresh clone)

1. Clone and enter the folder:

   ```bash
   git clone <repo-url> money_purse
   cd money_purse
   ```

2. Install system tools:
   - Python 3.11 or newer.
   - Ollama (for local ask and embeddings). Install from https://ollama.com/download, or on macOS: `./scripts/setup_local_llm.sh --install`.
   - Tesseract (for Telegram image OCR): `brew install tesseract` on macOS, `sudo apt-get install -y tesseract-ocr` on Ubuntu/Debian.

3. Run the setup script:

   ```bash
   ./scripts/setup_all.sh
   ```

   It installs Python packages, adds Telugu OCR data if Tesseract is present, starts Ollama, and pulls `qwen3:8b` and `nomic-embed-text`.

4. Add the data. `nse_stock_prices.sqlite3` is not in Git. Two options:
   - Download the ready data archive (recommended, about 8 GB):

     ```bash
     ./scripts/get_data.sh
     ```

     This downloads from Google Drive, verifies the checksum, and extracts into the project root.
   - Or copy `nse_stock_prices.sqlite3` from another machine, or rebuild the needed tables with the commands below.

5. Check the local model, then start the web app:

   ```bash
   python3 scripts/verify_local_llm.py
   python3 nse_search_app.py   # http://127.0.0.1:8790
   ```

6. Optional jobs and data loads:
   - Hourly news: `python3 hourly_news.py`, or install both jobs with `scripts/install_hourly_news_job.sh`.
   - Telegram channels: edit `telegram_channels.txt` (one public channel per line).
   - Nifty 500 concalls and RAG index: `python3 -u scripts/load_nifty500_concalls.py`.

## Docker (optional)

Run the app in a container with Ollama:

```bash
docker-compose up -d
```

On first run the container downloads the data archive if the database is missing. Data and models are stored in Docker volumes.

Note: on macOS, Ollama in Docker runs on CPU only. For better speed, run Ollama on the host and set `OLLAMA_HOST=http://host.docker.internal:11434` in `docker-compose.yml`, and comment out the `ollama` service.

## Local web app

Start the main web app:

```bash
python3 nse_search_app.py
```

Open [http://127.0.0.1:8790](http://127.0.0.1:8790). It includes stock search, Momentum/Value/Growth views, news, Twitter, Telegram, symbol brief, and the ask box. The ask box has three modes:

- Database: answers from SQLite with SQL.
- Concall RAG: searches concall transcripts and returns quoted sources.
- Transcript: answers from one selected transcript.

The app reads `nse_stock_prices.sqlite3`. It does not change ranks unless you use the refresh button.

### Local app modes (in the `#mode` dropdown)

- News (Trendlyne)
- All news (all 3 sources)
- Portfolio news
- NSE filings
- BSE filings
- Twitter
- Telegram
- NSE tickers
- Symbol brief
- Backend status
- Phone alerts

### Other local app features

- Date filter (per mode), "Tagged only" checkbox, score filter (positive/negative/zero).
- Rebuild index button, manual tagging link, paper trade link.
- Ask AI panel with sources (titles, snippets, URLs).
- Ask feedback loop status page at `/ask-loop`.
- Backend status page: DB size, table rows, momentum history, alert log, last refresh, backtest, daemon controls, log viewer, LLM RAM, "Run refresh now", "Run backtest now".
- Phone alerts mode: alerts with emoji, symbol, score, source, time, summary, link.
- Symbol brief: price, ranks and scores, news, concalls.
- Bulk tagging and manual tagging page at `/manual-tag.html`.
- Paper trading page at `/paper-trade`: multi-account, historical dates, autocomplete, LLM scenario runner, live price via Yahoo.

### Key endpoints

- `/api/context?symbol=...` — symbol brief.
- `/api/news`, `/api/twitter`, `/api/telegram`, `/api/all-news` — news (support `symbol`, `tagged`, `date`).
- `/api/ask` — ask AI (scopes db, rag, transcript).
- `/api/system`, `/api/backtest`, `/api/backtest/run`, `/api/refresh/run` — backend.
- `/api/alerts` — phone alerts.
- `/api/daemon/start`, `/api/daemon/stop`, `/api/daemon/workers`, `/api/daemon/rag-workers` — daemon control.
- `/api/health` — health check.
- `/api/ask-loop` — ask feedback loop status.

## Ask feedback loop and status page

The Database ask path has a self-correcting feedback loop. Every ask is saved in `ask_loop_runs` and its attempts in `ask_loop_steps` inside the SQLite database. The loop:

- Retries SQL errors up to 4 times and sends the error text back to the model.
- Retries 0-row news questions with a hint to search all 3 news tables.
- Runs a local UNION ALL fallback over Trendlyne, Twitter, and Telegram news by text and symbol.
- Reuses past corrected runs as SQL style examples for later questions.

Open [http://127.0.0.1:8790/ask-loop](http://127.0.0.1:8790/ask-loop) to see loop counts, each question, the first answer, and the new answer after tuning. The API is `/api/ask-loop`. Check it from the terminal with:

```bash
python3 -m market_analytics.tools.ask_feedback --limit 20
```

## Load Nifty 500 concalls

Download transcripts, parse them, delete PDFs, and build the RAG index:

```bash
python3 -u scripts/load_nifty500_concalls.py
```

The loader resumes from `reports/nifty500_concalls_progress.json`. Use `--limit N` for a small pilot. It deletes a PDF after a successful parse.

## Concall RAG (local search and answers)

`market_analytics/tools/concall_rag.py` builds chunks and local embeddings (ChromaDB plus FTS5) for concall transcripts. SQLite stays the source of truth.

```bash
python3 -m market_analytics.tools.concall_rag nifty500 --apply
python3 -m market_analytics.tools.concall_rag build --apply
python3 -m market_analytics.tools.concall_rag ask "What did TCS say about demand?" --symbol TCS
```

See `docs/concall-rag.md`.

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

Backfill older Telegram posts:

```bash
python3 -m market_analytics.tools.telegram_news --channels-file telegram_channels.txt --months 6 --pages 2000
```

News is stored in `trendlyne_news`, `twitter_news`, and `telegram_news`. You can filter by symbol in the web app or API: `/api/news?symbol=TCS`, `/api/twitter?symbol=TCS`, `/api/telegram?symbol=TCS`.

Trendlyne notes:

- The hourly run reads the last 3 days from the `market-insight` API, so each item gets its exact publish time. It falls back to the markets-today carousel page when the API fails.
- Each run also reads up to 2 pages of the "News By Trendlyne" editorial feed. These rows have category `Editorial`.
- `save()` matches rows by URL, same IST day, and same title. Exact repeats are removed and a unique index stops new repeats.
- Network calls retry once after a short timeout.
- News order: newest first. When times match, the newer row comes first.
- `python3 -m unittest tests.test_news_sort` checks news sort, the IST date filter, and Trendlyne row dedupe.

Symbol tagging notes:

- Tags are added when a news row is saved. The daily refresh also rebuilds `nse_search_index` and runs `python3 -m market_analytics.tools.news_schema --retag` to tag untagged rows.
- A company hint can use a short name, the start of a name, or a unique first word.
- A one-word company name in text matches only when it starts with a capital letter and is not a common English word. All-caps tickers always match.
- `python3 -m unittest tests.test_news_tags` checks the tagger and retag step.

Telegram notes:

- Only public channels work.
- Image-only posts are downloaded and read with OCR. OCR uses English and Telugu when Tesseract has the `tel` language pack. Set `TELEGRAM_OCR_LANGS=eng` to force English only.
- Set `TELEGRAM_OCR_THREADS` (default 4) to change OCR workers.
- `--workers N` crawls N channels in parallel.
- Each screen is saved as soon as it is read.
- `--months 6` stops at posts older than 6 months. `--pages N` sets the maximum screens to read.
- Redbox posts that duplicate a Twitter post are skipped and removed.
- Add channels to `telegram_channels.txt` for the hourly job.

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
- `com.parthadevcommunity.moneypurse.trendlyne-news`: Trendlyne only, every 15 minutes from Monday to Friday, 08:00 to 17:00 local time.

## Value stock ranking (separate from Momentum)

`value_fundamentals.py` is the filings-first Value calculation path. It reads accepted financial records from SQLite and writes Value metric snapshots and ranks to Value-specific tables; Momentum tables and calculations are separate.

`growth_ranking.py` is a separate Growth pipeline. It uses cached Yahoo annual statements first, fills gaps from parsed NSE annual filings, then verified BSE facts, and finally archived Upstox observations. Running Growth makes no network calls; refresh its Yahoo cache separately with `python3 -m market_analytics.yahoo_fundamentals`.

### Run Growth and publish only Growth data

```bash
python3 -u -m market_analytics.growth.growth_ranking
python3 -u -m market_analytics.publishing.publish_growth_ranks
```

The Growth exporter updates local files only. To make them visible on GitHub Pages, publish the resulting `docs/growth-ranks/` changes through the normal branch and review workflow. `scripts/publish_ranks.sh` is not Growth-only: it runs other exporters and pushes to `main`.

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

## Daily refresh

- Script: `market_analytics/scheduling/daily_refresh_publish.py` (launcher `daily_refresh_publish.py`).
- Launchd job: `com.parthadevcommunity.moneypurse.daily-refresh`.
- Steps: quality refresh, manifest, alert delivery, publish ranks. Each best-effort.
- Run manually: `python3 daily_refresh_publish.py`.
- Status check: `launchctl list | grep daily-refresh`.

## Breakout stocks

- Code: `market_analytics/momentum/breakout_stocks.py` (launcher `breakout_stocks.py`), publisher `market_analytics/publishing/publish_breakout_stocks.py`.
- Page: `docs/breakout.html`.
- Data: `docs/breakout.json`.

## Rank graphs

- Hub: `docs/graphs.html`.
- Per-stock: `stock-momentum.html`, `stock-value.html`, `stock-growth.html`, `stock-combined.html`.
- All-stocks: `momentum-all-stocks.html`.
- Sector breadth and rank history: embedded in `docs/index.html` and `rank-history-graph.js`.
- Data: `docs/stock-momentum-history.json`, `docs/stock-value-history.json`, `docs/stock-growth-history.json`, `docs/sector-breadth.json`.

## GitHub Pages

Deployment: `.github/workflows/pages.yml` deploys the `docs/` folder to GitHub Pages on push to `main` when `docs/**` changes (or manual dispatch).

See `docs/site-map.md` for the full site map.

## Verification

- Python edits: `python3 -m py_compile <file>`.
- Tests: `python3 -m unittest discover -s tests`.
- Data edits: one focused SQL query, show the result.
- LLM: `python3 scripts/verify_local_llm.py`.
- News: `python3 -m unittest tests.test_news_sort tests.test_news_tags`.

## Site map

See `docs/site-map.md` for the full GitHub Pages site map, local app feature index, key endpoints, and daemon commands.

## More documentation

- `docs/llm-data-guide.md` — where an LLM gets each kind of stock data.
- `docs/data-contract.md` — how to store data for fast AI use.
- `docs/project-audit-2027-01-02.md` — full project audit and work plan.
- `docs/pending-work.md` — open work items.
- `docs/phases.md` — phase history.
- `docs/local-llm-setup.md` — local LLM setup.
- `docs/concall-rag.md` — concall RAG details.
- `CHAT_SUMMARY.md` — rolling project state.
- `docs/conversation-log.md` — append-only session log.
EOF