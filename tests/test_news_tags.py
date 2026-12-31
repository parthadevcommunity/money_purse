import sqlite3
import unittest

from market_analytics.tools.news_schema import SymbolTagger, retag_untagged


class SymbolTaggerTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute(
            "CREATE TABLE nse_search_index (symbol TEXT, company TEXT, aliases TEXT)"
        )
        self.db.executemany(
            "INSERT INTO nse_search_index VALUES (?,?,?)",
            [
                ("HONASA", "Honasa Consumer Limited", "HONASA"),
                ("SEAMECLTD", "Seamec Limited", "SEAMECLTD"),
                ("GESHIP", "The Great Eastern Shipping Company Limited", "GESHIP"),
                ("ALEMBICLTD", "Alembic Limited", "ALEMBICLTD"),
                ("DIXON", "Dixon Technologies (India) Limited", "DIXON"),
                ("CUPID", "Cupid Limited", "CUPID"),
                ("FOCUS", "Focus Lighting and Fixtures Limited", "FOCUS"),
            ],
        )
        self.tagger = SymbolTagger(self.db)

    def tearDown(self):
        self.db.close()

    def test_short_company_hint_matches(self):
        self.assertEqual(self.tagger.tag(None, "Honasa Consumer"), "HONASA")
        self.assertEqual(self.tagger.tag(None, "Seamec"), "SEAMECLTD")

    def test_start_of_company_name_hint_matches(self):
        self.assertEqual(self.tagger.tag(None, "Great Eastern"), "GESHIP")

    def test_unique_first_word_hint_matches(self):
        self.assertEqual(self.tagger.tag(None, "Alembic Pharma"), "ALEMBICLTD")
        self.assertEqual(self.tagger.tag(None, "Dixon Tech"), "DIXON")

    def test_single_word_in_text_needs_capital(self):
        self.assertEqual(self.tagger.tag("Dixon shares rise", None), "DIXON")
        self.assertEqual(self.tagger.tag("dixon shares rise", None), "")

    def test_common_word_is_not_tagged(self):
        self.assertEqual(self.tagger.tag("Focus on margins", None), "")

    def test_multi_word_name_in_text_matches(self):
        self.assertEqual(
            self.tagger.tag("Honasa Consumer reports profit", None), "HONASA"
        )

    def test_all_caps_ticker_matches(self):
        self.assertEqual(self.tagger.tag("CUPID board meeting", None), "CUPID")


class RetagTests(unittest.TestCase):
    def test_retag_fills_only_empty_symbols(self):
        db = sqlite3.connect(":memory:")
        db.execute(
            "CREATE TABLE nse_search_index (symbol TEXT, company TEXT, aliases TEXT)"
        )
        db.execute(
            "INSERT INTO nse_search_index VALUES ('HONASA',"
            "'Honasa Consumer Limited','HONASA')"
        )
        db.execute(
            "CREATE TABLE trendlyne_news (post_id TEXT, title TEXT, content TEXT,"
            " author TEXT, symbols TEXT)"
        )
        db.execute(
            "CREATE TABLE twitter_news (post_id TEXT, text TEXT, author TEXT,"
            " handle TEXT, symbols TEXT)"
        )
        db.execute(
            "CREATE TABLE telegram_news (post_id TEXT, text TEXT, author TEXT,"
            " channel TEXT, symbols TEXT)"
        )
        db.execute(
            "INSERT INTO trendlyne_news VALUES ('t1','Honasa deal',NULL,"
            "'Honasa Consumer',NULL)"
        )
        db.execute(
            "INSERT INTO trendlyne_news VALUES ('t2','Something else',NULL,"
            "'Other','TCS')"
        )
        db.execute(
            "INSERT INTO twitter_news VALUES ('w1','No stock here',"
            "'RedboxGlobal India','REDBOXINDIA','')"
        )
        result = retag_untagged(db)
        self.assertEqual(result["trendlyne_news"], 1)
        self.assertEqual(result["twitter_news"], 0)
        rows = dict(db.execute("SELECT post_id, symbols FROM trendlyne_news"))
        self.assertEqual(rows["t1"], "HONASA")
        self.assertEqual(rows["t2"], "TCS")
        db.close()


if __name__ == "__main__":
    unittest.main()
