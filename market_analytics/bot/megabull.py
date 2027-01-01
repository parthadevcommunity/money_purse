"""Minimal client for the MegaBull paper trading API."""

from __future__ import annotations

import csv
import io
import json
import os
import urllib.error
import urllib.request

from market_analytics import PROJECT_ROOT

BASE_URL = "https://api.megabull.in"
KEY_NAME = "MEGABULL_API_KEY"


class Rejected(RuntimeError):
    """MegaBull answered with a 4xx status, so no order exists."""


def load_api_key() -> str:
    """Read the key from the environment, then from the .env file."""
    key = os.environ.get(KEY_NAME, "").strip()
    env = PROJECT_ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == KEY_NAME:
                key = value.strip().strip("\"'")
    if not key:
        raise SystemExit(f"{KEY_NAME} is not set. Add it to .env.")
    return key


class MegaBull:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self._tokens: dict[str, list[str]] | None = None

    def _call(self, path: str, body: dict | None = None) -> dict:
        request = urllib.request.Request(
            BASE_URL + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={"api-key": self.api_key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            text = error.read().decode(errors="replace")[:300]
            if 400 <= error.code < 500:
                raise Rejected(f"HTTP {error.code}: {text}") from error
            raise

    def token(self, symbol: str) -> str:
        """Return the one instrument token for an NSE symbol."""
        if self._tokens is None:
            url = self._call("/api/marketwatch/instruments")["downloadUrl"]
            # The download URL gets no API key.
            with urllib.request.urlopen(url, timeout=60) as response:
                text = response.read().decode("utf-8-sig")
            self._tokens = {}
            for row in csv.DictReader(io.StringIO(text)):
                self._tokens.setdefault(row["tradingSymbol"], []).append(row["instrumentToken"])
        found = self._tokens.get(symbol) or self._tokens.get(f"{symbol}-EQ") or []
        if len(found) != 1:
            raise Rejected(f"{symbol}: {len(found)} instrument tokens found")
        return found[0]

    def market_order(self, side: str, token: str, qty: int) -> dict:
        """Place a delivery market order. side is BUY or SELL."""
        return self._call(
            "/api/order/buysell",
            {"instrumentToken": token, "qty": qty, "type": side,
             "duration": "CNC", "orderType": "MKT", "price": 0},
        )
