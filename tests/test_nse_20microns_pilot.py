"""Opt-in read-only integration check for one NSE filing.

Run with RUN_NSE_LIVE_TESTS=1 python3 -m unittest tests.test_nse_20microns_pilot
This fetches the public NSE rendered filing page. It does not write to SQLite.
"""

from __future__ import annotations

import os
import re
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path

import requests
from bs4 import BeautifulSoup


FILING_URL = (
    "https://nsearchives.nseindia.com/corporate/ixbrl/"
    "INTEGRATED_FILING_INDAS_205435_28102026153751_iXBRL_WEB.html"
)
RELIANCE_FILING_URL = (
    "https://nsearchives.nseindia.com/corporate/ixbrl/"
    "INTEGRATED_FILING_INDAS_207709_30102026213255_iXBRL_WEB.html"
)
ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "nse_stock_prices.sqlite3"
EXPECTED = {
    "Net cash flows from (used in) operating activities": Decimal("2452.08"),
    "Purchase of property, plant and equipment": Decimal("3133.04"),
    "Borrowings, current": Decimal("13284.67"),
    "Borrowings, non-current": Decimal("1206.00"),
    "Total equity": Decimal("51454.99"),
    "Cash and cash equivalents": Decimal("2626.41"),
    "Paid-up equity share capital": Decimal("1764.33"),
    "Face value of equity share capital": Decimal("5"),
}


def _number(text: str) -> Decimal | None:
    cleaned = text.strip().replace(",", "")
    if not cleaned or cleaned.lower() in {"null", "-", "—"}:
        return None
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("() ")
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", cleaned):
        return None
    value = Decimal(cleaned)
    return -value if negative else value


def parse_rendered_rows(html: str) -> dict[str, list[Decimal]]:
    """Read label/value rows from NSE's human-readable HTML tables."""
    soup = BeautifulSoup(html, "html.parser")
    rows: dict[str, list[Decimal]] = {}
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if len(cells) < 2:
            continue
        texts = [" ".join(cell.get_text(" ", strip=True).split()) for cell in cells]
        # NSE rows may start with an empty or numbered sequence column.
        label_index = next((i for i, text in enumerate(texts)
                            if text and not re.fullmatch(r"\(?[A-Za-z0-9]+\)?", text)), None)
        if label_index is None:
            continue
        label = texts[label_index]
        value_cells = cells[label_index + 1:]
        values = [parsed for cell in value_cells
                  if (parsed := _number(cell.get_text(" ", strip=True))) is not None]
        if label and values:
            rows[label] = values
    return rows


class RenderedFilingParserTests(unittest.TestCase):
    def test_reads_nse_label_value_rows_with_sequence_columns(self):
        html = """<table>
          <tr><td></td><td>Net cash flows from (used in) operating activities</td><td>2,452.08</td></tr>
          <tr><td>1</td><td>Borrowings, current</td><td>13,284.67</td></tr>
          <tr><td></td><td>FCF sample</td><td>(680.96)</td></tr>
        </table>"""
        rows = parse_rendered_rows(html)
        self.assertEqual(rows["Net cash flows from (used in) operating activities"], [Decimal("2452.08")])
        self.assertEqual(rows["Borrowings, current"], [Decimal("13284.67")])
        self.assertEqual(rows["FCF sample"], [Decimal("-680.96")])


