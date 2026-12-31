"""Import the user's Angel One portfolio into the local portfolio_stocks table.

Uses Angel One SmartAPI. Requires an API key, client code, password, and
a TOTP code (or TOTP secret) in .env or CLI args.

Run:

    python3 -m market_analytics.tools.angelone_portfolio_import --totp 123456
    python3 -m market_analytics.tools.angelone_portfolio_import --totp-secret BASE32SECRET
    python3 -m market_analytics.tools.angelone_portfolio_import --dry-run --totp 123456
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sqlite3
import struct
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
LOGIN_URL = "https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword"
HOLDINGS_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/portfolio/v1/getHolding"


def load_local_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and not os.environ.get(key, "").strip():
            os.environ[key] = value.strip().strip("\"'")


def totp_code(secret: str, digits: int = 6, period: int = 30) -> str:
    s = secret.upper().replace(" ", "").replace("-", "")
    # Pad to a multiple of 8 for base32 decoding.
    s = s + "=" * ((8 - len(s) % 8) % 8)
    key = base64.b32decode(s)
    counter = int(time.time()) // period
    msg = struct.pack(">Q", counter)
    h = hmac.new(key, msg, hashlib.sha1).digest()
    offset = h[-1] & 0x0F
    code = (struct.unpack(">I", h[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def _public_ip() -> str:
    try:
        return requests.get("https://api.ipify.org", timeout=10).text.strip()
    except Exception:  # noqa: BLE001
        return os.environ.get("ANGEL_PUBLIC_IP", "127.0.0.1")


def _headers(api_key: str, jwt: str = "", public_ip: str = "127.0.0.1") -> dict:
    h = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-UserType": "USER",
        "X-SourceID": "WEB",
        "X-ClientLocalIP": "127.0.0.1",
        "X-ClientPublicIP": public_ip,
        "X-MACAddress": "00:00:00:00:00:00",
        "X-PrivateKey": api_key,
    }
    if jwt:
        h["Authorization"] = f"Bearer {jwt}"
    return h


def login(api_key, client_code, password, totp, public_ip) -> str:
    body = {"clientcode": client_code, "password": password, "totp": totp}
    r = requests.post(LOGIN_URL, headers=_headers(api_key, "", public_ip),
                      data=json.dumps(body), timeout=30)
    r.raise_for_status()
    payload = r.json()
    if not payload.get("status"):
        raise RuntimeError(f"Angel One login failed: {payload.get('message')}")
    jwt = (payload.get("data") or {}).get("jwtToken")
    if not jwt:
        raise RuntimeError("Angel One login returned no jwtToken")
    return jwt


def fetch_holdings(api_key, jwt, public_ip) -> list[dict]:
    r = requests.post(HOLDINGS_URL, headers=_headers(api_key, jwt, public_ip),
                      data=json.dumps({}), timeout=30)
    r.raise_for_status()
    payload = r.json()
    if not payload.get("status"):
        raise RuntimeError(f"Angel One holdings failed: {payload.get('message')}")
    data = payload.get("data") or []
    return data if isinstance(data, list) else []


def _symbol_of(row: dict) -> str | None:
    sym = row.get("tradingsymbol") or row.get("tradingSymbol")
    if not sym:
        return None
    sym = str(sym).strip().upper()
    if sym.endswith("-EQ"):
        sym = sym[:-3]
    ex = (row.get("exchange") or row.get("exchangeType") or "").upper()
    if ex and "BSE" in ex and "NSE" not in ex:
        return None
    return sym or None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--api-key", default=os.environ.get("ANGEL_API_KEY"))
    parser.add_argument("--client-code", default=os.environ.get("ANGEL_CLIENT_CODE"))
    parser.add_argument("--password", default=os.environ.get("ANGEL_PASSWORD"))
    parser.add_argument("--totp", default=os.environ.get("ANGEL_TOTP"))
    parser.add_argument("--totp-secret", default=os.environ.get("ANGEL_TOTP_SECRET"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    load_local_env()
    api_key = args.api_key or os.environ.get("ANGEL_API_KEY")
    client_code = args.client_code or os.environ.get("ANGEL_CLIENT_CODE")
    password = args.password or os.environ.get("ANGEL_PASSWORD")
    totp = args.totp or os.environ.get("ANGEL_TOTP")
    totp_secret = args.totp_secret or os.environ.get("ANGEL_TOTP_SECRET")
    if totp_secret and not totp:
        totp = totp_code(totp_secret)

    if not (api_key and client_code and password and totp):
        raise SystemExit(
            "Set ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PASSWORD and ANGEL_TOTP "
            "(or ANGEL_TOTP_SECRET) in .env, or pass via CLI."
        )

    public_ip = _public_ip()
    print(f"Public IP: {public_ip}")

    jwt = login(api_key, client_code, password, totp, public_ip)
    rows = fetch_holdings(api_key, jwt, public_ip)
    print(f"Holdings rows: {len(rows)}")

    collected: dict[str, dict] = {}
    for row in rows:
        sym = _symbol_of(row)
        if sym:
            collected[sym] = row

    print(f"Unique NSE symbols: {len(collected)}")
    for sym in sorted(collected):
        row = collected[sym]
        print(f"  {sym:12} qty={row.get('quantity')} avg={row.get('averageprice')}")

    db = sqlite3.connect(args.database, timeout=30)
    db.execute(
        "CREATE TABLE IF NOT EXISTS portfolio_stocks ("
        "symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL)"
    )

    if args.dry_run:
        db.close()
        print("\nDry run: no changes written.")
        return

    now = datetime.now(timezone.utc).isoformat()
    added = 0
    for sym in collected:
        cur = db.execute(
            "INSERT OR IGNORE INTO portfolio_stocks (symbol, added_at) VALUES (?, ?)",
            (sym, now),
        )
        added += cur.rowcount
    db.commit()
    db.close()
    print(f"\nImported {added} new symbols ({len(collected) - added} already present).")


if __name__ == "__main__":
    main()
