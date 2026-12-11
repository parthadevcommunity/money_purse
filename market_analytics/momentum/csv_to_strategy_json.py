#!/usr/bin/env python3
import json, math
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV_DIR = ROOT / "outputs" / "momentum"
JSON_DIR = ROOT / "docs" / "strategy-trades"
VARIANTS = [
    "dynamic_universe_ema50_min756_max1095",
    "dynamic_universe_ema50",
    "dynamic_universe_min1y_max3y",
    "dynamic_universe_min1y_max3y_trendrev",
    "dynamic_universe_no_time_stop",
    "dynamic_universe",
    "growth_reversal_holdyr",
    "growth_reversal_notime",
    "growth_reversal",
    "growth_screen",
    "momentum_reversal",
    "reverse_engineered",
    "tt",
]

def days_between(a, b):
    return (pd.to_datetime(b) - pd.to_datetime(a)).days

for v in VARIANTS:
    csv_path = CSV_DIR / f"{v}_trades.csv"
    if not csv_path.exists():
        print("MISSING", csv_path); continue
    df = pd.read_csv(csv_path, dtype=str)
    # normalize column names
    df.columns = [c.strip() for c in df.columns]
    trades = []
    for _, r in df.iterrows():
        ed = str(r.get("entry_date", "")).strip()
        xd = str(r.get("exit_date", "")).strip()
        try:
            dh = int(float(r["days_held"])) if "days_held" in df.columns and pd.notna(r.get("days_held")) else days_between(ed, xd)
        except Exception:
            dh = days_between(ed, xd)
        reason = ""
        if "exit_reason" in df.columns and pd.notna(r.get("exit_reason")):
            reason = str(r.get("exit_reason")).strip()
        win_raw = r.get("win", "")
        win = "WIN" if str(win_raw).strip().upper() in ("WIN", "TRUE", "1", "1.0") else "LOSS"
        # if win column is boolean-ish
        if str(win_raw).strip().lower() in ("true", "1", "1.0"):
            win = "WIN"
        elif str(win_raw).strip().lower() in ("false", "0", "0.0"):
            win = "LOSS"
        t = {
            "symbol": str(r.get("symbol", "")).strip(),
            "entry_date": ed,
            "exit_date": xd,
            "entry_price": float(r["entry_price"]),
            "exit_price": float(r["exit_price"]),
            "return_pct": float(r["return_pct"]),
            "days_held": int(dh),
            "exit_reason": reason,
            "win": win,
        }
        trades.append(t)
    # summary
    if trades:
        wins = sum(1 for t in trades if t["win"] == "WIN")
        rets = [t["return_pct"] for t in trades]
        holds = [t["days_held"] for t in trades]
        import statistics
        summary = {
            "trades": len(trades),
            "win_rate": round(wins / len(trades) * 100, 2),
            "avg_return": round(sum(rets) / len(rets), 2),
            "median_return": round(statistics.median(rets), 2),
            "avg_hold_days": round(sum(holds) / len(holds), 2) if holds else None,
            "best": round(max(rets), 2),
            "worst": round(min(rets), 2),
            "start": min(t["entry_date"] for t in trades),
            "end": max(t["exit_date"] for t in trades),
        }
    else:
        summary = {"trades": 0}
    out = {"variant": v + "_trades", "trades": trades, "summary": summary}
    JSON_DIR.mkdir(parents=True, exist_ok=True)
    (JSON_DIR / f"{v}_trades.json").write_text(json.dumps(out))
    print(f"wrote {v}_trades.json ({len(trades)} trades)")
