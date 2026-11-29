import unittest
from datetime import date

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

    def test_provisional_value_override_matches_spec(self):
        for previous, latest in ((7.2, 7.3), (7.2, 7.2), (None, None)):
            with self.subTest(previous=previous, latest=latest):
                result = macro.nifty_factor_decision(7.8, 54.7, 10, previous, latest)
                self.assertEqual(result["Primary Factor"], "Provisional Value")
        falling = macro.nifty_factor_decision(7.8, 54.7, 10, 7.3, 7.2)
        self.assertEqual(falling["Primary Factor"], "No confirmed recommendation")
        self.assertEqual(falling["Interest Rate Environment"], "Mixed / Neutral")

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
