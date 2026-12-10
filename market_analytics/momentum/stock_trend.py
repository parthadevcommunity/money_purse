"""Technical trend analysis helpers for a single NSE stock.

Reads cached daily prices from SQLite and computes trend, MACD, RSI and
Bollinger Bands. Used by the stock trend dashboard.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import sqlite3


def load_price_history(database: Path, symbol: str) -> pd.DataFrame:
    symbol = symbol.strip().upper()
    if not symbol:
        raise ValueError("Symbol is required.")
    if not Path(database).is_file():
        raise ValueError(f"Database not found: {database}")
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT trade_date, open, high, low, close, volume "
            "FROM daily_prices WHERE symbol=? ORDER BY trade_date",
            (symbol,),
        ).fetchall()
    if not rows:
        raise ValueError(f"No cached price history for {symbol}.")
    frame = pd.DataFrame([dict(row) for row in rows])
    frame["trade_date"] = pd.to_datetime(frame["trade_date"])
    for column in ("open", "high", "low", "close"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["volume"] = pd.to_numeric(frame["volume"], errors="coerce")
    frame = frame.dropna(subset=["close"]).sort_values("trade_date").reset_index(drop=True)
    if frame.empty:
        raise ValueError(f"No usable close prices for {symbol}.")
    return frame


def compute_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.copy()
    close = data["close"].astype(float)
    volume = data["volume"].astype(float)

    data["sma20"] = close.rolling(20).mean()
    data["sma50"] = close.rolling(50).mean()
    data["sma200"] = close.rolling(200).mean()

    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    data["rsi14"] = 100 - (100 / (1 + rs))

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    data["macd"] = macd
    data["macd_signal"] = signal
    data["macd_hist"] = macd - signal

    std20 = close.rolling(20).std(ddof=0)
    data["bb_middle"] = data["sma20"]
    data["bb_upper"] = data["sma20"] + 2 * std20
    data["bb_lower"] = data["sma20"] - 2 * std20

    data["volume_sma20"] = volume.rolling(20).mean()
    return data


def _safe_float(value):
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(value):
        return None
    return value


def determine_trend(frame: pd.DataFrame) -> dict:
    if frame.empty:
        return {"label": "Unknown", "score": 0, "reasons": ["No price data."]}
    last = frame.iloc[-1]
    close = _safe_float(last.get("close"))
    sma20 = _safe_float(last.get("sma20"))
    sma50 = _safe_float(last.get("sma50"))
    sma200 = _safe_float(last.get("sma200"))
    rsi = _safe_float(last.get("rsi14"))
    macd = _safe_float(last.get("macd"))
    signal = _safe_float(last.get("macd_signal"))
    bb_middle = _safe_float(last.get("bb_middle"))
    bb_upper = _safe_float(last.get("bb_upper"))
    bb_lower = _safe_float(last.get("bb_lower"))

    reasons = []
    score = 50
    if close is None:
        return {"label": "Unknown", "score": 0, "reasons": ["No close price."]}

    if sma50 is not None:
        if close > sma50:
            score += 15
            reasons.append("Price above SMA50")
        else:
            score -= 15
            reasons.append("Price below SMA50")
    if sma200 is not None and sma50 is not None:
        if sma50 > sma200:
            score += 10
            reasons.append("SMA50 above SMA200")
        else:
            score -= 10
            reasons.append("SMA50 below SMA200")
    if rsi is not None:
        if rsi > 55:
            score += 10
            reasons.append(f"RSI {rsi:.1f} bullish")
        elif rsi < 45:
            score -= 10
            reasons.append(f"RSI {rsi:.1f} bearish")
        else:
            reasons.append(f"RSI {rsi:.1f} neutral")
    if macd is not None and signal is not None:
        if macd > signal:
            score += 15
            reasons.append("MACD above signal")
        else:
            score -= 15
            reasons.append("MACD below signal")
    if bb_upper is not None and bb_lower is not None:
        if close >= bb_upper:
            reasons.append("Price at/above upper Bollinger band")
        elif close <= bb_lower:
            reasons.append("Price at/below lower Bollinger band")

    score = max(0, min(100, score))

    if score >= 70:
        label = "Uptrend"
    elif score <= 35:
        label = "Downtrend"
    else:
        label = "Sideways"

    return {"label": label, "score": score, "reasons": reasons}


def _series(frame: pd.DataFrame, column: str):
    result = []
    for _, row in frame.iterrows():
        result.append(_safe_float(row.get(column)))
    return result


def build_payload(database: Path, symbol: str) -> dict:
    frame = load_price_history(database, symbol)
    frame = compute_indicators(frame)
    trend = determine_trend(frame)

    rows = []
    for _, row in frame.iterrows():
        rows.append(
            {
                "date": row["trade_date"].date().isoformat(),
                "open": _safe_float(row.get("open")),
                "high": _safe_float(row.get("high")),
                "low": _safe_float(row.get("low")),
                "close": _safe_float(row.get("close")),
                "volume": _safe_float(row.get("volume")),
            }
        )

    indicators = {
        "sma20": _series(frame, "sma20"),
        "sma50": _series(frame, "sma50"),
        "sma200": _series(frame, "sma200"),
        "rsi14": _series(frame, "rsi14"),
        "macd": _series(frame, "macd"),
        "macd_signal": _series(frame, "macd_signal"),
        "macd_hist": _series(frame, "macd_hist"),
        "bb_upper": _series(frame, "bb_upper"),
        "bb_middle": _series(frame, "bb_middle"),
        "bb_lower": _series(frame, "bb_lower"),
        "volume_sma20": _series(frame, "volume_sma20"),
    }

    return {
        "symbol": symbol.strip().upper(),
        "rows": rows,
        "indicators": indicators,
        "trend": trend,
    }


def list_symbols(database: Path, query: str | None = None, limit: int = 100) -> list[str]:
    if not Path(database).is_file():
        return []
    with sqlite3.connect(database) as connection:
        if query:
            like = f"%{query.strip().upper()}%"
            rows = connection.execute(
                "SELECT DISTINCT symbol FROM daily_prices WHERE symbol LIKE ? ORDER BY symbol LIMIT ?",
                (like, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol LIMIT ?",
                (limit,),
            ).fetchall()
    return [row[0] for row in rows]
