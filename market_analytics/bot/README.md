# Momentum paper trading bot

## What this is

The bot picks 10 strong NSE stocks and tracks them as paper trades.
It uses the ranks that this repository already calculates.
It can place the orders on [MegaBull](https://megabull.in), which uses virtual money only.

It is a research tool. It is not investment advice.

## How the parts fit

1. The scanner downloads prices and ranks all stocks.
2. The ranks and prices go to `nse_stock_prices.sqlite3`.
3. The bot reads that database and decides what to buy and sell.
4. The bot records the trades in a local ledger in `data/bot/`.

## How to run it

Run all commands from the repository root. You need Python 3.11 or newer.

### First setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./scripts/get_data.sh    # downloads about 3 GB, unpacks to about 9 GB
```

The bot itself uses only the standard library. The scanner needs the packages.

### Each week

```bash
python3 new_code_transcipt_load_only.py                # 1. update prices and ranks
python3 -m market_analytics.bot.momentum_bot preview   # 2. read the orders
python3 -m market_analytics.bot.momentum_bot paper     # 3. record them
```

The scanner uses the network. It also changes files in `docs/`.
Do not commit those files with bot changes.

### Modes

| Mode | Orders | Writes |
|---|---|---|
| `preview` | Prints them | Nothing |
| `paper` | Fills them at the last close, with costs | `data/bot/paper.json` |
| `send` | Sends them to MegaBull | `data/bot/megabull.json` |

Options:

- `--capital 500000` sets the start capital. It applies only to a new ledger.
- `--rebalance` runs the monthly rebalance now.

### MegaBull setup

1. Create an account and an API key on `trade.megabull.in`.
2. Add `MEGABULL_API_KEY=your-key` to the `.env` file. Never commit this file.
3. Run `send` on a weekday while the market is open.

The key expires after one month.

## The rules

### Buy

1. Sort stocks by V2 score, then by 1, 3 and 6 month price gain.
2. Use only the top 20%.
3. The price must be above its 50-day average.
4. The stock must have no `worst` news alert in the last 5 days.
5. The median traded value must be at least ₹5 crore a day.
6. Buy from the top until the bot holds 10 stocks.
7. Each buy uses one tenth of the current total value.

### Sell

- Each run: sell if the close is 20% or more below the highest close since the buy.
- Last week of a month: also sell if the stock is not in the top 40%.

### Safety

- The bot stops if the ranks are more than 5 days old.
- The bot stops if fewer than 1,000 stocks have a rank.
- It does not buy a stock with a one-day price change above 35%.
- A held stock with such a change gets a `REVIEW` line. The bot does not sell it.

## What to do when

| Message or event | Action |
|---|---|
| `Ranks are N days old` | Run the scanner. |
| `Only N ranked stocks` | Run the scanner again until it finishes. |
| `REVIEW SYMBOL` | Check for a share split or bad data. Then edit the ledger. |
| `REJECTED` | Read the reason. Run the bot again while the market is open. |
| `Unconfirmed order` | Check the order on MegaBull. Fix the ledger. Set `unconfirmed` to `null`. |
| Monthly run fell on a holiday | Run on the next open day with `--rebalance`. |

## Backtest results

The test used ₹5L, 2024 to 2026, after charges, price slip and capital gains tax.

| Measure | Result |
|---|---|
| Return per year | 8.9% |
| Largest fall from a peak | 17% |
| Winning trades | 49% |
| Average result per trade | +5.8% |

Do not expect these results in real trading:

- The test covers only three years.
- The old ranks use the stocks in today's data.
- The test removed stocks with large one-day price changes.
- The rules were chosen after the first results.
- The middle trade lost money. A few large winners made the profit.
- The test scripts are not in this repository.

## Not yet checked

- No order has reached MegaBull.
- The MegaBull symbol format is unknown.
- It is unknown if MegaBull accepts a `price` of 0 for a market order.
- The bot does not read MegaBull holdings. It uses its own ledger.

Start with `paper` mode. Before you use `send`, test one order of one share.

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_momentum_bot.py'
```
