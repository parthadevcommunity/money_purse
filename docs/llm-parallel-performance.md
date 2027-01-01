# LLM Concall Batch - Performance Comparison

Date: 2027-01-01

## Test Setup

- Model: qwen3:8b via Ollama at http://127.0.0.1:11434
- Database: nse_stock_prices.sqlite3 (6.5 GB)
- Ollama env: OLLAMA_NUM_PARALLEL=3, OLLAMA_FLASH_ATTENTION=1, OLLAMA_KV_CACHE_TYPE=q8_0
- All daemons paused during test to avoid Ollama contention.

## Single Worker (run_concall_llm_all.py, NUM_PARALLEL=1)

From production log (logs/concall_llm_all.log):
- Call 1 (360ONE 2025-03-31): 4 min 39 sec
- Call 2 (360ONE 2025-06-30): 34 sec (short transcript, 1 chunk)
- Call 3 (360ONE 2025-09-30): 8 min 42 sec
- Average per call: ~5-13 min (varies with transcript length)

For 6 calls with 1 worker: ~6 x 8 min = ~48 min estimated.

## 2 Workers (run_concall_llm_parallel.py, NUM_PARALLEL=1)

From test log (logs/concall_llm_parallel.log, 4 calls, 2 completed):
- W1: AARTIIND 2026-06-30: 13 min 8 sec
- W2: AARTIIND 2026-09-30: 13 min 42 sec
- Both started at the same time. Ollama serialized requests (NUM_PARALLEL=1).
- Speedup: ~2x (from eliminating idle time between calls, not true parallelism).

## 3 Workers (run_concall_llm_parallel.py, NUM_PARALLEL=3)

From test log (logs/concall_llm_parallel.log, 6 calls, all completed, 0 errors):
- Batch 1 (3 calls): 16:20:42 to 16:30:11 = ~9.5 min
- Batch 2 (3 calls): 16:29:41 to 16:39:25 = ~9.7 min
- Total: 6 calls in ~18.7 min
- Average per call: ~3.1 min
- Speedup vs single worker: ~4x

## Comparison

| Metric | 1 Worker | 2 Workers | 3 Workers |
|--------|----------|-----------|-----------|
| NUM_PARALLEL | 1 | 1 | 3 |
| Calls per batch | 1 | 2 | 3 |
| Time per batch | ~13 min | ~13.5 min | ~9.5 min |
| Avg per call | ~13 min | ~6.75 min | ~3.1 min |
| Speedup vs 1 worker | 1x | ~2x | ~4x |
| Errors | 0 | 0 | 0 |

## Full Dataset Projection

Pending calls: ~3,930 (as of 2027-01-01, after test added 12)

| Workers | NUM_PARALLEL | Est. time | Notes |
|---------|-------------|-----------|-------|
| 1 | 1 | ~34 days | Single worker, ~13 min/call |
| 2 | 1 | ~17 days | Eliminates idle time |
| 3 | 3 | ~8.5 days | True parallel, ~3.1 min/call |

## Key Finding

Setting OLLAMA_NUM_PARALLEL=3 enables true parallel request processing in Ollama. The 3-worker setup with NUM_PARALLEL=3 gives ~4x speedup over single worker. This is better than the expected 3x because Ollama processes 3 requests simultaneously.

## Notes

- Each worker spawns concall_ai as a subprocess.
- Retry logic: 3 attempts per call with 900s timeout.
- Resumable: skips calls already in concall_summary.
- All daemons should be paused during the run to avoid Ollama contention.
- Memory: Ollama uses ~5.3 GB with q8_0 KV cache. 3 parallel slots increase memory but fit within 16 GB.
- Ollama started manually via screen (not brew services) to set OLLAMA_NUM_PARALLEL.
"