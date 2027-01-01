# CLAUDE.md

This file guides Claude Code in this repository.
The agent rules are in `AGENTS.md`:

@AGENTS.md

## Project

Money Purse is a research tool for NSE stocks. It has:

- Momentum, Growth, and Value rankings.
- News capture and alerts.
- Concall (earnings call) transcripts, parsing, and search.
- A local web app with a question box that uses Ollama.
- A static site in `docs/` on GitHub Pages.

## Commands

Run all commands from the repository root.

```bash
# Setup
./scripts/setup_all.sh               # packages, Ollama, models
./scripts/get_data.sh                # downloads the database archive
python3 scripts/verify_local_llm.py  # checks the local model

# Tests use unittest
python3 -m unittest discover -s tests
python3 -m unittest tests.test_news_tags
python3 -m py_compile <file>

# Web app at http://127.0.0.1:8790
python3 nse_search_app.py

# Read a stock
python3 research.py TCS
python3 -m market_analytics.tools.db_ask query --question "..."  # logs to the database

# Rankings: each command writes to the database
python3 new_code_transcipt_load_only.py                 # Momentum, uses the network
python3 -m market_analytics.growth.growth_ranking       # Growth, cached data only
python3 -m market_analytics.value.population_pipeline --step all  # Value preview
```

## Commands with external effects

Ask the user before you run one of these commands.

| Command | Effect |
|---|---|
| `scripts/publish_ranks.sh` | Commits `docs/` and pushes to `main`. |
| `python3 daily_refresh_publish.py` | Refreshes data, then runs `publish_ranks.sh`. |
| `news_alerts` with `--deliver`, `--ntfy`, or `--telegram` | Sends alerts to a log or a phone. |
| `scripts/install_*.sh` | Installs macOS LaunchAgents. |
| `momentum_bot send` | Places MegaBull paper orders. |

`python3 daily_refresh_publish.py --check-only` is a safe preview.

## Architecture

The code is in `market_analytics/`:

| Package | Content |
|---|---|
| `momentum/` | Price scanner, backtests, strategy variants, dashboards |
| `growth/` | Growth ranking and NSE gap audit |
| `value/` | Filing import, normalization, Value ranking, promotion |
| `publishing/` | JSON exporters for `docs/` |
| `scheduling/` | Daily refresh |
| `macro/` | Nifty factor and macro data |
| `tools/` | Web app, news, concalls, Ollama tools |
| `bot/` | Momentum paper trading bot for MegaBull |

The root `*.py` files are launchers. Edit the module in `market_analytics/`.
`build_stock_history.py` and `hourly_news.py` contain their own logic.

Data flow:

1. Collectors and scanners write to `nse_stock_prices.sqlite3`.
2. The web app and the Ollama tools read that database.
3. Exporters write JSON to `docs/`.
4. A push to `main` that changes `docs/` deploys the site.

The web pages for the local app are in `web/`.
`docs/llm-data-guide.md` maps a question to a table, endpoint, or command.
Change it when you add or change a data source.

## Data rules

- The database is not in Git. A fresh clone does not have it.
- News pollers and the web app can write while you work. Expect database locks.
- Backtests must use only data that existed on the trade date.
- Value data stays in review staging until a promotion step accepts it.
- Keep Momentum, Growth, and Value tables separate.
- Save a concall quote only when it matches the source text.

## Public content

GitHub Pages publishes the full `docs/` folder.
This includes the Markdown notes and `docs/conversation-log.md`.
Do not put secrets or private data in `docs/`.

## Local LLM

- `OLLAMA_MODEL` sets the model. The default is `qwen3:8b`.
- `OLLAMA_HOST` sets the server. The default is `http://127.0.0.1:11434`.
- `docs/local-llm-setup.md` gives the setup and fixes.
