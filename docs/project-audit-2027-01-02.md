# Project Audit and Work Plan (2027-01-02)

This file is a scan of the `money_purse` repo. It lists junk code, things to remove or improve, documentation gaps, and the status of RAG, LLM, daemons, processes, UI features, Git Pages, daily refresh, breakout stocks, and rank graphs. It also records the open "rank not visible" bug.

## 1. Project shape

- Repo root: `/Users/parthagundarpi/Documents/money_purse`.
- Python package: `market_analytics/` (momentum, growth, value, publishing, macro, scheduling, tools).
- Static site (GitHub Pages source): `docs/`.
- Local web app: `web/nse_search.html` served by `market_analytics/tools/nse_search_app.py` (port 8790).
- Database: `nse_stock_prices.sqlite3` (not in Git, about 8 GB).
- Data archive: `money_purse_data.zip` (Google Drive, see `config/data_archive.txt`).

## 2. Junk code and things that can be removed

### 2.1 Legacy root launchers (keep, but optional)

Most root `*.py` files are one-line compatibility launchers that call `run_module` on the package version. They are documented in README. They are not junk by themselves, but they double the file count. If you want a smaller tree, keep only the ones named in README and delete the rest, then update README.

### 2.2 Likely dead or duplicate files

- `neew.py` (root) and `market_analytics/tools/neew.py` and `market_analytics/tools/scraper.py` / `scraper.py`: older scraping helpers. Check callers before removing.
- `new_code_transcipt_load_only.py` and `market_analytics/momentum/new_code_transcipt_load_only.py`: transcript loader variant. Superseded by `scripts/load_nifty500_concalls.py`.
- `nifty_stock-data_donwload.py` and `market_analytics/momentum/nifty_stock-data_donwload.py`: misspelled name. Superseded by the Nifty 500 concall loader.
- `retry_stock_data.py` and `market_analytics/momentum/retry_stock_data.py`: old retry helper. Check if still used.
- `megabull_bot.py`: paper trading bot. Only referenced in README/paper trade. Keep if paper trading is used; otherwise remove.
- `momentum_dashboard.py`, `stock_trend_dashboard.py`, `breakout_dashboard.py` (root and package): older dashboards. The main pages are in `docs/` and `web/`. Check references.
- `build_stock_history.py`: builds per-stock history JSON. Used by publish scripts. Keep if publishing is used.
- `upstox_fundamentals_raw/` (673 JSON files): raw snapshots. Keep per rule 4 (keep raw snapshots). Do not delete without archiving.
- `pipeline_history.db`, `pipeline_history.db-wal`, `pipeline_history.db-shm`: legacy pipeline DB. Check if still read. Candidate for removal after confirming no code reads it.
- `data/raw/concalls/`: raw PDFs. Ignored by Git. Keep until parsed, then can be deleted (loader deletes after parse).
- `reports/` has many large JSON files (momentum signals, 646 backfill rank files). These are published assets for Git Pages; keep.

### 2.3 Test files that may be stale

- `tests/test_nse_20microns_pilot.py`, `tests/test_sector_index_momentum.py`: pilot/sector tests. Run them to confirm they still pass.
- `tests/test_upstox_value_metrics.py`: may need network. Check.

### 2.4 Untracked scripts (not committed)

- `scripts/run_concall_rag_summary_parallel.py`
- `scripts/run_rag_background.py`
- `scripts/run_rag_simple.py`

These are untracked. Either commit them or remove them. `run_rag_background.py` and `run_rag_simple.py` look like experiments; review before keeping.

## 3. Things that can be made better

- Split `market_analytics/tools/nse_search_app.py` (very large) into modules: API routes, daemon management, system status.
- Split `web/nse_search.html` (1200+ lines) into smaller files or components.
- Remove `.DS_Store` files (present in several folders). Add to `.gitignore` (already likely ignored, but clean them).
- Add type hints and docstrings to older modules (`scraper.py`, `neew.py`).
- Use a single config file for intervals, model names, and ports instead of hardcoding in plists and Python.
- Add a health check endpoint (`/api/health`) for Docker and monitoring.
- Make the daily refresh lock handling more robust (stale lock fixed in 2026-12-29, but verify).
- Reduce database size: `value_rendered_filing_imports` is 1,405 MB. Archive or compact old rows.
- Add pagination to large API responses (news, ranks) to avoid huge payloads.

## 4. Things that need more work

