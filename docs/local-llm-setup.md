# Local LLM setup (Ollama)

The ask path runs on a local Ollama model. It needs no API key and no cloud
account. After the one-time model pull it works offline.

This page lists every command and setting needed to make the local LLM work
on a new machine after `git clone`.

## What the local LLM does

| Tool | File | Use |
|---|---|---|
| `db_ask` | `market_analytics/tools/db_ask.py` | Writes one read-only SELECT for `nse_stock_prices.sqlite3`, runs it, then writes a short answer. |
| `concall_ai` | `market_analytics/tools/concall_ai.py` | Labels concall Q&A, extracts goals, topics and tone, writes `concall_summary`. |
| Web app | `market_analytics/tools/nse_search_app.py` | `/api/ask` and `/api/concall` on port 8790. |
| Eval | `scripts/eval_batch.py` | Runs `eval_500.jsonl` through the model. |

All of these call the Ollama HTTP API at `http://127.0.0.1:11434` with Python
standard library code (`urllib`). `concall_ai` also imports `requests`.

## What the machine needs

| Item | Value |
|---|---|
| Model | `qwen2.5-coder:7b` (4.7 GB on disk) |
| RAM to load it | about 6 GB. 8 GB minimum, 16 GB comfortable. |
| Free disk | about 5 GB for the model. Keep 10 GB free. |
| Ollama | version 0.40 or newer was tested (0.40.26) |
| Python | 3.9 or newer. 3.12 was tested. |

Do **not** pull `gpt-oss:120b` (65 GB). It cannot load in 16 GB RAM. macOS then
swaps to disk and the laptop gets stuck. This machine can run 7B and 8B models,
not 70B or 120B models.

## One-time setup on a new machine

```bash
git clone <repo> money_purse
cd money_purse
pip3 install -r requirements.txt          # concall_ai needs requests
./scripts/setup_local_llm.sh              # start server, pull model, test it
```

`setup_local_llm.sh` does these steps and stops at the first real error:

1. Finds `ollama` on `PATH`.
2. Starts the Ollama server if it does not answer.
3. Prints RAM and free disk. Warns when either is low.
4. Pulls the model when `ollama list` does not show it.
5. Sends one test prompt and checks the reply.

Then run the full check:

```bash
python3 scripts/verify_local_llm.py
```

Expected output on a good machine:

```text
PASS  server - http://127.0.0.1:11434 lists 1 model(s)
PASS  model pulled - qwen2.5-coder:7b
PASS  chat - model said 'OK'
PASS  ask simple question - SQL=SELECT COUNT(*) AS calls FROM concall_transcripts ... rows=1
PASS  ask which-stock question - SQL=SELECT symbol, rank, score FROM momentum_rank_history ...
RESULT: OK - 5 checks passed
```

If any check fails, the script prints `RESULT: FAILED` and exits 1.

### Install Ollama yourself

```bash
# macOS
brew install ollama
brew services start ollama

# Linux
curl -fsSL https://ollama.com/install.sh | sh
```

On macOS you can also let the setup script install it:
`./scripts/setup_local_llm.sh --install` (uses Homebrew).

## Commands

```bash
# check only, change nothing (exit 1 if something is missing)
./scripts/setup_local_llm.sh --check

# start server, pull model, test
./scripts/setup_local_llm.sh

# also build the tuned model from Modelfile.money_purse
./scripts/setup_local_llm.sh --build-analyst

# use a different model or host
./scripts/setup_local_llm.sh --model llama3.2:3b
./scripts/setup_local_llm.sh --host http://127.0.0.1:11435

# full check, including two real database questions
python3 scripts/verify_local_llm.py
python3 scripts/verify_local_llm.py --skip-db          # no model load, fast
python3 scripts/verify_local_llm.py --model llama3.2:3b

# use the model directly
ollama run qwen2.5-coder:7b
ollama list
ollama ps            # shows what is loaded in RAM
ollama rm <model>    # frees disk
```

