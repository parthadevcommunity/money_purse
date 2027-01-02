# Pending Work

Date: 2027-01-01 (IST). Updated with parallel LLM runner, daemon UI, and monitoring improvements.

This file lists the work that is still open in the money_purse project.
It includes the code to run and the reason each item is open.

## Phase A - BSE duplicate fix (DONE 2027-01-01)

Status: fixed and verified.

- Data: cleaned existing duplicates again (10,877 -> 10,710 BSE rows; 167 removed). 0 duplicate groups remain.
- Code: re-added dedup in `fetch_bse()` (key ignores scrip code) and in `save()` (skips rows whose company + title + publish time already exist). Added partial unique index `idx_exch_bse_dedup`.
- Verified: temp-DB test inserted 1 of 2 duplicate BSE rows on first save and 0 on re-run.

## Phase B - Daily refresh health

Status: in progress (holiday fallback added 2027-01-01).

Problem 1: NSE holiday calendar network failure.
- On 2026-12-31 the refresh skipped because `www.nseindia.in` was unreachable.
- Code: `market_analytics/scheduling/daily_refresh_publish.py`, function `get_nse_cash_market_holidays()`.
- The code fails closed on network error. This is safe but blocks the run.
- Fix applied: added local cache at reports/nse_holidays_cache.json. On network
  failure, the job now uses the cached list instead of skipping. Cache is
  refreshed on every successful fetch. Stale cache (wrong year) still fails
  closed.

Problem 2: value pipeline database lock.
- Log: `value_rendered_filing_ingest.py` failed with `sqlite3.OperationalError: database is locked`.
- Code: `market_analytics/value/population_pipeline.py` stage 1 calls `reparse_staged_candidates`.
- Fix applied: SQLite wait timeout raised from 300s to 3600s in `rendered_filing_ingest.py`.
- Fix applied: daily refresh retry waits are now 10, 20, 30, 60 minutes (was 10, 20, 40, 80 seconds).
- Logs now print each wait and retry number.

Commands:
- Check holiday status: `python3 daily_refresh_publish.py --check-only`
- Run full refresh: `python3 daily_refresh_publish.py`
- Run value step only: `python3 -u -m market_analytics.value.population_pipeline --step normalize`

## Phase C - Concall LLM pilot

Status: in progress. Parallel runner `scripts/run_concall_llm_parallel.py` is running
with 3 workers and OLLAMA_NUM_PARALLEL=3. 57 of 3,980 transcripts done as of
2027-01-01. ~3,923 remaining. Est. 8.5 days at current speed.
Retry logic added (--retries 2, --timeout 900). Resumable.
Performance: 3 workers = ~4x speedup vs single worker (3.1 min/call vs 13 min/call).

What it does:
- `concall_ai extract` reads one transcript and writes Q&A labels, commitments, topic stance, and a summary.
- Code: `market_analytics/tools/concall_ai.py`
- Tables: `concall_qa_labels`, `concall_commitments`, `concall_topic_stance`, `concall_summary`.

Pilot steps:
1. Pick 2-3 calls, for example INFY Q2 FY27.
2. Run: `python3 -m market_analytics.tools.concall_ai extract --symbol INFY --quarter 2026-09-30 --apply`
3. Check: quotes match the transcript, labels are fair, summary is correct.
4. If quality is good, batch the rest.

Note: an INFY run was started on 2026-12-31 but was interrupted before it finished.

## Parallel LLM runner (NEW 2027-01-01)

Status: running.

- scripts/run_concall_llm_parallel.py: processes concall transcripts in parallel
  across N workers. Each worker spawns concall_ai extract as a subprocess.
  Resumable: skips calls already in concall_summary.
- Ollama NUM_PARALLEL=3 enables true parallel processing.
- Performance: 3 workers = ~4x speedup (3.1 min/call vs 13 min/call).
- Daemon def in nse_search_app.py uses --workers 3.
- UI: worker count input (1-8), start/stop button, progress bar.
- Docs: docs/llm-parallel-performance.md.

## Phase D - Concall parsing gaps

Status: in progress (major fixes applied 2027-01-01).

