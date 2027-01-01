# News LLM tag daemon

File: `scripts/run_news_llm_tag_daemon.py`

## What it does

Continuously tags untagged news rows using the local LLM (Ollama). For each
untagged row in trendlyne_news, twitter_news, and telegram_news, it asks the
LLM for NSE symbols. Rows the LLM cannot tag are NOT marked `NONE`. They stay untagged and
are flagged (`manual_tag_pending=1`) for manual tagging. The daemon does
not retry flagged rows. New rows arriving later are still tagged.

Manual tags are recorded with `scripts/record_news_tag.py`. They update the
row's `symbols`, clear `manual_tag_pending`, and are stored in the
`news_tag_feedback` table. The daemon reads recent feedback and feeds it to
the LLM as few-shot examples, so manual corrections improve later tagging.

## Run as daemon

```bash
nohup python3 -u scripts/run_news_llm_tag_daemon.py > /tmp/scratchpad/daemon_stdout.log 2>&1 &
```

Run one pass only:

```bash
python3 -u scripts/run_news_llm_tag_daemon.py --once
```

## Logs

`logs/news_llm_tag_daemon.log`

## Notes

- Runs alongside the alias generator (`run_news_alias_llm.py`); both use
  Ollama, so throughput is shared.
- Flagged rows (`manual_tag_pending=1`) are skipped by the daemon and by
  `retag_untagged`. Tag them manually with `scripts/record_news_tag.py`.
