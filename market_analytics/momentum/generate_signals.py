#!/usr/bin/env python3
"""Generate current Buy/Sell/Avoid signals for growth-screened stocks.

Entry (BUY):  RSI < 45 AND range_pos < 30 AND 10-day momentum < 0
Exit  (SELL): RSI > 50 AND range_pos > 55 AND 5-day momentum > 0
Otherwise:    HOLD (neither entry nor exit conditions met)
Non-screened: AVOID
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

import numpy as np
import pandas as pd

from market_analytics import PROJECT_ROOT


DATABASE = PROJECT_ROOT / "nse_stock_prices.sqlite3"
OUTPUT_JSON = PROJECT_ROOT / "docs" / "momentum-signals.json"


def compute_rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    ag = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    al = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = ag / al.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def get_growth_screened(conn):
    cap_cats = {r[0]: r[1] for r in conn.execute(
        "SELECT symbol, category FROM market_cap_categories").fetchall()}
    snap = conn.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
    rows = conn.execute(
        "SELECT symbol, roe, eps_growth, revenue_growth, final_score FROM growth_scores "
        "WHERE snapshot_date=?", (snap,)).fetchall()
    screened = {}
    for sym, roe, eps_g, rev_g, fs in rows:
        if cap_cats.get(sym, "Small Cap") == "Small Cap":
            continue
        if roe is None or roe < 15:
            continue
        if eps_g is None or eps_g < 10:
            continue
        if rev_g is None or rev_g < 15:
            continue
        screened[sym] = {"roe": roe, "eps_growth": eps_g, "revenue_growth": rev_g,
                         "final_score": fs}
    return screened


def main():
    conn = sqlite3.connect(DATABASE, timeout=30)
    try:
        latest_date = conn.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()[0]

        # Dynamic growth screen using Yahoo Finance TTM data:
        # market cap >= 5000 Cr, ROE >= 15%, revenue growth >= 15%, earnings growth >= 10%
        import json as _json
        gmap = {}
        for sym, raw in conn.execute(
                "SELECT symbol, raw_payload_json FROM yahoo_fundamentals_history "
                "WHERE status='available'").fetchall():
            try:
                info = _json.loads(raw).get('info', {})
                mc = info.get('marketCap')
                roe = info.get('returnOnEquity')
                rev_g = info.get('revenueGrowth')
                eps_g = info.get('earningsGrowth')
                if mc is None or roe is None or rev_g is None or eps_g is None:
                    continue
                mc_cr = mc / 1e7
                if mc_cr < 5000:
                    continue
                if roe * 100 < 15:
                    continue
                if rev_g * 100 < 15:
                    continue
                if eps_g * 100 < 10:
                    continue
                gmap[sym] = {"roe": roe * 100, "eps_growth": eps_g * 100,
                             "revenue_growth": rev_g * 100, "final_score": None}
            except Exception:
                continue

        signals = []
        for sym in sorted(gmap.keys()):
            info = gmap[sym]
            rows = conn.execute(
                "SELECT trade_date, open, high, low, close, volume FROM daily_prices "
                "WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
            if not rows or len(rows) < 30:
                continue
            frame = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
            frame["Date"] = pd.to_datetime(frame["Date"])
            frame = frame.set_index("Date")
            for c in ("Open", "High", "Low", "Close"):
                frame[c] = pd.to_numeric(frame[c], errors="coerce")
            frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce").fillna(0)

            close = frame["Close"].astype(float)
            high = frame["High"].astype(float)
            low = frame["Low"].astype(float)

            rsi = compute_rsi(close, 14)
            range_pos = (close - low.rolling(20).min()) / (
                high.rolling(20).max() - low.rolling(20).min() + 1e-9) * 100
            mom5 = close.pct_change(5) * 100
            mom10 = close.pct_change(10) * 100

            cur_rsi = float(rsi.iloc[-1])
            cur_rp = float(range_pos.iloc[-1])
            cur_mom5 = float(mom5.iloc[-1])
            cur_mom10 = float(mom10.iloc[-1])
            cur_price = float(close.iloc[-1])
            sma200 = float(close.rolling(200).mean().iloc[-1]) if len(close) >= 200 else None

            # Determine signal
            entry = (cur_rsi < 45 and cur_rp < 30 and cur_mom10 < 0)
            exit_sig = (cur_rsi > 50 and cur_rp > 55 and cur_mom5 > 0)

            if entry:
                signal = "BUY"
                logic = (f"Oversold: RSI={cur_rsi:.1f}<45, range_pos={cur_rp:.1f}<30, "
                         f"mom10={cur_mom10:.1f}%<0")
            elif exit_sig:
                signal = "SELL"
                logic = (f"Overbought: RSI={cur_rsi:.1f}>50, range_pos={cur_rp:.1f}>55, "
                         f"mom5={cur_mom5:.1f}%>0")
            else:
                signal = "HOLD"
                logic = (f"Neutral: RSI={cur_rsi:.1f}, range_pos={cur_rp:.1f}, "
                         f"mom5={cur_mom5:.1f}%, mom10={cur_mom10:.1f}%")

            signals.append({
                "symbol": sym,
                "signal": signal,
                "price": round(cur_price, 2),
                "rsi": round(cur_rsi, 1),
                "range_pos": round(cur_rp, 1),
                "mom5": round(cur_mom5, 1),
                "mom10": round(cur_mom10, 1),
                "roe": round(info["roe"], 1),
                "eps_growth": round(info["eps_growth"], 1),
                "revenue_growth": round(info["revenue_growth"], 1),
                "growth_score": round(info["final_score"], 1) if info["final_score"] else None,
                "above_sma200": bool(sma200 and cur_price > sma200),
                "logic": logic,
            })

        # Sort: BUY first, then HOLD, then SELL
        order = {"BUY": 0, "HOLD": 1, "SELL": 2}
        signals.sort(key=lambda x: (order.get(x["signal"], 3), x["symbol"]))

        output = {
            "as_of": latest_date,
            "generated_at": datetime.now().isoformat(),
            "strategy": "Growth screen + reverse-engineered oversold entry/exit",
            "signals": signals,
            "summary": {
                "buy": sum(1 for s in signals if s["signal"] == "BUY"),
                "hold": sum(1 for s in signals if s["signal"] == "HOLD"),
                "sell": sum(1 for s in signals if s["signal"] == "SELL"),
                "total": len(signals),
            },
        }

        with open(OUTPUT_JSON, "w") as f:
            json.dump(output, f, indent=2)
        print(f"Generated signals for {len(signals)} stocks as of {latest_date}")
        print(f"BUY: {output['summary']['buy']}  HOLD: {output['summary']['hold']}  SELL: {output['summary']['sell']}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