Problems:
- YouTube-only transcripts (SBIN, MARUTI, ITC) are not parsed.
- Short cover PDFs (AXISBANK, KOTAKBANK, LT) parse poorly.

Code: `market_analytics/tools/concall_parser.py`, `market_analytics/tools/concalls.py`
Docs: `docs/concall-parser.md`

Proxy support added (2027-01-01): set `YOUTUBE_PROXY` (or `HTTPS_PROXY`/
`HTTP_PROXY`) in the environment; both the yt_dlp search and the
youtube_transcript_api fetch now use it. Residential proxies work best;
datacenter IPs may still be blocked.

YouTube parsing added (2027-01-01): `parse_text()` stores the full transcript
as one management turn. Q&A pairs are not extracted for YouTube. Better
segmentation is still open.

Scripts added (2027-01-01):
- `scripts/run_concall_fetch_all.py`: background fetch for missing transcripts (NSE + YouTube).
  Finished: OK=206, SKIPPED=294, FAILED=0, TOTAL=500 (2027-01-01).
- `scripts/run_concall_parse_all.py`: background parse of PDF transcripts into turns/Q&A.
  Parse watcher completed 180 YouTube transcripts. Re-run after more PDFs arrive.

Fixes applied (2027-01-01):
- Short PDFs (cover letters < 2000 chars) are now detected and skipped.
- Non-bold colon speaker labels (Name: text) are now detected. This fixes
  NSE transcripts like ASIANPAINT that use non-bold speaker names.
- Participant-list heuristic disabled when no bold list found (avoids
  mislabeling all turns as analyst).
- YouTube parse_text() now splits on 'thank you' boundaries instead of
  fixed chunks. Falls back to sentence chunks if no boundaries found.
- Background parse finished: 634 of 635 parsed. 1 skipped (BERGEPAINT, no YouTube fallback).

Fixes applied (2027-01-01, second pass):
- Short PDF fallback to YouTube: when an NSE PDF is a cover letter (< 2000
  chars), the parse script now looks up the YouTube transcript for the same
  symbol and quarter. If found, it parses that instead.
- YouTube speaker names: parse_text() now detects names from 'I'm X' and
  'from the line of X' patterns. Turns are tagged with the detected name.
- YouTube Q&A: parse_text() now extracts Q&A pairs. Analyst turns (with
  'from the line of' or short questions) are paired with following
  management turns.
- Role assignment improved: turns with 'from the line of' or short questions
  are tagged as analyst; others as management.

Improvements applied (2027-01-01):
- Added more boundary phrases: 'moving on', 'i'll take the next',
  'from the line of', 'next in line', 'back to you', etc.
- Added fallback: if too few boundaries, split on speaker introductions.
- Fallback speaker names: uses 'Management'/'Analyst' when no name detected.
- Fixed UnboundLocalError: role was referenced before assignment in the
  speaker fallback (parse_text). Role is now computed before the fallback.

Still open:
- YouTube segmentation quality depends on transcript structure.
- Q&A extraction is heuristic and may miss or merge pairs.

## Phase E - News tagging

Status: in progress.

Rule-based retag tagged 0 new rows because short names (Paytm, CG Power)
were missing from the index. Two background jobs now run:
- `scripts/run_news_alias_llm.py`: LLM fills the `aliases` column of
  `nse_search_index` with short names (batched). Finished: 2,671 of 2,671
  companies have aliases as of 2027-01-01.
- Index rebuilt (2027-01-01): 2,671 companies indexed, LLM aliases preserved.
- Retag (2027-01-01): tagged 15 new telegram rows; trendlyne/twitter 0.
- `scripts/run_news_llm_tag_daemon.py`: LLM tags untagged news rows
  directly. Rows the LLM cannot tag stay untagged and are flagged
  (`manual_tag_pending=1`) for manual review; they are not marked `NONE`.
  Manual tags are recorded with `scripts/record_news_tag.py` and fed back
  to the LLM as few-shot examples via the `news_tag_feedback` table.

UI added (2027-01-01): manual tagging interface on the Backend status page.
Lists untagged/flagged news rows and lets the user tag them with symbols.
Tags are saved to the news table and recorded in news_tag_feedback for
LLM few-shot learning. API: GET /api/news/untagged, GET /api/news/tag.

