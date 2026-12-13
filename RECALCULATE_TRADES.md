# Recalculate All Trades and Win Percentages

## Rule
Never use current-year growth data for older-year trades. A stock is eligible only when growth data is available on or before the trade date. If data is missing, start from the first date it is available. Do not fake or backfill older data.

## Steps
1. Run the point-in-time backtest for all variants:
   ```
   python3 market_analytics/momentum/run_all_variants.py
   ```
   This writes one JSON file per variant in `docs/strategy-trades/`.
2. Sort check: trade lists are sorted by entry date by the runner.
3. Regenerate the variant guide:
   ```
   python3 /tmp/gen_variants_html.py
   ```
   (Or update the generator path if it is moved into the repo.)
4. Win rates are read from the trade files. Do not hardcode them.
   `generate_variant_signals.py` uses `pit_win_stats()` and hides the rate
   when a variant has fewer than 20 closed trades.
5. Regenerate variant indexes if needed.
6. Commit and push.

## Notes
- The backtest tests every stock. It does not pre-screen with the current growth snapshot.
- PIT growth rule: use the last full financial year before each trade date. ROE at least 15, EPS growth at least 10%, revenue growth at least 15%. FII must not fall when data is available. Price must be above SMA200 and 6-month momentum must be at least 10%.
- Win rate = winning trades / taken trades * 100. A trade is a win when its return is above zero. A rate is shown only when there are at least 20 trades.
