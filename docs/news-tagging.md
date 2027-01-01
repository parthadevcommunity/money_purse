# News tagging script

File: `scripts/run_news_tag_all.py`

## What it does

1. Rebuilds the NSE search index (`nse_search_index`).
2. Retags rows with no symbols in `trendlyne_news`, `twitter_news`,
   `telegram_news` (and `exchange_announcements`).
3. Prints untagged counts before and after.

## Run

```bash
python3 -u scripts/run_news_tag_all.py
```

Skip index rebuild:

```bash
python3 -u scripts/run_news_tag_all.py --skip-index
```

## Logs

`logs/news_tag_all.log`

## If many rows stay untagged

1. Inspect sample untagged rows:
   ```sql
   SELECT post_id, title, text FROM telegram_news
   WHERE symbols IS NULL OR trim(symbols)='' LIMIT 20;
   ```
2. Add manual terms to `SymbolTagger.manual_terms` in
   `market_analytics/tools/news_schema.py`.
3. Re-run the script.

## Tests

```bash
python3 -m unittest tests.test_news_tags tests.test_news_sort
```