Commands:
- Alias generator: `python3 -u scripts/run_news_alias_llm.py`
- Tag daemon: `python3 -u scripts/run_news_llm_tag_daemon.py`
  Install as service: `./scripts/install_news_tag_daemon_job.sh`
- Rebuild index: `python3 -m market_analytics.tools.nse_search_index --rebuild`
- Retag: `python3 -m market_analytics.tools.news_schema --retag`
- Tests: `python3 -m unittest tests.test_news_tags tests.test_news_sort`

Manual news tagging UI: GET /api/news/untagged and GET /api/news/tag.
Tags are recorded via scripts/record_news_tag.py and fed back to the LLM as
few-shot examples. Untagged counts as of 2027-01-01: trendlyne 56, twitter 211,
telegram 1533. All untagged rows are flagged (manual_tag_pending=1).
## Phase F - Model tuning

Status: in progress (prompt fixes applied 2027-01-01).

Fixes applied to `market_analytics/tools/db_ask.py` (`SQL_SYSTEM`, `SUMMARY_SYSTEM`):
- Added a rule: valuation metrics from `value_metric_snapshots` must filter to the
  latest `snapshot_date` (fixes the "lowest PB ignores snapshot_date" issue).
- Added a "Column names" block listing exact columns for `value_metric_snapshots`,
  `value_financials`, `quarterly_results`, `daily_prices`, `concall_segments`,
  `concall_qa`, and `concall_transcripts` (fixes BAD_SQL from hallucinated
  column names like `basic_eps`, `v.ttm_pe`, `quarter_end` in `daily_prices`).
- Improved `SUMMARY_SYSTEM` to require a non-empty answer when rows exist.
- Added a retry in `_summarize` when the model returns an empty answer.

Still open:
- The news summary fallback still triggers sometimes; needs eval runs to confirm.
- Some eval questions may still show BAD_SQL; needs a fresh eval run to measure.
- Eval batch could not run (Ollama busy with 4 concurrent LLM jobs).
  Run when LLM batch finishes or use a separate Ollama instance.

Code:
- `market_analytics/tools/db_ask.py`
- `market_analytics/tools/concall_ai.py`
- `scripts/eval_batch.py`

Commands:
- Setup: `./scripts/setup_local_llm.sh --build-analyst`
- Verify: `python3 scripts/verify_local_llm.py`

## Phase G - Per-company RAG summary

Status: in progress.

Fix done: added `concall_rag_summary` table, `summarize_company()` map-reduce
function, and `summarize` CLI command in `concall_rag.py`.
Background runner: `scripts/run_concall_rag_summary_all.py`.
Running: 56 of 3,980 done as of 2027-01-01. ~3,924 remaining. Running via rag_summary daemon.

Code: `market_analytics/tools/concall_rag.py`
Tables: `concall_chunks`, `concall_chunk_fts`, `concall_rag_summary`

Command: `python3 -m market_analytics.tools.concall_rag summarize --symbol TCS --apply`

## UI - Backend status view (UPDATED 2027-01-01)

Status: done.

- Daemon start/stop buttons: each daemon card has Start/Stop button.
- LLM health check: button shows Ollama version, models, qwen3 presence.
- Worker count input: set workers (1-8) for parallel_llm. Restart to apply.
- Progress percentage: parallel_llm shows X/Y (Z%) with progress bar.
- Auto-refresh: page refreshes every 30 seconds.
- Professional monitoring layout: status dots, progress bars, cards.
- API: /api/daemon/start, /api/daemon/stop, /api/daemon/workers, /api/llm/health.

- Added daemon state and RAM usage to `/api/system` endpoint.
- Added Memory block (total, used, free, wired MB) and Daemons block
  (11 processes: tag daemon, alias generator, LLM batch, RAG summary,
  parse batch, fetch batch, 5 news pollers) to the Backend status page.
- Each daemon shows running/stopped, PID, RSS memory, and last log line.
- Code: `market_analytics/tools/nse_search_app.py`, `web/nse_search.html`.

