from __future__ import annotations

import unittest

from market_analytics.value.input_inventory import _select_cash_flow_yields


class CashFlowYieldSelectionTests(unittest.TestCase):
    def test_ttm_value_is_preferred_when_available(self):
        inputs = {
            "fcf_yield_ttm_pct": 8.0,
            "fcf_yield_filing_period_pct": 12.0,
            "ocf_ev_yield_ttm_pct": 9.0,
            "ocf_ev_yield_filing_period_pct": 14.0,
        }
        sources = {
            "fcf_yield_ttm_pct": {"source": "Yahoo"},
            "ocf_ev_yield_ttm_pct": {"source": "Yahoo"},
        }

        selected = _select_cash_flow_yields(inputs, sources, {})

        self.assertEqual(inputs["fcf_yield"], 8.0)
        self.assertEqual(inputs["ocf_ev_yield"], 9.0)
        self.assertEqual(selected["fcf_yield"]["basis"], "TTM")
        self.assertEqual(selected["ocf_ev_yield"]["basis"], "TTM")
        self.assertEqual(sources["fcf_yield_ttm_pct"]["selected_value"], 8.0)
        self.assertEqual(sources["fcf_yield_ttm_pct"]["selected_cash_flow_basis"], "TTM")

    def test_filing_period_value_fills_missing_ttm_and_records_basis(self):
        inputs = {
            "fcf_yield_ttm_pct": None,
            "fcf_yield_filing_period_pct": 11.5,
            "ocf_ev_yield_ttm_pct": None,
            "ocf_ev_yield_filing_period_pct": 13.5,
        }
        sources = {
            "fcf_yield_ttm_pct": {"source": None, "missing": "unavailable"},
            "ocf_ev_yield_ttm_pct": {"source": None, "missing": "unavailable"},
        }
        candidates = {
            "fcf_yield_filing_period_pct": {
                "period_end": "2026-09-30",
                "statement_basis": "consolidated",
                "formula": "filing-period FCF / market cap * 100",
            },
            "ocf_ev_yield_filing_period_pct": {
                "period_end": "2026-09-30",
                "statement_basis": "consolidated",
                "formula": "filing-period OCF / EV * 100",
            },
        }

        selected = _select_cash_flow_yields(inputs, sources, candidates)

        self.assertEqual(inputs["fcf_yield"], 11.5)
        self.assertEqual(inputs["ocf_ev_yield"], 13.5)
        self.assertEqual(selected["fcf_yield"]["basis"], "FILING_PERIOD")
        self.assertEqual(selected["ocf_ev_yield"]["basis"], "FILING_PERIOD")
        self.assertEqual(sources["fcf_yield_ttm_pct"]["cash_flow_basis"], "FILING_PERIOD")
        self.assertEqual(sources["fcf_yield_ttm_pct"]["selected_cash_flow_basis"], "FILING_PERIOD")
        self.assertEqual(sources["fcf_yield_ttm_pct"]["period_end"], "2026-09-30")
        self.assertEqual(sources["fcf_yield_ttm_pct"]["selected_value"], 11.5)

    def test_missing_both_bases_leaves_yield_empty(self):
        inputs = {
            "fcf_yield_ttm_pct": None,
            "fcf_yield_filing_period_pct": None,
            "ocf_ev_yield_ttm_pct": None,
            "ocf_ev_yield_filing_period_pct": None,
        }
        sources = {
            "fcf_yield_ttm_pct": {"source": None},
            "ocf_ev_yield_ttm_pct": {"source": None},
        }

        selected = _select_cash_flow_yields(inputs, sources, {})

        self.assertIsNone(inputs["fcf_yield"])
        self.assertIsNone(inputs["ocf_ev_yield"])
        self.assertIsNone(selected["fcf_yield"]["basis"])
        self.assertIsNone(selected["ocf_ev_yield"]["basis"])


if __name__ == "__main__":
    unittest.main()