- Full Nifty 500 concall loading and RAG index (in progress; `scripts/load_nifty500_concalls.py`).
- Concall RAG summaries for all transcripts (daemon `rag_summary` running).
- LLM labels/summaries for 36+ concalls (only TCS and RELIANCE done).
- News tagging: 86 untagged Trendlyne, 189 Twitter, 1,555 Telegram remain.
- Value pipeline: promote more days; fill missing shares/market cap per snapshot.
- Growth pipeline: more annual statement coverage.
- Breakout stocks: verify current output and add to Git Pages nav if missing.
- Rank visibility bug (section 11).

## 5. README gaps

The README is large but missing or unclear on:

- A short "what this project does" summary at the top.
- A map of all local app features (modes, buttons, endpoints).
- A map of all Git Pages options (section 10).
- How to check/start/stop every daemon and process (section 8).
- What RAG is, why it is used, and what a RAG summary is (section 6).
- What the LLM is used for (section 7).
- How to verify work (tests, py_compile, SQL checks) (section 12).
- Breakout stocks feature.
- Daily refresh schedule and how to run it manually.
- Rank graphs location and how to read them.

## 6. RAG: what it is and why it is used

RAG = Retrieval-Augmented Generation. The local app answers questions over concall (earnings call) transcripts. Instead of sending the whole transcript to the model, it:

1. Splits transcripts into chunks and stores them in SQLite (`concall_chunks`) and ChromaDB.
2. Embeds chunks with Ollama `nomic-embed-text` (768 dims).
3. On a question, retrieves the most relevant chunks (hybrid: vector + FTS5).
4. Sends only those chunks to the LLM with a prompt that asks for a cited answer.
5. Returns the answer plus source quotes, symbols, quarters, and URLs.

Why RAG: transcripts are long (tens of thousands of characters). RAG keeps the model within its context window and gives traceable sources. It also scales to the full Nifty 500 set.

RAG summary: a per-company, per-quarter map-reduce summary stored in `concall_rag_summary`. The daemon `run_concall_rag_summary_all.py` builds one summary per (symbol, quarter_end) from chunks. It is resumable (skips done pairs). These summaries feed the "Concall RAG" ask mode and the UI.

## 7. What the LLM is used for

- Database ask (`db_ask`): turns a natural-language question into one read-only SQL SELECT, runs it, and summarizes the rows. Used by `/api/ask?scope=db`.
- Concall AI (`concall_ai`): extracts Q&A labels (answered/partial/not answered), commitments, topic stance, and a summary from a transcript. Used by `concall_ai extract` and `/api/ask?scope=transcript`.
- RAG ask (`concall_rag`): answers a question from retrieved chunks with citations. Used by `/api/ask?scope=rag`.
- Comparison: compares two stocks (TCS vs INFY style) from saved rows.
- News tagging daemon: tags untagged news rows with NSE symbols.
- Eval: `scripts/eval_batch.py` runs 500 questions against the model.

Default model: `qwen3:8b` via Ollama. Embeddings: `nomic-embed-text`. Host: `OLLAMA_HOST` (default `http://127.0.0.1:11434`). Model override: `OLLAMA_MODEL`.

## 8. Daemons and processes

### 8.1 Manual daemons (started from the app UI or terminal)

| Name | Script | Log | Purpose |
|---|---|---|---|
| tag_daemon | scripts/run_news_llm_tag_daemon.py | logs/news_llm_tag_daemon.log | Tags untagged news rows with symbols via LLM. |
| rag_summary | scripts/run_concall_rag_summary_all.py | logs/concall_rag_summary_all.log | Single-process RAG summaries. |
| rag_summary_parallel | scripts/run_concall_rag_summary_parallel.py | logs/concall_rag_summary_parallel.log | Multi-worker RAG summaries. |
| llm_batch | scripts/run_concall_llm_all.py | logs/concall_llm_all.log | Runs concall_ai extract for unlabeled transcripts. |
| parallel_llm | scripts/run_concall_llm_parallel.py | logs/concall_llm_parallel.log | Multi-worker concall AI extract. |

### 8.2 Launchd daemons (macOS, auto-start)

| Label | Script | Interval | Purpose |
|---|---|---|---|
| com.parthadevcommunity.moneypurse.poll-nse | news_poller.py --source nse | 120s, market hours only | NSE announcements. |
| com.parthadevcommunity.moneypurse.poll-bse | news_poller.py --source bse | 120s, market hours only | BSE announcements. |
| com.parthadevcommunity.moneypurse.poll-trendlyne | news_poller.py --source trendlyne | 300s, market hours only | Trendlyne news. |
| com.parthadevcommunity.moneypurse.poll-telegram | news_poller.py --source telegram | 300s | Telegram channels. |
| com.parthadevcommunity.moneypurse.poll-twitter | news_poller.py --source twitter | 900s | Twitter handles. |
| com.parthadevcommunity.moneypurse.daily-refresh | daily_refresh_publish.py | daily | Full refresh + publish. |
| com.parthadevcommunity.moneypurse.nse-search | nse_search_app.py | at load | Web app. |
| com.parthadevcommunity.moneypurse.hourly-news | hourly_news.py | hourly | Legacy hourly news (replaced by pollers). |
| com.parthadevcommunity.moneypurse.trendlyne-news | trendlyne_news.py | 15 min weekdays | Legacy Trendlyne job (replaced by pollers). |

