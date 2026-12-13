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
4. Update published win rates in `market_analytics/momentum/generate_variant_signals.py` from the new trade files.
5. Regenerate variant indexes if needed.
6. Commit and push.

## Notes
- Trades start from the first date growth data is available (about 2025-01-09 with current data).
- Win rate = winning trades / taken trades * 100. A trade is a win when its return is above zero.
