"""Build older V2 momentum snapshots from daily prices.

The saved history starts on 2026-08-12. This script rebuilds earlier
snapshot dates with the same scoring rules that
``recalculate_v2_history.py`` uses, so a backtest can run over a longer
window.

Two passes keep memory small:

1. Score every symbol for every target date into a staging table.
2. Rank each date from the staging table and insert into
   ``momentum_rank_history``.

A symbol is scored only when it has at least 252 trading days of prices
before the date, which the 52 week high needs.

    python3 -m market_analytics.momentum.build_momentum_history --dry-run
    python3 -m market_analytics.momentum.build_momentum_history \
        --start 2024-01-01 --end 2026-08-11
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
IST = ZoneInfo("Asia/Kolkata")

WEIGHTS = {
    "V2_Close_Above_EMA50": 10,
    "V2_Close_Above_EMA20": 10,
    "V2_EMA20_Above_EMA50": 20,
    "V2_Within_20Pct_Of_52W_High": 30,
    "V2_ATR14_Below_3Pct": 10,
    "V2_CCI20_Rising": 10,
    "V2_Volume_Above_20D_Avg": 5,
    "V2_Avg_Volume_2D_Above_5D": 5,
}
STAGING = "momentum_score_staging"


def _indicators(prices: pd.DataFrame) -> pd.DataFrame:
    close = pd.to_numeric(prices["close"], errors="coerce")
    high = pd.to_numeric(prices["high"], errors="coerce")
    low = pd.to_numeric(prices["low"], errors="coerce")
    volume = pd.to_numeric(prices["volume"], errors="coerce")
    frame = prices[["trade_date"]].copy()
    frame["close"] = close
    frame["ema20"] = close.ewm(span=20, adjust=False).mean()
    frame["ema50"] = close.ewm(span=50, adjust=False).mean()
    frame["sma20"] = close.rolling(20).mean()
    frame["sma50"] = close.rolling(50).mean()
    frame["sma200"] = close.rolling(200).mean()
    previous = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - previous).abs(), (low - previous).abs()], axis=1
    ).max(axis=1)
    frame["atr14_pct"] = true_range.rolling(14).mean() / close * 100
    typical = (high + low + close) / 3
    typical_mean = typical.rolling(20).mean()
    mean_deviation = typical.rolling(20).apply(
        lambda values: np.mean(np.abs(values - np.mean(values))), raw=True
    )
    frame["cci"] = (typical - typical_mean) / (0.015 * mean_deviation)
    frame["cci_slope"] = frame["cci"].rolling(20, min_periods=2).apply(
        lambda values: np.polyfit(np.arange(len(values)), values, 1)[0], raw=True
    )
    frame["volume"] = volume
    frame["avg_volume20"] = volume.rolling(20, min_periods=1).mean()
    frame["avg_volume2"] = volume.rolling(2, min_periods=1).mean()
    frame["avg_volume5"] = volume.rolling(5, min_periods=1).mean()
    frame["high52"] = high.rolling(252, min_periods=252).max()

    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    frame["rsi14"] = 100 - (100 / (1 + rs))
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    frame["macd"] = ema12 - ema26
    frame["macd_signal"] = frame["macd"].ewm(span=9, adjust=False).mean()

    for label, lookback in (("1M", 21), ("3M", 63), ("6M", 126)):
        frame[f"ret_{label}"] = (close / close.shift(lookback) - 1) * 100
    return frame


def _score_rows(symbol: str, window: pd.DataFrame) -> list[tuple]:
    """Score every row of ``window`` with the saved V2 rules."""
    close = window["close"].to_numpy()
    high52 = window["high52"].to_numpy()
    pct_below = np.where(high52 > 0, (high52 - close) / high52 * 100, np.nan)

    checks = {
        "V2_Close_Above_EMA50": (close > window["ema50"].to_numpy()),
        "V2_Close_Above_EMA20": (close > window["ema20"].to_numpy()),
        "V2_EMA20_Above_EMA50": (
            window["ema20"].to_numpy() > window["ema50"].to_numpy()
        ),
        "V2_Within_20Pct_Of_52W_High": (
            np.isfinite(pct_below) & (pct_below >= 0) & (pct_below <= 20)
        ),
        "V2_ATR14_Below_3Pct": (window["atr14_pct"].to_numpy() < 3),
        "V2_CCI20_Rising": (window["cci_slope"].to_numpy() > 0),
        "V2_Volume_Above_20D_Avg": (
            window["volume"].to_numpy() > window["avg_volume20"].to_numpy()
        ),
        "V2_Avg_Volume_2D_Above_5D": (
            window["avg_volume2"].to_numpy() > window["avg_volume5"].to_numpy()
        ),
    }
    checks = {name: np.nan_to_num(values, nan=0).astype(bool) for name, values in checks.items()}
    score = np.zeros(len(window))
    for name, values in checks.items():
        score += WEIGHTS[name] * values

    # Status rule copied from the momentum pipeline.
    bullish_trend = np.nan_to_num(
        window["sma50"].to_numpy() > window["sma200"].to_numpy(), nan=0
    ).astype(bool)
    positive_rsi = window["rsi14"].to_numpy() > 50
    positive_macd = window["macd"].to_numpy() > window["macd_signal"].to_numpy()
    above_sma50 = window["close"].to_numpy() > window["sma50"].to_numpy()
    positive_macd = np.nan_to_num(positive_macd, nan=0).astype(bool)
    positive_rsi = np.nan_to_num(positive_rsi, nan=0).astype(bool)
    above_sma50 = np.nan_to_num(above_sma50, nan=0).astype(bool)
    status = np.select(
        [
            bullish_trend & positive_rsi & positive_macd & checks["V2_Volume_Above_20D_Avg"],
            above_sma50 & positive_rsi & positive_macd,
        ],
        ["Strong Bullish", "Moderate Bullish"],
        default="Weak / Mixed",
    )

    def rounded(values):
        return [round(float(v), 2) if pd.notna(v) else None for v in values]

    dates = window["trade_date"].tolist()
    closes = rounded(close)
    sma20 = rounded(window["sma20"])
    sma50 = rounded(window["sma50"])
    sma200 = rounded(window["sma200"])
    rsi = rounded(window["rsi14"])
    macd = rounded(window["macd"])
    macd_signal = rounded(window["macd_signal"])
    volume = window["volume"].to_numpy()
    avg_volume20 = window["avg_volume20"].to_numpy()
    volume_ratio = [
        round(float(v / a), 2) if pd.notna(a) and a else None
        for v, a in zip(volume, avg_volume20)
    ]
    ret1 = rounded(window["ret_1M"])
    ret3 = rounded(window["ret_3M"])
    ret6 = rounded(window["ret_6M"])
    below = rounded(pct_below)
    atr = rounded(window["atr14_pct"])
    slope = rounded(window["cci_slope"])

    rows = []
    for i in range(len(dates)):
        metrics = {
            "Stock": symbol,
            "Date": dates[i],
            "Close": closes[i],
            "SMA_20": sma20[i],
            "SMA_50": sma50[i],
            "SMA_200": sma200[i],
            "RSI_14": rsi[i],
            "MACD": macd[i],
            "MACD_Signal": macd_signal[i],
            "Volume_Ratio": volume_ratio[i],
            "Return_1M_%": ret1[i],
            "Return_3M_%": ret3[i],
            "Return_6M_%": ret6[i],
            "Bullish_Trend": str(bool(bullish_trend[i])),
            "Volume_Confirmation": str(bool(checks["V2_Volume_Above_20D_Avg"][i])),
            "Momentum_Status": str(status[i]),
            "Momentum_V2_Score_%": str(int(score[i])),
            "V2_Pct_Below_52W_High": below[i],
            "V2_ATR14_%": atr[i],
            "V2_CCI20_Slope": slope[i],
            "source": "build_momentum_history",
        }
        metrics.update({name: str(bool(values[i])) for name, values in checks.items()})
        rows.append(
            (
                dates[i],
                symbol,
                closes[i],
                float(score[i]),
                str(status[i]),
                json.dumps(metrics, allow_nan=False),
            )
        )
    return rows


def _pass_one(
    db: sqlite3.Connection, start: str, end: str, model: str
) -> tuple[int, int, list[str]]:
    symbols = [
        row[0]
        for row in db.execute("SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol")
    ]
    db.execute(
        f"""CREATE TABLE IF NOT EXISTS {STAGING} (
            snapshot_date TEXT NOT NULL,
            symbol TEXT NOT NULL,
            close REAL,
            score REAL,
            status TEXT,
            metrics_json TEXT,
            PRIMARY KEY (snapshot_date, symbol)
        )"""
    )
    db.commit()

    done = {
        row[0]
        for row in db.execute(f"SELECT DISTINCT symbol FROM {STAGING}")
    }
    if done:
        print(f"  resuming: {len(done)} symbols already staged", flush=True)
    scored = 0
    skipped = 0
    for index, symbol in enumerate(symbols, start=1):
        if symbol in done:
            continue
        prices = pd.read_sql_query(
            "SELECT trade_date, high, low, close, volume FROM daily_prices "
            "WHERE symbol=? ORDER BY trade_date",
            db,
            params=(symbol,),
        )
        if len(prices) < 260:
            skipped += 1
            continue
        frame = _indicators(prices)
        mask = (frame["trade_date"] >= start) & (frame["trade_date"] <= end)
        window = frame.loc[mask]
        window = window[window.index >= 252]
        window = window[window["close"] > 0]
        if window.empty:
            skipped += 1
            continue
        rows = _score_rows(symbol, window)
        if rows:
            db.executemany(
                f"INSERT OR REPLACE INTO {STAGING}"
                "(snapshot_date, symbol, close, score, status, metrics_json) "
                "VALUES(?,?,?,?,?,?)",
                rows,
            )
            db.commit()
            scored += len(rows)
        if index % 200 == 0:
            print(f"  scored {index}/{len(symbols)} symbols, {scored} rows", flush=True)
    return scored, skipped, symbols


def _pass_two(db: sqlite3.Connection, model: str) -> int:
    total = db.execute(f"SELECT COUNT(*) FROM {STAGING}").fetchone()[0]
    db.execute(
        "INSERT OR REPLACE INTO momentum_rank_history("
        "snapshot_date, data_date, model, symbol, rank, score, "
        "momentum_status, close, metrics_json) "
        "SELECT snapshot_date, snapshot_date, ?, symbol, "
        "ROW_NUMBER() OVER (PARTITION BY snapshot_date "
        "ORDER BY score DESC, symbol ASC), "
        "score, status, close, metrics_json FROM " + STAGING,
        (model,),
    )
    db.commit()
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--start", default="2024-01-01")
    parser.add_argument("--end", default="2026-08-11")
    parser.add_argument("--model", default="V2")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan only")
    args = parser.parse_args()

    db = sqlite3.connect(args.database, timeout=180)
    try:
        existing = db.execute(
            "SELECT MIN(snapshot_date), MAX(snapshot_date), COUNT(DISTINCT snapshot_date) "
            "FROM momentum_rank_history WHERE model=?",
            (args.model,),
        ).fetchone()
        target_days = db.execute(
            "SELECT COUNT(DISTINCT trade_date) FROM daily_prices "
            "WHERE trade_date>=? AND trade_date<=?",
            (args.start, args.end),
        ).fetchone()[0]
        symbols = db.execute("SELECT COUNT(DISTINCT symbol) FROM daily_prices").fetchone()[0]
        print(
            f"Existing {args.model} history: {existing[0]} to {existing[1]} "
            f"({existing[2]} snapshots)"
        )
        print(
            f"Plan: {target_days} trading days from {args.start} to {args.end}, "
            f"up to {symbols} symbols"
        )
        if args.dry_run:
            return

        started = datetime.now(IST)
        print("Pass 1: score every symbol and date", flush=True)
        scored, skipped, _ = _pass_one(db, args.start, args.end, args.model)
        print(f"Pass 1 done: {scored} rows, {skipped} symbols skipped", flush=True)
        print("Pass 2: rank each date and insert", flush=True)
        inserted = _pass_two(db, args.model)
        db.execute(f"DROP TABLE IF EXISTS {STAGING}")
        db.commit()
        print(
            f"Inserted {inserted} snapshot rows in "
            f"{(datetime.now(IST) - started).seconds} seconds."
        )
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
