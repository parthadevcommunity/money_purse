# Upstox Fundamentals Loader Commands

## Single symbol
```
export UPSTOX_ACCESS_TOKEN=your_token
python3 market_analytics/upstox_fundamentals_loader.py --symbol TITAN
```

## All symbols
```
export UPSTOX_ACCESS_TOKEN=your_token
python3 market_analytics/upstox_fundamentals_loader.py --all --out-dir upstox_fundamentals_raw
```

## Notes
- The script prints progress to stderr.
- It fetches income statement, balance sheet, and cash flow.
- Each response includes a "period" field showing the year.
- Upstox may return about 4 to 5 years of data.
```