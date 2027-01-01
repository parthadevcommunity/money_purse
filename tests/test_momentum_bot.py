import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from market_analytics.bot import megabull, momentum_bot as bot


class FailingBroker:
    def __init__(self, error):
        self.error = error

    def token(self, symbol):
        return "1"

    def market_order(self, side, token, qty):
        raise self.error


class MomentumBotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "db.sqlite3"
        db = sqlite3.connect(self.path)
        db.executescript(
            "CREATE TABLE momentum_rank_history(snapshot_date, model, symbol, score, close, metrics_json);"
            "CREATE TABLE daily_prices(symbol, trade_date, close, volume);"
            "CREATE TABLE news_alerts(symbol, severity, published_at_utc);"
        )
        for symbol, returns, closes in (("SLOW", 1, (100, 100)), ("FAST", 9, (100, 100)),
                                        ("DROP", 5, (130, 100)), ("SPLIT", 50, (100, 30))):
            metrics = '{"Return_1M_%%": %d, "Return_3M_%%": %d, "Return_6M_%%": %d}' % ((returns,) * 3)
            db.execute("INSERT INTO momentum_rank_history VALUES ('2026-01-30','V2',?,100,?,?)",
                       (symbol, closes[1], metrics))
            for day, close in zip(("2026-01-29", "2026-01-30"), closes):
                db.execute("INSERT INTO daily_prices VALUES (?,?,?,?)", (symbol, day, close, 10**7))
        db.commit()
        db.close()
        self.config = bot.Config(entry_top_pct=100, keep_top_pct=100, positions=2)
        self.market = bot.Market(self.path, self.config)
        self.addCleanup(self.market.db.close)

    def test_equal_scores_sort_by_return_and_jumps_are_removed(self):
        self.assertEqual([r["symbol"] for r in self.market.ranked], ["FAST", "DROP", "SLOW"])

    def test_trailing_stop_sells_after_a_20_percent_fall(self):
        ledger = bot.new_ledger(self.config)
        ledger["holdings"] = {"DROP": {"qty": 1, "entry_price": 120, "entry_date": "2026-01-29"}}
        self.assertEqual(bot.sell_list(self.market, ledger, False), [("DROP", "trailing stop")])

    def test_preview_writes_no_file(self):
        trader = bot.Trader(bot.new_ledger(self.config), None)
        bot.run(self.market, trader, date(2026, 1, 30), True)
        self.assertEqual(list(trader.ledger["holdings"]), ["FAST", "DROP"])
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()), ["db.sqlite3"])

    def test_rebalance_once_on_the_last_week_of_a_month(self):
        ledger = {"last_rebalance": "2025-12-29"}
        self.assertFalse(bot.rebalance_due(ledger, date(2026, 1, 19)))
        self.assertTrue(bot.rebalance_due(ledger, date(2026, 1, 26)))
        ledger["last_rebalance"] = "2026-01-26"
        self.assertFalse(bot.rebalance_due(ledger, date(2026, 1, 30)))

    def test_lost_reply_keeps_the_order_unconfirmed(self):
        path = Path(self.tmp.name) / "ledger.json"
        trader = bot.Trader(bot.new_ledger(self.config), path, FailingBroker(TimeoutError()))
        with self.assertRaises(TimeoutError):
            trader.order("BUY", "FAST", 1, 100, date(2026, 1, 30))
        self.assertEqual(bot.load_ledger(path, self.config)["unconfirmed"]["symbol"], "FAST")

    def test_rejected_order_changes_no_holding(self):
        trader = bot.Trader(bot.new_ledger(self.config), None, FailingBroker(megabull.Rejected("closed")))
        self.assertFalse(trader.order("BUY", "FAST", 1, 100, date(2026, 1, 30)))
        self.assertIsNone(trader.ledger["unconfirmed"])
        self.assertEqual(trader.ledger["holdings"], {})

    def test_rejected_order_leaves_the_rebalance_open(self):
        trader = bot.Trader(bot.new_ledger(self.config), None, FailingBroker(megabull.Rejected("closed")))
        bot.run(self.market, trader, date(2026, 1, 30), True)
        self.assertIsNone(trader.ledger["last_rebalance"])

    def test_stopped_stock_is_not_bought_back_in_the_same_run(self):
        ledger = bot.new_ledger(self.config)
        ledger["holdings"] = {"DROP": {"qty": 1, "entry_price": 120, "entry_date": "2026-01-29",
                                       "cost_inr": 120}}
        bot.run(self.market, bot.Trader(ledger, None), date(2026, 1, 30), True)
        self.assertNotIn("DROP", ledger["holdings"])


if __name__ == "__main__":
    unittest.main()
