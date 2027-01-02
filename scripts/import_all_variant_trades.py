import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "market_analytics" / "tools"))
sys.path.insert(0, str(ROOT / "market_analytics" / "momentum"))
import paper_trade as pt
import generate_variant_signals as gvs
VARIANTS = {v["key"]: v for v in gvs.VARIANTS}

db = str(ROOT / "nse_stock_prices.sqlite3")
trade_dir = ROOT / "docs" / "strategy-trades"
files = sorted(trade_dir.glob("*_trades.json"))
rows = []
for f in files:
    data = json.loads(f.read_text())
    trades = data.get("trades", [])
    if not trades:
        print("SKIP (no trades):", f.name)
        continue
    start = min(t["entry_date"] for t in trades)
    end = max(t["exit_date"] for t in trades)
    name = f.stem.replace("_trades", "")
    try:
        aid = pt.create_account(db, name, mode="backtest", start_date=start, end_date=end)["id"]
    except Exception as exc:
        # name collision: append suffix
        aid = pt.create_account(db, name + "_2", mode="backtest", start_date=start, end_date=end)["id"]
    v = VARIANTS.get(name, {})
    filter_desc = "RSI<%s, RP<%s, Mom10<%s, EMA50=%s, SellRSI>%s" % (
        v.get("rsi_entry"), v.get("rp_entry"), v.get("mom10_entry"),
        v.get("require_ema50"), v.get("sell_rsi"),
    )
    per_trade = (500000.0 / len(trades)) * 0.99
    for t in trades:
        qty = max(1, int(per_trade // t["entry_price"]))
        try:
            pt.buy(db, t["symbol"], qty, account_id=aid, trade_date=t["entry_date"], strategy=name, filter_desc=filter_desc)
            pt.sell(db, t["symbol"], qty, account_id=aid, trade_date=t["exit_date"], strategy=name, filter_desc=filter_desc)
        except Exception as exc:
            print("ERR", name, t["symbol"], exc)
    s = data.get("summary", {})
    rows.append((name, s.get("trades", len(trades)), s.get("win_rate"), s.get("avg_return"), aid))
    print("IMPORTED", name, "trades", s.get("trades", len(trades)), "win", s.get("win_rate"))
print("\nSUMMARY (sorted by win_rate desc):")
for r in sorted(rows, key=lambda x: (x[2] is None, -(x[2] or 0))):
    print(r)
