# Site Map and Feature Index

## GitHub Pages (docs/)

Deployed from `docs/` by `.github/workflows/pages.yml` on push to `main` when `docs/**` changes.

### Rank pages
- `index.html` — Momentum ranks (V2), day change, sector index, sector rank difference, breadth.
- `value.html` — Value ranks.
- `growth.html` — Growth ranks.
- `growth-value.html` — Growth + Value (50/50).
- `growth-momentum.html` — Growth + Momentum (75/25).
- `value-momentum.html` — Value + Momentum (50/50).
- `combined.html` — Combined (Growth 35% + Value 35% + Momentum 30%).
- `macro.html` — Nifty factor macro.

### Tools
- `graphs.html` — Graphs & history hub.
- `momentum-signals.html` — Buy/Sell/Hold signals by variant and year.
- `variant-calculation-guide.html` — How each variant is calculated.
- `stock-trend.html` — Stock trend analysis.
- `breakout.html` — Breakout stocks.
- `52-week-high.html` — 52-week highs.

### Graphs hub (graphs.html)
- Per-stock history: `stock-momentum.html`, `stock-value.html`, `stock-growth.html`, `stock-combined.html`.
- All-stocks views: `momentum-all-stocks.html`.
- Rank pages with sector history graphs: index, value, growth, combined, growth-value, growth-momentum, value-momentum.
- Signals, variants & guides: momentum-signals, variant-calculation-guide, stock-trend.
- Other: macro.

### Data files
- `docs/ranks/*.json` (740 dates), `docs/ranks-index.json`.
- `docs/growth-ranks/`, `docs/value-ranks/`, `docs/strategy-trades/`.
- `docs/sector-breadth.json`, `docs/swing-backtest.json`, `docs/data-manifest.json`.

## Local app (http://127.0.0.1:8790)

### Modes (`#mode` dropdown)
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

### Other UI features
- Date filter (per mode), "Tagged only" checkbox, score filter (pos/neg/zero).
- Rebuild index, manual tagging link, paper trade link.
- Ask AI panel: scopes Database, Concall RAG, Transcript. Shows sources with titles, snippets, URLs.
- Ask feedback loop status: `/ask-loop`.
- Backend status: DB size, table rows, momentum history, alert log, last refresh, backtest, daemon controls, log viewer, LLM RAM, "Run refresh now", "Run backtest now".
- Phone alerts mode: alerts with emoji, symbol, score, source, time, summary, link.
- Symbol brief: price, ranks/scores, news, concalls.
- Bulk tagging and manual tagging page (`/manual-tag.html`).
- Paper trading page (`/paper-trade`): multi-account, historical dates, autocomplete, LLM scenario runner, live price via Yahoo.

### Key endpoints
- `/api/context?symbol=...` — symbol brief.
- `/api/news`, `/api/twitter`, `/api/telegram`, `/api/all-news` — news (support `symbol`, `tagged`, `date`).
- `/api/exchange/dates`, `/api/news/dates`, etc. — date lists.
- `/api/ask` — ask AI (scopes db, rag, transcript).
- `/api/system`, `/api/backtest`, `/api/backtest/run`, `/api/refresh/run` — backend.
- `/api/alerts` — phone alerts.
- `/api/daemon/start`, `/api/daemon/stop`, `/api/daemon/workers`, `/api/daemon/rag-workers` — daemon control.
- `/api/ask-loop` — ask feedback loop status.

## Daemon start/stop quick reference

### Launchd (macOS)
- Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<plist>`
- Stop: `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/<plist>`
- List: `launchctl list | grep moneypurse`

### Manual daemons
- Run: `python3 -u scripts/<script>.py >> logs/<name>.log 2>&1 &`
- Stop: `pkill -f <script>.py`
- Or use the Start/Stop buttons on the Backend status page.

### Ollama
- Start: `ollama serve` (or `brew services start ollama`)
- Stop: `pkill -f "ollama serve"` (or `brew services stop ollama`)

### Web app
- Start: `python3 nse_search_app.py`
- Stop: `pkill -f nse_search_app.py`

### Check processes
- `ps aux | grep -E "news_poller|nse_search_app|ollama|run_concall" | grep -v grep`
- `launchctl list | grep moneypurse`
- Logs: `tail -f logs/<name>.log`
- App UI: Backend status page and `/ask-loop`.
EOF