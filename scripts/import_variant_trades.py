import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "market_analytics" / "tools"))
import paper_trade as pt

TRADE_FILE = ROOT / "docs" / "strategy-trades" / "exp_ema50_min756_max1095_trades.json"
data = json.loads(TRADE_FILE.read_text())
trades = data["trades"]
start = min(t["entry_date"] for t in trades)
end = max(t["exit_date"] for t in trades)
aid = pt.create_account(
    str(ROOT / "nse_stock_prices.sqlite3"),
    "EMA50 min756 (imported 2)",
    mode="backtest",
    start_date=start,
    end_date=end,
)["id"]
db = str(ROOT / "nse_stock_prices.sqlite3")
for t in trades:
    try:
        pt.buy(db, t["symbol"], 1, account_id=aid, trade_date=t["entry_date"])
        pt.sell(db, t["symbol"], 1, account_id=aid, trade_date=t["exit_date"])
        print("OK", t["symbol"], t["entry_date"], "->", t["exit_date"], t["win"])
    except Exception as exc:
        print("ERR", t["symbol"], exc)
print("Account ID:", aid)
print("Summary win_rate:", data["summary"]["win_rate"], "trades:", data["summary"]["trades"])