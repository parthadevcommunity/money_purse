# Growth-Reversal Strategy Variants

## Strategy family
Universe: growth screen (market cap ≥ 5000 Cr, ROE ≥ 15, EPS growth ≥ 10, revenue growth ≥ 15, plus price above 200-day SMA and 6-month momentum ≥ 10%).

Entry: `RSI(14) < 45` AND `range_pos (20-day) < 30` AND `10-day momentum < 0`.

Overbought exit: `RSI(14) > 50` AND `range_pos > 55` AND `5-day momentum > 0`.

## Variants

| Variant | File | Listing gate | Min hold | Max hold | Early exit | Trades | Win rate | Avg return | Avg hold (days) | Worst trade |
|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|
| Base (20-day stop) | `backtest_growth_reversal.py` | No | No | 20 days | Overbought signal | 6,235 | 67.2% | 1.50% | 12.6 | -63.37% |
| No time stop | `backtest_no_time_stop.py` | No | No | None | Overbought signal | 4,942 | 71.1% | 1.90% | 16.9 | -87.01% |
| Hold min year | `backtest_hold_min_year.py` | No | 252 days | None | Overbought signal after min hold | 850 | 74.6% | 49.04% | 245.1 | -93.73% |
| Dynamic universe (20-day stop) | `backtest_dynamic_universe.py` | 252 days | No | 20 days | Overbought signal | 672 | 69.5% | 1.29% | ~12-17 | -47.13% |
| Dynamic universe (no time stop) | `backtest_dynamic_universe_no_time_stop.py` | 252 days | No | None | Overbought signal | 550 | 71.1% | 1.46% | 15.6 | -52.08% |
| Dynamic universe (1y min / 3y max / trend reversal) | `backtest_dynamic_universe_min1y_max3y_trendrev.py` | 252 days | 252 days | 756 days | Close below 200-day SMA anytime | 1,728 | 48.7% | 1.73% | 8.7 | -21.59% |
| Dynamic universe (1y min / 3y max / NO early exit) | `backtest_dynamic_universe_min1y_max3y.py` | 252 days | 252 days | 756 days | None (overbought signal or 3y stop) | 98 | 77.6% | 37.93% | 247.1 | -44.85% |

## Notes
- `Hold min year` has the highest win rate and average return, but only 850 trades and very long holds (~245 days), making it the riskiest.
- `Dynamic universe (no time stop)` is a balanced variant with 71.1% win rate and 1.46% average return.
- The `1y min / 3y max / trend reversal` variant exits early when price falls below its 200-day SMA; in this backtest it produced many short holds and a 48.7% win rate.
- Removing the early trend-reversal exit (`1y min / 3y max / NO early exit`) raised the win rate to 77.6% and average return to 37.93%, confirming that the immediate exit was too aggressive and cut winners short.
## Experiment log (all attempts)

| Experiment | Params | Trades | Win rate | Avg return | Avg hold | Worst | Result |
|---|---|---:|---:|---:|---:|---:|---|
| exp_min126_max378 | min hold 126d, max 378d | 168 | 70.8% | 18.60% | 128.1 | -43.30% | More trades than 1y min, lower win |
| exp_min180_max540 | min hold 180d, max 540d | 130 | 76.2% | 28.49% | 181.2 | -43.60% | Good middle ground |
| exp_min252_nostop | min hold 252d, no max | 98 | 77.6% | 37.93% | 247.1 | -44.85% | Best long-hold baseline |
| exp_strict_entry | RSI<40, range_pos<20 | 91 | 76.9% | 33.79% | 245.5 | -34.24% | Slightly lower win, better worst |
| exp_require_ema50 | entry above EMA50 | 59 | 81.4% | 37.24% | 237.6 | -44.85% | Highest win so far, fewer trades |
| exp_stoploss20 | stop loss -20% | 118 | 72.9% | 37.98% | 209.5 | -37.42% | Lower win, better downside |
| exp_ema50_strict | EMA50 + strict entry | 3 | 66.7% | 28.62% | 269.7 | -14.66% | Too few trades; failed |
| exp_ema50_stoploss20 | EMA50 + stop loss -20 | 62 | 69.4% | 33.00% | 203.7 | -28.73% | Lower win than EMA50 alone |
| exp_min180_ema50 | min hold 180d + EMA50 | 69 | 78.3% | 32.89% | 173.3 | -43.60% | Good, but below 252d EMA50 |
| exp_mombad20 | early exit on 5d momentum < -20 | 113 | 73.5% | 37.26% | 217.1 | -42.06% | Early exit reduced win vs no early exit |

## Conclusions
- The biggest win-rate gains came from longer minimum holds and requiring price above EMA50 at entry.
- The best win rate was `exp_require_ema50` at 81.4%, but with only 59 trades.
- Combining strict entry with EMA50 produced too few trades (3) and is not usable.
- Stop losses improved worst-case drawdown but reduced win rate.
- Early trend/momentum exits generally hurt win rate by cutting winners short.
- For a balance of win rate and sample size, `exp_min180_max540` (76.2% win, 130 trades) or `exp_min252_nostop` (77.6% win, 98 trades) are the most practical candidates.

## Further experiment log (EMA50 entry)

| Experiment | Params | Trades | Win rate | Avg return | Avg hold | Worst | Result |
|---|---|---:|---:|---:|---:|---:|---|
| exp_ema50_min378 | min hold 378d | 46 | 84.8% | 60.79% | 337.3 | -48.72% | Better than 252d |
| exp_ema50_min504 | min hold 504d | 41 | 90.2% | 77.38% | 433.6 | -55.50% | Strong improvement |
| exp_ema50_min504_max1095 | min 504d, max 1095d | 41 | 90.2% | 77.38% | 433.6 | -55.50% | Same as no max change |
| exp_ema50_min630_max1095 | min 630d, max 1095d | 38 | 89.5% | 84.43% | 514.9 | -43.26% | Slight win dip, higher avg |
| exp_ema50_min756_max1095 | min 756d, max 1095d | 31 | 96.8% | 128.58% | 678.7 | -12.89% | Best win rate so far |
| exp_ema50_min756_nostop | min 756d, no max | 31 | 96.8% | 128.58% | 678.7 | -12.89% | Same; data ends first |
| exp_ema50_strict2 | EMA50 + RSI<40/range<20 | 3 | 66.7% | 28.62% | 269.7 | -14.66% | Too few trades; failed |
| exp_ema50_ema20 | EMA20 > EMA50 filter | 59 | 81.4% | 37.24% | 237.6 | -44.85% | No improvement over EMA50 alone |
| exp_ema50_exit60 | exit RSI>60 | 59 | 79.7% | 39.28% | 244.5 | -39.01% | Lower win, better worst |
| exp_ema50_entry_sma200 | entry above SMA200 | 58 | 81.0% | 37.39% | 237.2 | -44.85% | No meaningful change |
