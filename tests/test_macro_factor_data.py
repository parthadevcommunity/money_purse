import unittest
import os
import sqlite3
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import market_analytics.macro.macro_factor_data as macro


def make_rbi_page(groups, rows):
    first = "<tr><th rowspan='3'>Survey period ended</th>" + "".join(
        f"<th colspan='4'>{label}</th>" for label, _ in groups
    ) + "</tr>"
    second = "<tr>" + "".join(
        "<th colspan='2'>Mean</th><th colspan='2'>Median</th>" for _ in groups
    ) + "</tr>"
    third = "<tr>" + "".join(
        "<th>Estimate</th><th>SE</th><th>Estimate</th><th>SE</th>" for _ in groups
    ) + "</tr>"
    data_rows = []
    for period, values in rows:
        cells = [period]
        for values_for_group in values:
            cells.extend(values_for_group)
        data_rows.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>")
    return (
        "<html><body><p>Date : Oct 07, 2026</p>"
        "<h1>Households’ Inflation Expectations Survey</h1>"
        "<table><caption>Table 3: Household Inflation Expectations</caption>"
        f"{first}{second}{third}{''.join(data_rows)}</table></body></html>"
    ).encode()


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
        self.assertEqual(macro.parse_rbi_reference_period("September-2026"), "2026-09")
        with self.assertRaises(ValueError):
            macro.parse_rbi_publication_date("not a date")

    def test_rbi_table_3_parser_reads_one_year_ahead_median(self):
        groups = [
            ("Current Perception", ("Mean", "Median")),
            ("Three Months ahead Expectation", ("Mean", "Median")),
            ("One Year ahead Expectation", ("Mean", "Median")),
        ]
        html = make_rbi_page(groups, [("Sep-26", [
            ("9.1", "0.11", "8.4", "0.14"),
            ("10.1", "0.10", "9.9", "0.21"),
            ("9.7", "0.12", "10.0", "0.14"),
        ])])
        item = macro.parse_rbi_iesh_page(html)
        self.assertEqual(item["reference_period"], "2026-09")
        self.assertEqual(item["publication_date"], "2026-10-07")
        self.assertEqual(item["value"], 10.0)
        self.assertEqual(item["reading_type"], "Household survey estimate")

    def test_rbi_parser_handles_different_column_count_and_order(self):
        groups = [
            ("Other Horizon", ("Mean", "Median")),
            ("One Year ahead Expectation", ("Mean", "Median")),
            ("Current Perception", ("Mean", "Median")),
            ("Three Months ahead Expectation", ("Mean", "Median")),
        ]
        html = make_rbi_page(groups, [("Sep-26", [
            ("1.0", "0.1", "2.0", "0.1"),
            ("9.7", "0.12", "10.4", "0.14"),
            ("9.1", "0.11", "8.4", "0.14"),
            ("10.1", "0.10", "9.9", "0.21"),
        ])])
        item = macro.parse_rbi_iesh_page(html)
        self.assertEqual(item["value"], 10.4)

    def test_rbi_parser_rejects_missing_or_ambiguous_headers(self):
        base = ("Current Perception", "Three Months ahead Expectation")
        missing = [(label, ("Mean", "Median")) for label in base]
        missing_html = make_rbi_page(missing, [("Sep-26", [
            ("9", "0.1", "8", "0.1"), ("10", "0.1", "9", "0.1"),
        ])])
        with self.assertRaises(ValueError):
            macro.parse_rbi_iesh_page(missing_html)
        ambiguous = [
            ("One Year ahead Expectation", ("Mean", "Median")),
            ("One Year ahead Expectation", ("Mean", "Median")),
        ]
        ambiguous_html = make_rbi_page(ambiguous, [("Sep-26", [
            ("9", "0.1", "8", "0.1"), ("10", "0.1", "9", "0.1"),
        ])])
        with self.assertRaisesRegex(ValueError, "uniquely identify"):
            macro.parse_rbi_iesh_page(ambiguous_html)

    def test_rbi_parser_rejects_malformed_median_data(self):
        groups = [("One Year ahead Expectation", ("Mean", "Median"))]
        html = make_rbi_page(groups, [("Sep-26", [("9.7", "0.1", "not-number", "0.1")])])
        with self.assertRaisesRegex(ValueError, "invalid median estimate"):
            macro.parse_rbi_iesh_page(html)

    def test_rbi_parser_rejects_malformed_period_rows(self):
        groups = [("One Year ahead Expectation", ("Mean", "Median"))]
        html = make_rbi_page(groups, [("Sept-26", [("9.7", "0.1", "10.0", "0.1")])])
        with self.assertRaisesRegex(ValueError, "Could not parse RBI survey period"):
            macro.parse_rbi_iesh_page(html)

    def test_rbi_parser_rejects_conflicting_duplicate_periods(self):
        groups = [("One Year ahead Expectation", ("Mean", "Median"))]
        html = make_rbi_page(groups, [
            ("Sep-26", [("9.7", "0.1", "10.0", "0.1")]),
            ("Sep-26", [("9.7", "0.1", "10.2", "0.1")]),
        ])
        with self.assertRaisesRegex(ValueError, "conflicting one-year medians"):
            macro.parse_rbi_iesh_page(html)

    def test_yield_history_requires_ten_recent_distinct_same_batch_sessions(self):
        today = date(2026, 11, 29)
        dates = []
        cursor = today
        while len(dates) < 10:
            if cursor.weekday() < 5:
                dates.append(cursor.isoformat())
            cursor -= timedelta(days=1)
        rows = [{
            "publication_date": observed,
            "observation_date": observed,
            "value": 7.2,
            "unit": "% FBIL 10-year G-Sec par yield",
            "source_name": "FBIL",
            "fetched_at": "2026-11-29T10:00:00+00:00",
        } for observed in dates]
        expected_sessions = [date.fromisoformat(observed) for observed in dates]
        self.assertTrue(macro.yield_history_is_valid(rows, today, 10, 31, 10, expected_sessions))
        self.assertFalse(macro.yield_history_is_valid(rows[:9], today, 10, 31, 10, expected_sessions))

        duplicate = [*rows[:9], dict(rows[8])]
        self.assertFalse(macro.yield_history_is_valid(duplicate, today, 10, 31, 10, expected_sessions))

        weekend = [dict(row) for row in rows]
        weekend[0]["observation_date"] = "2026-11-28"
        weekend[0]["publication_date"] = "2026-11-28"
        self.assertFalse(macro.yield_history_is_valid(weekend, today, 10, 31, 10, expected_sessions))

        stale_gap = [dict(row) for row in rows]
        stale_gap[-1]["observation_date"] = (today - timedelta(days=40)).isoformat()
        stale_gap[-1]["publication_date"] = stale_gap[-1]["observation_date"]
        stale_expected = [date.fromisoformat(row["observation_date"]) for row in stale_gap]
        self.assertFalse(macro.yield_history_is_valid(stale_gap, today, 10, 31, 10, stale_expected))

        mixed_series = [dict(row) for row in rows]
        mixed_series[-1]["source_name"] = "Different FBIL series"
        self.assertFalse(macro.yield_history_is_valid(mixed_series, today, 10, 31, 10, expected_sessions))

        mixed_batches = [dict(row) for row in rows]
        mixed_batches[-1]["fetched_at"] = "2026-11-28T10:00:00+00:00"
        self.assertFalse(macro.yield_history_is_valid(mixed_batches, today, 10, 31, 10, expected_sessions))

        stale_latest = [dict(row) for row in rows]
        cursor = today - timedelta(days=11)
        stale_dates = []
        while len(stale_dates) < 10:
            if cursor.weekday() < 5:
                stale_dates.append(cursor.isoformat())
            cursor -= timedelta(days=1)
        for row, stale_date in zip(stale_latest, stale_dates):
            row["observation_date"] = stale_date
            row["publication_date"] = stale_date
        stale_expected = [date.fromisoformat(row["observation_date"]) for row in stale_latest]
        self.assertFalse(macro.yield_history_is_valid(stale_latest, today, 10, 31, 10, stale_expected))

    def test_fbil_archive_must_supply_ten_distinct_sessions_within_lookback(self):
        today = date(2026, 11, 29)
        archive_dates = []
        cursor = today
        while len(archive_dates) < 10:
            if cursor.weekday() < 5:
                archive_dates.append(cursor.isoformat())
            cursor -= timedelta(days=1)
        archive = [{"processRunDate": value} for value in archive_dates]
        self.assertEqual(
            macro.latest_fbil_archive_sessions(archive, 31, 10),
            [date.fromisoformat(value) for value in archive_dates],
        )
        with self.assertRaisesRegex(ValueError, "only 9 sessions"):
            macro.latest_fbil_archive_sessions(archive[:9], 31, 10)
        with self.assertRaisesRegex(ValueError, "only 9 sessions"):
            macro.latest_fbil_archive_sessions(archive[:9] + [archive[8]], 31, 10)

    def test_archive_failure_does_not_validate_cached_yields(self):
        with patch.object(macro, "get", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                macro.fetch_fbil_archive_sessions()
        self.assertFalse(macro.yield_history_is_valid(
            [{}] * 10, date(2026, 11, 29), 10, 31, 10, expected_sessions=None
        ))

    def test_snapshot_revalidates_saved_yield_rows_after_refresh_failure(self):
        today = date(2026, 11, 29)
        db = sqlite3.connect(":memory:")
        macro.ensure_schema(db)
        sessions = []
        cursor = today
        while len(sessions) < 10:
            if cursor.weekday() < 5:
                sessions.append(cursor.isoformat())
            cursor -= timedelta(days=1)
        expected_sessions = [date.fromisoformat(observed) for observed in sessions]
        sessions[-1] = sessions[-2]  # A corrupt saved row with a duplicate observation date.
        for index, observed in enumerate(sessions):
            macro.store_observation(db, {
                "indicator": "bond_yield", "reference_period": f"session-{index}",
                "observation_date": observed, "publication_date": observed,
                "value": 7.2 + index / 100, "unit": "% FBIL 10-year G-Sec par yield",
                "source_name": "FBIL GOI Prices including Par Yield",
                "source_url": "https://www.fbil.org.in/", "reading_type": "Market observation",
            }, "2026-11-29T10:00:00+00:00")
        snapshot = macro.build_snapshot(
            db, datetime(2026, 11, 29, tzinfo=timezone.utc), expected_sessions
        )
        self.assertEqual(snapshot["yield_direction"], "Insufficient Data")
        self.assertFalse(snapshot["freshness"]["bond_yield"]["fresh"])
        db.close()

    def test_cached_yield_fallback_requires_and_accepts_matching_archive_sessions(self):
        today = date(2026, 11, 29)
        sessions = []
        cursor = today
        while len(sessions) < 10:
            if cursor.weekday() < 5:
                sessions.append(cursor.isoformat())
            cursor -= timedelta(days=1)
        expected_sessions = [date.fromisoformat(observed) for observed in sessions]
        db = sqlite3.connect(":memory:")
        macro.ensure_schema(db)
        for index, observed in enumerate(sessions):
            macro.store_observation(db, {
                "indicator": "bond_yield", "reference_period": observed,
                "observation_date": observed, "publication_date": observed,
                "value": 7.30 if index < 5 else 7.20,
                "unit": "% FBIL 10-year G-Sec par yield",
                "source_name": "FBIL GOI Prices including Par Yield",
                "source_url": "https://www.fbil.org.in/", "reading_type": "Market observation",
            }, "2026-11-29T10:00:00+00:00")
        valid_snapshot = macro.build_snapshot(
            db, datetime(2026, 11, 29, tzinfo=timezone.utc), expected_sessions
        )
        mismatched_snapshot = macro.build_snapshot(
            db, datetime(2026, 11, 29, tzinfo=timezone.utc), expected_sessions[:-1] + [today - timedelta(days=15)]
        )
        archive_unavailable_snapshot = macro.build_snapshot(
            db, datetime(2026, 11, 29, tzinfo=timezone.utc), expected_yield_sessions=None
        )
        self.assertEqual(valid_snapshot["yield_direction"], "Sustained Rising")
        self.assertTrue(valid_snapshot["freshness"]["bond_yield"]["fresh"])
        self.assertEqual(mismatched_snapshot["yield_direction"], "Insufficient Data")
        self.assertEqual(archive_unavailable_snapshot["yield_direction"], "Insufficient Data")
        db.close()

    def test_rate_confirmation_labels(self):
        rising = macro.nifty_factor_decision(7.8, 54.7, 10, 7.2, 7.3)
        falling = macro.nifty_factor_decision(7.8, 54.7, 10, 7.3, 7.2)
        flat = macro.nifty_factor_decision(7.8, 54.7, 10, 7.2, 7.2)
        missing = macro.nifty_factor_decision(7.8, 54.7, 10, None, None)
        self.assertEqual(rising["Rate Confirmation"], "Confirmed")
        self.assertEqual(falling["Rate Confirmation"], "Conflicting")
        self.assertEqual(flat["Rate Confirmation"], "Unconfirmed")
        self.assertEqual(missing["Rate Confirmation"], "Provisional")
        neutral_inflation = macro.nifty_factor_decision(7.8, 54.7, 5.5, 7.2, 7.3)
        self.assertEqual(neutral_inflation["Rate Confirmation"], "Unconfirmed")

    def test_flash_cannot_overwrite_final_in_sqlite(self):
        db = sqlite3.connect(":memory:")
        macro.ensure_schema(db)
        final = {
            "indicator": "pmi", "reference_period": "2026-10-31",
            "observation_date": "2026-10-31", "publication_date": "2026-11-02",
            "value": 54.7, "unit": "headline manufacturing PMI",
            "source_name": "User-supplied S&P Global PMI release",
            "source_url": "https://www.pmi.spglobal.com/", "reading_type": "Final PMI survey reading",
            "release_type": "Final",
        }
        flash = {**final, "publication_date": "2026-11-03", "value": 56.0,
                 "reading_type": "Flash PMI survey reading", "release_type": "Flash"}
        first_flash = {**flash, "publication_date": "2026-11-01", "value": 53.9}
        macro.store_observation(db, first_flash, "2026-11-01T00:00:00+00:00")
        macro.store_observation(db, final, "2026-11-02T00:00:00+00:00")
        macro.store_observation(db, flash, "2026-11-03T00:00:00+00:00")
        newer_period_flash = {
            **flash, "reference_period": "2026-11-18", "observation_date": "2026-11-18",
            "publication_date": "2026-11-23",
        }
        macro.store_observation(db, newer_period_flash, "2026-11-23T00:00:00+00:00")
        saved = macro.get_latest(db, "pmi")
        self.assertEqual(saved["value"], 54.7)
        self.assertEqual(saved["reading_type"], "Final PMI survey reading")
        self.assertEqual(saved["publication_date"], "2026-11-02")
        self.assertEqual(saved["release_type"], "Final")
        db.close()

    def test_conflicting_pmi_values_for_same_observation_release_and_publication_are_rejected(self):
        content = (
            "observation_date,publication_date,release_type,value\n"
            "2026-10-31,2026-11-02,Final,54.7\n"
            "2026-10-31,2026-11-02,Final,55.1\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "pmi.csv"
            path.write_text(content, encoding="utf-8")
            with patch.dict(os.environ, {"PMI_CSV_PATH": str(path)}):
                with self.assertRaises(ValueError):
                    macro.fetch_authorized_pmi_csv()

    def test_gdp_missing_publication_mapping_fails_safely(self):
        payload = {"data": [{
            "indicator": "GDP Growth Rate", "frequency": "Quarterly", "unit": "%",
            "constant_price": "6.5", "year": "2026-27", "quarter": "Q3",
        }]}
        response = Mock()
        response.json.return_value = payload
        with patch.object(macro, "get", return_value=response), patch.dict(
            os.environ, {"GDP_PUBLICATION_DATE": "", "GDP_SOURCE_URL": ""}
        ):
            with self.assertRaisesRegex(ValueError, "no verified publication date and source URL mapping"):
                macro.fetch_gdp()

    def test_gdp_release_mappings_have_verified_dates_and_source_urls(self):
        expected = {
            ("2025-26", "Q3"): "2026-02-27",
            ("2025-26", "Q4"): "2026-06-05",
            ("2026-27", "Q1"): "2026-08-31",
            ("2026-27", "Q2"): "2026-11-30",
        }
        for quarter, publication_date in expected.items():
            with self.subTest(quarter=quarter):
                release = macro.GDP_RELEASES[quarter]
                self.assertEqual(release["publication_date"], publication_date)
                self.assertIn("pib.gov.in/PressReleasePage.aspx?PRID=", release["source_url"])
        self.assertIn(("2026-27", "Q2"), macro.GDP_RELEASES)

    def test_schema_migration_preserves_existing_macro_history(self):
        db = sqlite3.connect(":memory:")
        db.execute("""
            CREATE TABLE macro_indicator_observations (
                indicator TEXT NOT NULL, reference_period TEXT NOT NULL,
                publication_date TEXT NOT NULL, value REAL NOT NULL, unit TEXT NOT NULL,
                source_name TEXT NOT NULL, source_url TEXT, fetched_at TEXT NOT NULL,
                PRIMARY KEY(indicator,reference_period,source_name)
            )
        """)
        db.execute("""
            INSERT INTO macro_indicator_observations
            VALUES ('gdp','2026-27 Q1','2026-08-31',7.8,'%','MoSPI','https://pib.gov.in/','2026-08-31T00:00:00+00:00')
        """)
        macro.ensure_schema(db)
        saved = macro.get_latest(db, "gdp")
        count = db.execute("SELECT COUNT(*) FROM macro_indicator_observations").fetchone()[0]
        self.assertEqual(count, 1)
        self.assertEqual(saved["value"], 7.8)
        self.assertEqual(saved["reading_type"], "Actual quarterly estimate")
        db.close()

    def test_snapshot_json_schema_and_export_location_are_unchanged(self):
        db = sqlite3.connect(":memory:")
        macro.ensure_schema(db)
        snapshot = macro.build_snapshot(db, datetime(2026, 11, 29, tzinfo=timezone.utc))
        self.assertEqual(set(snapshot), {
            "updated_at", "recommendation", "growth_state", "rates_state", "decision",
            "confidence", "performance_character", "macro_explanation", "disclaimer",
            "thresholds", "freshness_limits_days", "yield_direction", "reason",
            "yield_comparison", "freshness", "indicators",
        })
        self.assertEqual(macro.PUBLIC_JSON, macro.ROOT / "docs" / "macro-momentum.json")
        db.close()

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
        self.assertEqual(item["release_type"], "Final")

    def test_latest_final_is_preferred_over_newer_flash(self):
        content = (
            "observation_date,publication_date,release_type,value\n"
            "2026-09-30,2026-10-02,Final,53.8\n"
            "2026-10-31,2026-11-02,Final,54.7\n"
            "2026-11-18,2026-11-23,Flash,56.0\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "pmi.csv"
            path.write_text(content, encoding="utf-8")
            with patch.dict(os.environ, {"PMI_CSV_PATH": str(path)}):
                item = macro.fetch_authorized_pmi_csv()
        self.assertEqual(item["release_type"], "Final")
        self.assertEqual(item["publication_date"], "2026-11-02")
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