## Settings

Two environment variables control every tool. Set them in your shell, or in
the `.env` file if your shell loads it.

| Variable | Default | Meaning |
|---|---|---|
| `OLLAMA_MODEL` | `qwen2.5-coder:7b` | Model name. Must be in `ollama list`. |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Server URL. Change it only if Ollama runs on another port or machine. |

```bash
export OLLAMA_MODEL=qwen2.5-coder:7b
export OLLAMA_HOST=http://127.0.0.1:11434
```

`db_ask`, `concall_ai`, `nse_search_app` and `scripts/eval_batch.py` read
these variables. A `--model` argument overrides `OLLAMA_MODEL` for one run.

## Run the ask tools

```bash
python3 -m market_analytics.tools.db_ask query --question "which stock is rank 1 in V2 momentum?"
python3 -m market_analytics.tools.db_ask query --question "highest PE stock?"
python3 -m market_analytics.tools.concall_ai ask --symbol TCS --quarter 2026-09-30 --question "what did they say about margins?"
python3 nse_search_app.py            # http://127.0.0.1:8790
```

The web app is installed as a launchd job with
`scripts/install_search_app_job.sh` (macOS only). That job starts the app
again after a crash. It does not start Ollama.

## The tuned model (optional)

`Modelfile.money_purse` holds a short SQL prompt with schema rules. Build it
when you want the rules in direct chat:

```bash
ollama pull qwen2.5-coder:7b
ollama create money-purse-analyst -f Modelfile.money_purse
ollama run money-purse-analyst
```

The base is `qwen2.5-coder:7b`. The build copies the weights, so it adds no
large new files. Build time is a few seconds.

`db_ask` does not need this model. It sends its own `SQL_SYSTEM` prompt on every
call, and that prompt replaces the Modelfile `SYSTEM` text. Use the tuned model
only for direct chat, or when a tool has no prompt of its own.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Connection refused` or `urlopen error` | Ollama server is not running | `ollama serve`, or `brew services start ollama` |
| `model "..." not found` | Model not pulled, or name has a typo | `ollama pull qwen2.5-coder:7b`, then `ollama list` |
| Answers take more than 60 s | Model too big for RAM, so macOS swaps | `ollama ps`; use a 3B or 7B model |
| Laptop freezes | Model larger than RAM | `ollama rm <model>`; do not pull 65 GB models |
| `The database returned N row(s), but the model did not summarise them.` | The model returned no usable text | Ask again, or use a bigger model |
| Answer says "no data" but SQL returned rows | Old code cut long cells | Pull the latest `main`; `db_ask` keeps `transcript_text` whole |
| `HTTP Error 404` from `/api/chat` | Model name not on the server | `ollama list`, then set `OLLAMA_MODEL` to a listed name |
| Port 11434 busy | Another program holds it | `OLLAMA_HOST=http://127.0.0.1:11435 ollama serve` and set `OLLAMA_HOST` for the tools too |

## Limits

- The model is small (7B). It sometimes picks a wrong column or misses a
  filter. Always read the SQL and the rows before you trust an answer.
- Answers are model output, not checked facts.
- `db_ask` is read-only and caps rows at 50.
- Model weights are never in git. Each machine pulls them once.

## What changed and why (history)

- `gpt-oss:120b` (65 GB) was deleted on 2026-12-29. It needs about 70 GB RAM.
- `llama3:latest` was deleted. The tuned model that used it was rebuilt on
  `qwen2.5-coder:7b`, then deleted on 2026-12-29 to save space.
- `qwen2.5-coder:7b` is now the default in all four files that call the model.
- `db_ask` retries once when a "which stock" question returns no `symbol`
  column (the SQL gate).
- `db_ask` keeps the words `pe` and `pb`, so PE and PB questions reach
  `value_metric_snapshots`.
- The ask prompt asks for `symbol` on "which stock" questions, orders by the
  asked metric, and treats rank 1 as the best rank.