## Phone alerts in local app (DONE 2027-01-01)

Status: done.

- Added `/api/alerts` endpoint to nse_search_app.py. Returns news_alerts rows
  with optional severity and symbol filters. Converts published_at_utc to IST.
- Added "Phone alerts" mode to web/nse_search.html dropdown. Shows alerts
  with emoji (🟢/🔴), symbol, score, source, time, summary, and link.
- 1,545 alerts in the database. Endpoint tested and returns data.
- App restarted via launchd. Endpoint verified: /api/alerts?limit=2 returns rows.

## Data distribution (Google Drive + Docker)

Status: in progress (scripts and Docker files added 2027-01-01).

Implemented:
- scripts/download_data.py: cross-platform download from Google Drive via gdown,
  SHA256 verify with retry, extract into project root. Handles placeholder
  FILE_ID gracefully.
- money_purse_data.zip built: 2.7 GB, 1140 entries. SHA256: 9947edaee65345c9ca4c54b2ad44d9c8fcdebf14ed41e163f95261f2ac392d42.
  SQLite file inside: 6.5 GB.
- scripts/get_data.sh (Linux/macOS) and scripts/get_data.bat (Windows).
- Dockerfile: Python 3.12, tesseract for OCR, requirements, entrypoint.
- docker-compose.yml: app + ollama services, volumes for data and models.
- scripts/docker_entrypoint.sh: downloads data if DB missing, then starts app.
- requirements.txt: added gdown and tqdm.
- setup_all.sh: points to get_data.sh when DB is missing.
- README.md: data archive download step and Docker section.
- config/data_archive.txt: placeholder FILE_ID and SHA256.

Still open:
- Test Docker build and run (Docker not installed on this machine).

Done:
- Built and tested the zip (2.7 GB). Uploaded to Google Drive.
- FILE_ID and SHA256 set in config/data_archive.txt.
- Download tested end to end with ./scripts/get_data.sh --force.
- scripts/update_data_archive.sh created for future updates.

## Phase H - Value pipeline

Status: in progress (2027-01-01).

Fixes applied:
- `previous_ttm_net_income` populated: 10,905 of 15,812 rows now have a value.
- Added `--step validate` to population_pipeline.py. Checks Nifty 500 coverage:
  495 of 500 symbols in value_financials. 5 missing: ABBOTINDIA, BAGMANE,
  BIRET, EMBASSY, MCX.
- Value pipeline already wired into daily_refresh_publish.py.

Still open:
- Three weak days stay in review: 2026-11-30, 2026-12-01, 2026-12-02.
- ~254 Nifty 500 symbols have no filing registry entry (data issue).
- 4,771 rows without ttm_net_income, 4,907 without previous_ttm_net_income.

Code:
- `market_analytics/value/promote_value_rows.py`
- `market_analytics/value/publish_value_financials.py`
- `market_analytics/value/population_pipeline.py`

Commands:
- Validate: `python3 -u -m market_analytics.value.population_pipeline --step validate`
- Promote (dry run): `python3 -m market_analytics.value.promote_value_rows`
- Publish financials (dry run): `python3 -m market_analytics.value.publish_value_financials`
- Full pipeline: `python3 -u -m market_analytics.value.population_pipeline --step all`

## Phone alerts in local app (DONE 2027-01-01)

Status: done.

- Added `/api/alerts` endpoint to nse_search_app.py. Returns news_alerts rows
  with optional severity and symbol filters. Converts published_at_utc to IST.
- Added "Phone alerts" mode to web/nse_search.html dropdown. Shows alerts
  with emoji (🟢/🔴), symbol, score, source, time, summary, and link.
- 1,545 alerts in the database. Endpoint tested and returns data.
- App restarted via launchd. Endpoint verified: /api/alerts?limit=2 returns rows.

## Data distribution (Google Drive + Docker) (DONE 2027-01-01)

Status: in progress (scripts and Docker files added 2027-01-01).

Implemented:
- scripts/download_data.py: cross-platform download from Google Drive via gdown,
  SHA256 verify with retry, extract into project root. Handles placeholder
  FILE_ID gracefully.
