import unittest
import os
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

import macro_factor_data as macro


class MacroClassificationTests(unittest.TestCase):
    def test_gdp_threshold_boundaries(self):
        self.assertEqual(macro.classify_growth(6, 51)["GDP Signal"], 1)
        self.assertEqual(macro.classify_growth(5, 51)["GDP Signal"], -1)
        self.assertEqual(macro.classify_growth(5.5, 51)["GDP Signal"], 0)

    def test_pmi_threshold_boundaries_and_strength(self):
        self.assertEqual(macro.classify_growth(6, 49)["PMI Signal"], -1)
        self.assertEqual(macro.classify_growth(6, 50)["PMI Signal"], 0)
        self.assertEqual(macro.classify_growth(6, 50.1)["PMI Signal"], 1)
        self.assertEqual(macro.classify_growth(6, 55)["PMI Interpretation"], "Expansion")
        self.assertEqual(macro.classify_growth(6, 55.1)["PMI Interpretation"], "Strong expansion")

    def test_growth_requires_agreement_and_complete_inputs(self):
        self.assertEqual(macro.classify_growth(6, 51)["Growth Environment"], "Up")
        self.assertEqual(macro.classify_growth(5, 49)["Growth Environment"], "Down")
        self.assertEqual(macro.classify_growth(6, 49)["Growth Environment"], "Mixed / Neutral")
        self.assertEqual(macro.classify_growth(None, 51)["Growth Environment"], "Insufficient Data")

    def test_inflation_threshold_boundaries(self):
        self.assertEqual(macro.classify_inflation(4.99), -1)
        self.assertEqual(macro.classify_inflation(5), 0)
        self.assertEqual(macro.classify_inflation(6), 0)
        self.assertEqual(macro.classify_inflation(6.01), 1)
        self.assertIsNone(macro.classify_inflation(None))

    def test_yield_direction_from_window_averages(self):
        self.assertEqual(macro.classify_yield_trend(7.2, 7.3), 1)
        self.assertEqual(macro.classify_yield_trend(7.3, 7.2), -1)
        self.assertEqual(macro.classify_yield_trend(7.2, 7.2), 0)
        self.assertIsNone(macro.classify_yield_trend(7.2, None))

    def test_rates_require_aligned_signals(self):
        self.assertEqual(macro.classify_rates(1, 1), "Up")
        self.assertEqual(macro.classify_rates(-1, -1), "Down")
        self.assertEqual(macro.classify_rates(1, -1), "Mixed / Neutral")
        self.assertEqual(macro.classify_rates(0, 0), "Mixed / Neutral")
        self.assertEqual(macro.classify_rates(1, None), "Provisionally Up")
        self.assertEqual(macro.classify_rates(None, 1), "Insufficient Data")

    def test_every_factor_matrix_combination(self):
        expected = {
            ("Up", "Up"): "Value",
            ("Up", "Down"): "Momentum",
            ("Down", "Down"): "Quality",
            ("Down", "Up"): "No confirmed recommendation",
            ("Mixed / Neutral", "Up"): "No confirmed recommendation",
            ("Mixed / Neutral", "Down"): "No confirmed recommendation",
            ("Mixed / Neutral", "Mixed / Neutral"): "No confirmed recommendation",
        }
        for conditions, factor in expected.items():
            with self.subTest(conditions=conditions):
                self.assertEqual(macro.factor_from_matrix(*conditions), factor)

    def test_rising_yield_confirms_value_but_flat_or_missing_is_provisional(self):
        rising = macro.nifty_factor_decision(7.8, 54.7, 10, 7.2, 7.3)
        self.assertEqual(rising["Primary Factor"], "Value")
        self.assertEqual(rising["Interest Rate Environment"], "Up")
        for previous, latest in ((7.2, 7.2), (None, None)):
            with self.subTest(previous=previous, latest=latest):
                result = macro.nifty_factor_decision(7.8, 54.7, 10, previous, latest)
                self.assertEqual(result["Primary Factor"], "Provisional Value")
        falling = macro.nifty_factor_decision(7.8, 54.7, 10, 7.3, 7.2)
        self.assertEqual(falling["Primary Factor"], "No confirmed recommendation")
        self.assertEqual(falling["Interest Rate Environment"], "Mixed / Neutral")

    def test_review_scenarios(self):
        scenarios = (
            ((7.0, 56, 8, 7.2, 7.3), "Value"),
            ((7.0, 56, 8, 7.3, 7.2), "No confirmed recommendation"),
            ((7.0, 56, 4, 7.3, 7.2), "Momentum"),
            ((4.5, 48, 4, 7.3, 7.2), "Quality"),
            ((7.0, 56, 8, None, None), "Provisional Value"),
            ((7.0, 49, 8, 7.2, 7.3), "No confirmed recommendation"),
        )
        for inputs, expected in scenarios:
            with self.subTest(inputs=inputs):
                self.assertEqual(macro.nifty_factor_decision(*inputs)["Primary Factor"], expected)

    def test_rbi_date_parser_accepts_abbreviated_and_full_month_names(self):
        self.assertEqual(macro.parse_rbi_publication_date("Oct 07, 2026"), date(2026, 10, 7))
        self.assertEqual(macro.parse_rbi_publication_date("October 07, 2026"), date(2026, 10, 7))
        with self.assertRaises(ValueError):
            macro.parse_rbi_publication_date("not a date")

    def test_rbi_table_3_parser_reads_one_year_ahead_median(self):
        cells = ("Sep-26", "9.1", "0.11", "8.4", "0.14", "10.1", "0.10",
                 "9.9", "0.21", "9.7", "0.12", "10.0", "0.14")
        row = "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"
        html = ("<html><body><p>Date : Oct 07, 2026</p>"
                "<h1>Households’ Inflation Expectations Survey</h1>"
                "<table><tr><th>Table 3: Household Inflation Expectations - "
                "Current Perception, Three Months and One Year Ahead Expectations</th></tr>"
                f"{row}</table></body></html>")
        item = macro.parse_rbi_iesh_page(html.encode())
        self.assertEqual(item["reference_period"], "2026-09")
        self.assertEqual(item["publication_date"], "2026-10-07")
        self.assertEqual(item["value"], 10.0)
        self.assertEqual(item["reading_type"], "Household survey estimate")

    def test_final_pmi_is_preferred_for_the_same_observation_period(self):
        content = (
            "observation_date,publication_date,release_type,value\n"
            "2026-10-31,2026-11-02,Final,54.7\n"
            "2026-10-31,2026-11-03,Flash,56.0\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "pmi.csv"
            path.write_text(content, encoding="utf-8")
            with patch.dict(os.environ, {"PMI_CSV_PATH": str(path)}):
                item = macro.fetch_authorized_pmi_csv()
        self.assertTrue(item["reading_type"].startswith("Final"))
        self.assertEqual(item["value"], 54.7)

    def test_provisional_override_does_not_apply_without_growth_up(self):
        mixed = macro.nifty_factor_decision(7.8, 49, 10, 7.2, 7.3)
        down = macro.nifty_factor_decision(5, 49, 10, 7.2, 7.3)
        missing = macro.nifty_factor_decision(None, 54.7, 10, 7.2, 7.3)
        self.assertEqual(mixed["Primary Factor"], "No confirmed recommendation")
        self.assertEqual(down["Primary Factor"], "No confirmed recommendation")
        self.assertEqual(missing["Primary Factor"], "No confirmed recommendation")

    def test_freshness_rejects_missing_stale_and_future_dates(self):
        today = date(2026, 11, 29)
        self.assertEqual(macro.is_fresh("2026-11-20", today, 10), (True, 9))
        self.assertEqual(macro.is_fresh("2026-11-01", today, 10), (False, 28))
        self.assertEqual(macro.is_fresh("2026-11-30", today, 10), (False, -1))
        self.assertEqual(macro.is_fresh(None, today, 10), (False, None))


if __name__ == "__main__":
    unittest.main()
