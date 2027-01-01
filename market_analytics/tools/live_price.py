"""Live price fetcher using Yahoo Finance (15-min delay during market hours)."""

from __future__ import annotations

import time
from datetime import datetime, timezone

try:
    import yfinance as yf
except ImportError:
    yf = None

# Simple in-memory cache: symbol -> (price, timestamp)
_cache: dict[str, tuple[float, float]] = {}
_CACHE_TTL = 60  # seconds


def get_price(symbol: str) -> float | None:
    """Get current price for a symbol. Returns None on failure."""
    if yf is None:
        return None
    symbol = symbol.upper()
    now = time.time()
    if symbol in _cache:
        price, ts = _cache[symbol]
        if now - ts < _CACHE_TTL:
            return price
    try:
        ticker = f"{symbol}.NS"
        t = yf.Ticker(ticker)
        info = t.info or {}
        price = info.get("regularMarketPrice") or info.get("currentPrice") or info.get("previousClose")
        if price is not None:
            _cache[symbol] = (float(price), now)
            return float(price)
    except Exception:
        pass
    return None


def get_prices(symbols: list[str]) -> dict[str, float]:
    """Get prices for multiple symbols."""
    result = {}
    for sym in symbols:
        p = get_price(sym)
        if p is not None:
            result[sym.upper()] = p
    return result


def clear_cache():
    _cache.clear()