- money_purse_data.zip built: 2.7 GB, 1140 entries. SHA256: 9947edaee65345c9ca4c54b2ad44d9c8fcdebf14ed41e163f95261f2ac392d42.
  SQLite file inside: 6.5 GB.
- scripts/get_data.sh (Linux/macOS) and scripts/get_data.bat (Windows).
- Dockerfile: Python 3.12, tesseract for OCR, requirements, entrypoint.
- docker-compose.yml: app + ollama services, volumes for data and models.
- scripts/docker_entrypoint.sh: downloads data if DB missing, then starts app.
- requirements.txt: added gdown and tqdm.
- setup_all.sh: points to get_data.sh when DB is missing.
- README.md: data archive download step and Docker section.
- config/data_archive.txt: placeholder FILE_ID and SHA256.
- .dockerignore: excludes 6.5 GB DB, 1.1 GB chroma index, raw concalls, logs.
- scripts/update_data_archive.sh: rebuilds zip and computes SHA256.

Done:
- Built and tested the zip (2.7 GB). Uploaded to Google Drive.
- FILE_ID and SHA256 set in config/data_archive.txt.
- Download tested end to end with ./scripts/get_data.sh --force.
- RAG retrieval verified: 3 results for "TCS revenue".

Still open:
- Test Docker build and run (Docker not installed on this machine).

## UI improvements (DONE 2027-01-01)

- Backend status page: daemon status with RSS MB, CPU%, uptime, last log line.
- News poller log paths fixed to logs/poll_*.log.
- Memory block: total/used/free/wired RAM.
- Manual news tagging UI with symbol tagging and feedback loop.
- Phone alerts mode with scoring guide and manual score editing.
- Page state persistence via localStorage (mode, query, date).
- Alert score normalization by symbol count.
- Digest posts excluded from alerts.

## News tag verification (NEW 2027-01-02)

Status: pending LLM verification.

In this session the following news rows were tagged:
- 68 rows auto-tagged by SymbolTagger (improved aliases).
- 465 telegram rows tagged by company-name substring match.
- 62 twitter rows tagged by company-name substring match.
- 1 trendlyne row tagged by company-name substring match.
- 4 rows tagged manually (MCLOUD, INA, JISLJALEQS, MAHABANK).
- ~669 rows cleared as having no stock mention.

These auto/bulk tags need LLM verification. Rows tagged by substring
match may be wrong when a company name appears in a generic context.

Pending list for verification:
- Query: SELECT table_name, post_id, symbols FROM news_tag_feedback
  WHERE source='bulk_auto' ORDER BY id;
- Manual tags already recorded in news_tag_feedback (source='manual').

Action: run the LLM tag daemon with --once and compare its output to
the stored symbols. Mismatches should be re-tagged via
scripts/record_news_tag.py.

## Phase F - Model tuning (DONE 2027-01-01)

Status: prompt fixes applied. Eval not run (Ollama busy).

Fixes applied to `market_analytics/tools/db_ask.py` (`SQL_SYSTEM`, `SUMMARY_SYSTEM`):
- Added a rule: valuation metrics from `value_metric_snapshots` must filter to the
  latest `snapshot_date` (fixes the "lowest PB ignores snapshot_date" issue).
- Added a "Column names" block listing exact columns for `value_metric_snapshots`,
  `value_financials`, `quarterly_results`, `daily_prices`, `concall_segments`,
  `concall_qa_labels`.
- `SUMMARY_SYSTEM`: added a "do not invent numbers" rule; kept the 2-4 sentence
  summary length.
- `_summarize`: now retries once on a failed or empty LLM response.

## Alert scoring (DONE 2027-01-01)

- Score divided by symbol count for multi-symbol posts.
- Digest posts (Five Interesting Stocks Today, etc.) treated as market-wrap.
  Tagged only from title (0 symbols). Skipped in alert build.
- Manual score editing: /api/alerts/score endpoint, alert_score_feedback table.
- Scoring guide in UI with edit/save/cancel buttons.
- Notifications only for today's alerts onwards. All existing alerts marked sent.
- Alert dedup now checks title+symbol (not day) to prevent re-creation.