@unittest.skipUnless(os.environ.get("RUN_NSE_LIVE_TESTS") == "1", "set RUN_NSE_LIVE_TESTS=1 for the public NSE fetch")
class NSE20MicronsPilotTests(unittest.TestCase):
    def test_latest_pilot_filing_exposes_required_financial_inputs(self):
        response = requests.get(
            FILING_URL,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MoneyPurseReadOnlyPilot/1.0)"},
            timeout=30,
        )
        response.raise_for_status()
        rows = parse_rendered_rows(response.text)

        missing = sorted(set(EXPECTED) - set(rows))
        self.assertFalse(missing, f"NSE filing rows not found: {missing}")
        for label, expected in EXPECTED.items():
            self.assertIn(expected, rows[label], f"Unexpected NSE value for {label}: {rows[label]}")

        # Cash flow is six-month YTD; amounts are reported in ₹ lakh.
        ocf = rows["Net cash flows from (used in) operating activities"][0]
        capex = rows["Purchase of property, plant and equipment"][0]
        debt = rows["Borrowings, current"][0] + rows["Borrowings, non-current"][0]
        equity = rows["Total equity"][0]
        cash = rows["Cash and cash equivalents"][0]
        fcf = ocf - capex
        debt_equity = debt / equity

        # Paid-up capital / face value implies shares, but NSE reports capital
        # rounded to lakhs; this is not a substitute for an exact share count.
        implied_shares = (
            rows["Paid-up equity share capital"][0] * Decimal("100000")
            / rows["Face value of equity share capital"][0]
        )

        # Reuse the most recent close already cached by the Momentum pipeline.
        # mode=ro guarantees this pilot cannot create or modify the production DB.
        with sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True) as db:
            price_row = db.execute(
                "SELECT trade_date,close FROM daily_prices "
                "WHERE symbol=? AND close IS NOT NULL ORDER BY trade_date DESC LIMIT 1",
                ("20MICRONS",),
            ).fetchone()
        self.assertIsNotNone(price_row, "No cached Momentum close exists for 20MICRONS")
        price_date, price = price_row
        price = Decimal(str(price))
        market_cap_crore = price * implied_shares / Decimal("10000000")
        debt_crore = debt / Decimal("100")
        cash_crore = cash / Decimal("100")
        enterprise_value_crore = market_cap_crore + debt_crore - cash_crore
        fcf_crore = fcf / Decimal("100")
        ocf_crore = ocf / Decimal("100")
        six_month_fcf_yield_pct = fcf_crore / market_cap_crore * Decimal("100")
        six_month_ocf_ev_yield_pct = ocf_crore / enterprise_value_crore * Decimal("100")

        self.assertEqual(fcf, Decimal("-680.96"))
        self.assertAlmostEqual(float(debt_equity), 0.2816, places=4)
        self.assertEqual(implied_shares, Decimal("35286600"))
        print({
            "symbol": "20MICRONS",
            "filing_url": FILING_URL,
            "period_end": "2026-09-30",
            "basis": "consolidated, unaudited, six-month YTD; ₹ lakh",
            "operating_cash_flow_lakh": str(ocf),
            "capex_lakh": str(capex),
            "fcf_lakh": str(fcf),
            "debt_lakh": str(debt),
            "equity_lakh": str(equity),
            "cash_lakh": str(rows["Cash and cash equivalents"][0]),
            "debt_equity": str(debt_equity.quantize(Decimal("0.001"))),
            "implied_shares_approx": str(implied_shares),
            "price_source": "daily_prices Momentum cache",
            "price_date": price_date,
            "price": str(price),
            "market_cap_crore_approx": str(market_cap_crore.quantize(Decimal("0.01"))),
            "enterprise_value_crore_approx": str(enterprise_value_crore.quantize(Decimal("0.01"))),
            "six_month_fcf_yield_pct_approx": str(six_month_fcf_yield_pct.quantize(Decimal("0.01"))),
            "six_month_ocf_ev_yield_pct_approx": str(six_month_ocf_ev_yield_pct.quantize(Decimal("0.01"))),
            "yield_note": "six-month YTD yields only; use TTM flows for comparable annual yields",
        })

    def test_reliance_filing_uses_the_same_generic_row_parser(self):
        response = requests.get(
            RELIANCE_FILING_URL,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MoneyPurseReadOnlyPilot/1.0)"},
            timeout=30,
        )
        response.raise_for_status()
        rows = parse_rendered_rows(response.text)

        expected = {
            "Net cash flows from (used in) operating activities": Decimal("9305500.00"),
            "Purchase of property, plant and equipment": Decimal("5281300.00"),
            "Borrowings, current": Decimal("9520800.00"),
            "Borrowings, non-current": Decimal("28974400.00"),
            "Total equity": Decimal("113264800.00"),
            "Cash and cash equivalents": Decimal("18172300.00"),
        }
        missing = sorted(set(expected) - set(rows))
        self.assertFalse(missing, f"NSE RELIANCE filing rows not found: {missing}")
        for label, value in expected.items():
            self.assertIn(value, rows[label], f"Unexpected RELIANCE value for {label}: {rows[label]}")
        print({
            "symbol": "RELIANCE",
            "filing_url": RELIANCE_FILING_URL,
            "period_end": "2026-09-30",
            "basis": "consolidated, unaudited, six-month YTD; ₹ lakh",
            "parsed_rows": len(rows),
            "checks_passed": sorted(expected),
        })


if __name__ == "__main__":
    unittest.main()