### 8.3 Other long-running processes

- Ollama server: `ollama serve` (often in a `screen` session named `ollama`). Provides the LLM and embeddings.
- RAG summary daemon: currently running in `screen` session `rag-summary` (PID seen 50120). Single-process mode.
- News pollers: 5 processes (PIDs 40054, 40057, 40060, 40063, 40068).
- Web app: PID 62812.

### 8.4 How to check processes

- List all: `ps aux | grep -E "news_poller|nse_search_app|ollama|run_concall" | grep -v grep`
- Launchd list: `launchctl list | grep moneypurse`
- App UI: open `http://127.0.0.1:8790`, mode "Backend status", or `/ask-loop`.
- API: `curl http://127.0.0.1:8790/api/system` and `/api/daemon/status` (if exposed).
- Logs: `tail -f logs/<name>.log`.

### 8.5 How to start or stop

Launchd:
- Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<plist>`
- Stop: `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/<plist>`
- Restart: bootout then bootstrap.

Manual daemons (from app UI): Backend status page has Start/Stop buttons per daemon. Or run the script directly:
- `python3 -u scripts/run_concall_rag_summary_all.py >> logs/concall_rag_summary_all.log 2>&1 &`
- Stop: `pkill -f run_concall_rag_summary_all.py` (careful: matches the process).

Screen sessions:
- List: `screen -ls`
- Attach: `screen -r rag-summary` or `screen -r ollama`
- Detach: Ctrl+A then D.
- Kill a screen: `screen -S rag-summary -X quit`.

Ollama:
- Start: `ollama serve` (or `brew services start ollama`).
- Stop: `pkill -f "ollama serve"` or `brew services stop ollama`.

Web app:
- Start: `python3 nse_search_app.py`
- Stop: `pkill -f nse_search_app.py` or use the launchd job.

## 9. Features in the local UI (web/nse_search.html)

Modes in the `#mode` dropdown:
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

Other UI features:
- Date filter (per mode; reloads dates per mode).
- "Tagged only" checkbox (news, twitter, telegram, brief, NSE/BSE filings).
- Score filter (positive/negative/zero).
- Rebuild index button.
- Manual tagging link.
- Paper trade link.
- Ask AI panel with 3 scopes: Database, Concall RAG, Transcript. Shows sources with titles, snippets, URLs.
- Ask feedback loop status page at `/ask-loop`.
- Backend status: DB size, table rows, momentum history, alert log, last refresh, saved backtest, "Run backtest now", "Run refresh now", daemon controls, log viewer, LLM RAM.
- Phone alerts mode: shows alerts with emoji, symbol, score, source, time, summary, link.
- Symbol brief: price, ranks and scores, news, concalls, growth/value/momentum.
- Bulk tagging and manual tagging page (`/manual-tag.html`).
- Paper trading page (`/paper-trade`): multi-account, historical dates, autocomplete, LLM scenario runner, live price via Yahoo.

## 10. Git Pages (docs/)

Deployment: `.github/workflows/pages.yml` deploys the `docs/` folder to GitHub Pages on push to `main` when `docs/**` changes (or manual dispatch). URL is the repo's GitHub Pages URL.

Pages available (from `docs/index.html` and `docs/graphs.html`):

Rank pages:
- index.html: Momentum ranks (V2), with day change, sector index, sector rank difference, breadth.
- value.html: Value ranks.
- growth.html: Growth ranks.
- growth-value.html: Growth + Value (50/50).
- growth-momentum.html: Growth + Momentum (75/25).
- value-momentum.html: Value + Momentum (50/50).
- combined.html: Combined (Growth 35% + Value 35% + Momentum 30%).
- macro.html: Nifty factor macro.

Tools:
- graphs.html: Graphs & history hub.
- momentum-signals.html: Buy/Sell/Hold signals by variant and year.
- variant-calculation-guide.html: how each variant is calculated.
- stock-trend.html: stock trend analysis.
- breakout.html: breakout stocks.
- 52-week-high.html: 52-week highs.

