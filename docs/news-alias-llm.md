# News alias LLM script

File: `scripts/run_news_alias_llm.py`

## What it does

Uses the local LLM (Ollama qwen3:8b) to generate short names, brand names,
and abbreviations for each company in `nse_search_index`. Stores them in
the `aliases` column. The news tagger reads aliases, so this improves
tagging of short forms like "Paytm", "CG Power".

## Run

```bash
python3 -u scripts/run_news_alias_llm.py
```

Process only first N companies:

```bash
python3 -u scripts/run_news_alias_llm.py --limit 100
```

## Resumable

Rows whose aliases already contain more than the symbol are skipped.

## After running

Rebuild index (preserves aliases) and retag:

```bash
python3 -m market_analytics.tools.nse_search_index --rebuild
python3 -m market_analytics.tools.news_schema --retag
```

## Logs

`logs/news_alias_llm.log`
