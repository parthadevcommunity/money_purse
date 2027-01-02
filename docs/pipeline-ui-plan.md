# Pipeline UI Plan

Goal: show Growth, Value, and Momentum as pipelines under Backend status.
Each pipeline shows its stages. Daily refresh runs the sub-pipelines in stages.
Logs open on click.

## 1. Pipeline definitions

Add `config/pipelines.json`. Each entry lists stages (name, command, log file).

- Growth:
  1. Fetch inputs: `python3 -m market_analytics.yahoo_fundamentals --max-age-days 7`
  2. Rank: `python3 growth_ranking.py`
  3. Publish: `python3 -m market_analytics.publishing.publish_growth_ranks`
- Value:
  1. Promote snapshots: `python3 -m market_analytics.value.publish_value_snapshots --apply`
  2. Promote rows: `python3 -m market_analytics.value.promote_value_rows --apply`
  3. Publish: `python3 -m market_analytics.publishing.publish_value_ranks`
- Momentum:
  1. Build history: `python3 -m market_analytics.momentum.build_momentum_history`
  2. Publish trends: `python3 -m market_analytics.publishing.publish_stock_trends`
  3. Publish breakout: `python3 -m market_analytics.publishing.publish_breakout_stocks`

## 2. Backend API

- Add `/api/pipelines` returning pipeline names, stages, running state, last log line.
- Add `/api/pipeline/run?name=growth` to start a pipeline (runs stages in order, background).
- Add `/api/pipeline/log?name=growth&stage=2` returning tail of that stage log.
- Register pipeline stage logs in the existing `/api/log` map.

## 3. UI (web/nse_search.html, Backend status view)

- Add a "Pipelines" section below daemons.
- Each pipeline card: name, stage list with status dots, Run button, View log button.
- View log opens a modal/panel showing the selected stage log.

## 4. Daily refresh integration

- Modify `daily_refresh_publish.py` to call each pipeline's stages in order.
- Write per-stage logs to `logs/pipeline-<name>-<stage>.log`.
- Record stage status in `reports/run-status.json` so the UI can show progress.

## 5. Checks

- py_compile on changed Python files.
- Start the web app and open Backend status; confirm pipelines render.
- Run one pipeline end to end and confirm log shows.

## Open questions

- Should pipelines run automatically in daily refresh, or only on manual click?
- Confirm the exact Value and Momentum stage commands (some modules may need flags).