Graphs hub sections:
- Per-stock history: stock-momentum.html, stock-value.html, stock-growth.html, stock-combined.html.
- All-stocks views: momentum-all-stocks.html.
- Rank pages (with sector history graphs): index, value, growth, combined, growth-value, growth-momentum, value-momentum.
- Signals, variants & guides: momentum-signals, variant-calculation-guide, stock-trend.
- Other: macro.

Data files published: `docs/ranks/*.json` (740 dates), `docs/ranks-index.json`, `docs/growth-ranks/`, `docs/value-ranks/`, `docs/strategy-trades/`, `docs/sector-breadth.json`, `docs/swing-backtest.json`, `docs/data-manifest.json`.

All Git Pages options should be listed in a single "Site map" document. Currently they are spread across index.html and graphs.html nav links. A dedicated `docs/site-map.md` (or a section in README) would help.

## 11. Rank not visible (open bug)

Symptom: rank is not visible any more; it moved to the graphs tab. The main Momentum page (`docs/index.html`) still has a `Rank` column in its table (`cols` includes `Rank`) and loads `ranks/<date>.json` which contains `Rank`. So the data is present. The issue may be:

- CSS: `tbody tr { content-visibility: auto; }` can hide rows until scrolled in some browsers.
- The `Rank` column may be off-screen because the table is wide (`width: max-content`) and the first column is sticky; horizontal scroll may hide Rank if the user does not scroll.
- In the graphs tab, rank history may not render if `rank-history-graph.js` fails to load or the data file is missing.

Action: open the deployed page in a browser, check the Network tab for `ranks/<date>.json`, and check the console for JS errors. Also verify `docs/ranks/2027-01-01.json` has `Rank` (it does). If the column is only hidden by scroll, add a sticky `Rank` column next to `Stock`, or move Rank to the second sticky column.

I did not view the page in a browser, so this is unverified.

## 12. Work that needs verification

- Browser view of all UI changes (many commits say "not viewed in browser").
- `tests/` suite: run `python3 -m unittest discover -s tests`.
- RAG summary daemon progress: check `concall_rag_summary` row count.
- Daily refresh: last run failed at `publish_ranks.sh` on 2026-12-28 (missing `requests`); verify it now passes.
- Value promotion: verify promoted rows and weak days.
- Breakout stocks output: verify `docs/breakout.json` and `breakout.html`.
- Rank graphs: verify they render with current data.
- Paper trading: verify buy/sell flows and live price.
- News tagging: verify untagged counts after daemon runs.
- LLM: verify `/api/ask` for all 3 scopes after model changes.

## 13. Daily refresh

- Script: `market_analytics/scheduling/daily_refresh_publish.py` (launcher `daily_refresh_publish.py`).
- Launchd job: `com.parthadevcommunity.moneypurse.daily-refresh`.
- Steps: quality refresh, manifest, alert delivery, publish ranks. Each best-effort.
- Lock file handling: stale lock removed when PID is dead; Value pipeline retries on DB lock.
- How to run manually: `python3 daily_refresh_publish.py`.
- Logs: check `logs/` (daily refresh log location per plist).
- Status check: `launchctl list | grep daily-refresh`; look for exit code 0.

## 14. Breakout stocks

- Code: `market_analytics/momentum/breakout_stocks.py` (launcher `breakout_stocks.py`), publisher `market_analytics/publishing/publish_breakout_stocks.py`.
- Page: `docs/breakout.html`.
- Data: `docs/breakout.json`.
- Part of daily refresh / publish pipeline. Verify the page shows current data.

## 15. Ranks graphs

- Hub: `docs/graphs.html`.
- Per-stock: `stock-momentum.html`, `stock-value.html`, `stock-growth.html`, `stock-combined.html`.
- All-stocks: `momentum-all-stocks.html`.
- Sector breadth + rank history: embedded in `docs/index.html` and `rank-history-graph.js`.
- Data: `docs/stock-momentum-history.json`, `docs/stock-value-history.json`, `docs/stock-growth-history.json`, `docs/sector-breadth.json`.

## 16. Suggested next steps

1. Run the test suite and fix failures.
2. Verify the rank visibility bug in a browser and apply the sticky-column fix if needed.
3. Commit the untracked scripts or remove them.
4. Write a site map for Git Pages and a feature list for the local app (can be added to README).
5. Document daemon start/stop in README (section 8 above can be copied).
6. Continue Nifty 500 concall loading and RAG summaries.
7. Finish news tagging backlog.

---

Generated by Buffy on 2027-01-02. Not all items were verified by running code; see section 12.