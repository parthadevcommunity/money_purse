#!/usr/bin/env python3
"""Refresh macro observations in the existing SQLite database and export Pages JSON.

GDP uses MoSPI's public e-Sankhyiki API, household inflation uses an RBI IESH
release, and 10-year yields use FBIL's public daily workbook endpoint. PMI is
read only from a user-supplied authorized CSV: S&P Global's release terms
prohibit unauthorized copying or redistribution of its PMI data.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from zipfile import BadZipFile
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "nse_stock_prices.sqlite3"
PUBLIC_JSON = ROOT / "docs" / "macro-momentum.json"
PMI_CSV = ROOT / "data" / "macro" / "pmi.csv"
INDIA_TZ = ZoneInfo("Asia/Kolkata")
HEADERS = {"User-Agent": "MoneyPurseMacroDashboard/1.0 (public economic data refresh)"}

MOSPI_GDP_API = "https://api.mospi.gov.in/api/nas/getNASData"
RBI_IESH_URL = os.getenv(
    "RBI_IESH_URL", "https://www.rbi.org.in/Scripts/PublicationsView.aspx?id=24089"
)
FBIL_ARCHIVE_API = "https://www.fbil.org.in/wasdm/gsec/fetch"
FBIL_WORKBOOK_API = "https://www.fbil.org.in/wasdm/gsec/downloadPublished"

# MoSPI returns reference periods but not the original publication date.
# Verify and add new dates from the MoSPI release note/calendar; never use the
# time this script downloaded the data as a substitute.
GDP_RELEASE_DATES = {("2026-27", "Q1"): "2026-08-31"}
DEFAULT_MAX_AGE_DAYS = {"gdp": 150, "pmi": 60, "inflation": 150, "bond_yield": 10}
DEFAULT_THRESHOLDS = {
    "gdp_up": 6.0, "gdp_down": 5.0, "pmi_expansion": 50.0, "pmi_strong": 55.0,
    "inflation_up": 6.0, "inflation_down": 5.0,
}


def _float_setting(name: str, default: float) -> float:
    value = float(os.getenv(name, default))
    if not 0 <= value <= 100:
        raise ValueError(f"{name} must be between 0 and 100.")
    return value


def _positive_int_setting(name: str, default: int) -> int:
    value = int(os.getenv(name, default))
    if value <= 0:
        raise ValueError(f"{name} must be a positive number of days.")
    return value


MAX_AGE_DAYS = {
    name: _positive_int_setting(f"MACRO_MAX_AGE_{name.upper()}_DAYS", default)
    for name, default in DEFAULT_MAX_AGE_DAYS.items()
}
YIELD_WINDOW_SIZE = 5
YIELD_HISTORY_LOOKBACK_DAYS = _positive_int_setting("MACRO_YIELD_HISTORY_LOOKBACK_DAYS", 31)
THRESHOLDS = {
    "gdp_up": _float_setting("NIFTY_GDP_UP_PCT", DEFAULT_THRESHOLDS["gdp_up"]),
    "gdp_down": _float_setting("NIFTY_GDP_DOWN_PCT", DEFAULT_THRESHOLDS["gdp_down"]),
    "pmi_expansion": _float_setting("NIFTY_PMI_EXPANSION", DEFAULT_THRESHOLDS["pmi_expansion"]),
    "pmi_strong": _float_setting("NIFTY_PMI_STRONG", DEFAULT_THRESHOLDS["pmi_strong"]),
    "inflation_up": _float_setting("NIFTY_INFLATION_UP_PCT", DEFAULT_THRESHOLDS["inflation_up"]),
    "inflation_down": _float_setting("NIFTY_INFLATION_DOWN_PCT", DEFAULT_THRESHOLDS["inflation_down"]),
}
if THRESHOLDS["gdp_down"] >= THRESHOLDS["gdp_up"]:
    raise ValueError("GDP down threshold must be below the GDP up threshold.")
if THRESHOLDS["inflation_down"] >= THRESHOLDS["inflation_up"]:
    raise ValueError("Inflation easing threshold must be below the rate-pressure threshold.")
if THRESHOLDS["pmi_strong"] <= THRESHOLDS["pmi_expansion"]:
    raise ValueError("Strong PMI threshold must be above the expansion threshold.")


def observation_date_for(indicator: str, reference_period: str) -> str | None:
    if indicator in {"pmi", "bond_yield"}:
        try:
            return date.fromisoformat(reference_period).isoformat()
        except ValueError:
            return None
    if indicator == "inflation" and re.fullmatch(r"\d{4}-\d{2}", reference_period):
        year, month = map(int, reference_period.split("-"))
        next_month = date(year + (month == 12), month % 12 + 1, 1)
        return (next_month - timedelta(days=1)).isoformat()
    if indicator == "gdp":
        match = re.fullmatch(r"(\d{4})-(\d{2}) Q([1-4])", reference_period)
        if match:
            fiscal_year, quarter = int(match.group(1)), int(match.group(3))
            month = {1: 6, 2: 9, 3: 12, 4: 3}[quarter]
            year = fiscal_year + (1 if quarter == 4 else 0)
            next_month = date(year + (month == 12), month % 12 + 1, 1)
            return (next_month - timedelta(days=1)).isoformat()
    return None


def get(url: str, **kwargs) -> requests.Response:
    response = requests.get(url, headers=HEADERS, timeout=35, **kwargs)
    response.raise_for_status()
    return response


def fetch_gdp() -> dict:
    payload = get(MOSPI_GDP_API, params={
        "base_year": "2022-23", "series": "Current", "frequency_code": "Quarterly",
        "indicator_code": "22", "Format": "JSON", "limit": 200, "page": 1,
    }).json()
    rows = payload.get("data")
    records = [row for row in (rows or []) if row.get("indicator") == "GDP Growth Rate"
               and row.get("frequency") == "Quarterly" and row.get("unit") == "%"
               and row.get("constant_price") not in (None, "")]
    if not records:
        raise ValueError("MoSPI returned no quarterly real GDP growth rate records.")
    row = max(records, key=lambda item: (item["year"], item["quarter"]))
    publication_date = os.getenv("GDP_PUBLICATION_DATE") or GDP_RELEASE_DATES.get((row["year"], row["quarter"]))
    if not publication_date:
        raise ValueError(f"GDP {row['year']} {row['quarter']} has no verified publication-date mapping.")
    return {
        "indicator": "gdp", "reference_period": f"{row['year']} {row['quarter']}",
        "observation_date": observation_date_for("gdp", f"{row['year']} {row['quarter']}"),
        "publication_date": publication_date, "value": float(row["constant_price"]),
        "unit": "% real GDP growth, year over year",
        "source_name": "MoSPI e-Sankhyiki, quarterly GDP growth",
        "source_url": "https://pib.gov.in/PressReleasePage.aspx?PRID=2304949&lang=1&reg=3",
        "reading_type": "Actual quarterly estimate",
    }


def parse_rbi_publication_date(value: str) -> date:
    for date_format in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            continue
    raise ValueError(f"Could not parse RBI publication date: {value!r}")


def parse_rbi_iesh_page(content: bytes, source_url: str = RBI_IESH_URL) -> dict:
    soup = BeautifulSoup(content, "html.parser")
    text = soup.get_text(" ", strip=True)
    if "Households’ Inflation Expectations Survey" not in text and "Households' Inflation Expectations Survey" not in text:
        raise ValueError("Configured RBI page is not an IESH release.")
    release = re.search(r"Date\s*:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})", text)
    if not release:
        raise ValueError("Could not read the RBI release date.")
    publication_date = parse_rbi_publication_date(release.group(1)).isoformat()
    table = next((table for table in soup.find_all("table")
                  if "Table 3:" in table.get_text(" ", strip=True)
                  and "Household Inflation Expectations" in table.get_text(" ", strip=True)
                  and "One Year Ahead" in table.get_text(" ", strip=True)), None)
    if table is None:
        raise ValueError("Expected RBI Table 3 was not found.")
    observations = []
    for row in table.find_all("tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
        # Table 3 has one period cell followed by 12 estimate/SE cells. Require
        # the known shape so a layout change cannot silently shift cells[-2].
        if len(cells) != 13 or not re.fullmatch(r"[A-Za-z]{3}-\d{2}", cells[0]):
            continue
        period = datetime.strptime(cells[0], "%b-%y").strftime("%Y-%m")
        # Table 3 groups each horizon as mean estimate/SE then median
        # estimate/SE. The second-from-last entry is the one-year median.
        try:
            value = float(cells[-2])
        except ValueError:
            continue
        if not 0 <= value <= 100:
            continue
        observations.append((period, value))
    if not observations:
        raise ValueError("Could not parse RBI median one-year-ahead expectation from Table 3.")
    period, value = max(observations)
    return {
        "indicator": "inflation", "reference_period": period, "publication_date": publication_date,
        "observation_date": observation_date_for("inflation", period),
        "value": value, "unit": "% median household inflation expectation, one year ahead",
        "source_name": "RBI Inflation Expectations Survey of Households (IESH)", "source_url": source_url,
        "reading_type": "Household survey estimate",
    }


def fetch_inflation() -> dict:
    response = get(RBI_IESH_URL)
    return parse_rbi_iesh_page(response.content, RBI_IESH_URL)


def fetch_fbil_yields() -> list[dict]:
    archive = get(FBIL_ARCHIVE_API, params={"authenticated": "false"}).json()
    dates = sorted({
        date.fromisoformat(str(row["processRunDate"])[:10])
        for row in archive if row.get("processRunDate")
    }, reverse=True)
    if not dates:
        raise ValueError("FBIL returned no available workbook dates.")
    latest = max(dates)
    observations = []
    expected_sessions = [observed for observed in dates
                         if 0 <= (latest - observed).days < YIELD_HISTORY_LOOKBACK_DAYS]
    expected_sessions = expected_sessions[:2 * YIELD_WINDOW_SIZE]
    if len(expected_sessions) < 2 * YIELD_WINDOW_SIZE:
        raise ValueError(f"FBIL archive lists only {len(expected_sessions)} sessions in the lookback; 10 are required.")
    for observed in expected_sessions:
        try:
            content = get(FBIL_WORKBOOK_API, params={"date": observed.isoformat()}).content
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except requests.HTTPError as error:
            if error.response is not None and error.response.status_code in {404, 410}:
                raise ValueError(f"FBIL archive listed {observed}, but its workbook is unavailable.") from error
            raise
        except (InvalidFileException, BadZipFile, ValueError, OSError) as error:
            raise ValueError(f"FBIL archive listed {observed}, but its workbook could not be read.") from error
        if "Par Yield" not in workbook.sheetnames:
            raise ValueError(f"FBIL workbook for {observed} has no Par Yield sheet.")
        value = None
        for row in workbook["Par Yield"].iter_rows(min_row=6, values_only=True):
            try:
                if abs(float(row[0]) - 10.0) < 1e-9:
                    value = float(row[1])  # YTM % p.a. on the semi-annual basis
                    break
            except (TypeError, ValueError, IndexError):
                continue
        if value is None:
            raise ValueError(f"FBIL workbook for {observed} has no 10-year par yield.")
        observations.append({
            "indicator": "bond_yield", "reference_period": observed.isoformat(), "publication_date": observed.isoformat(),
            "observation_date": observed.isoformat(),
            "value": value, "unit": "% FBIL 10-year G-Sec par yield, semi-annual basis",
            "source_name": "FBIL GOI Prices including Par Yield", "source_url": "https://www.fbil.org.in/",
            "reading_type": "Market observation",
        })
    observations.sort(key=lambda item: item["observation_date"], reverse=True)
    return observations


def fetch_authorized_pmi_csv() -> dict | None:
    """Read PMI only from a user-supplied licensed file; never scrape S&P data."""
    path = Path(os.getenv("PMI_CSV_PATH", str(PMI_CSV)))
    if not path.exists():
        return None
    with path.open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        return None
    required = {"observation_date", "publication_date", "release_type", "value"}
    if not {str(key).lower().strip() for key in rows[0]}.issuperset(required):
        raise ValueError("PMI CSV must contain observation_date,publication_date,release_type,value columns.")
    valid = []
    for row in rows:
        normalized = {str(key).lower().strip(): value for key, value in row.items()}
        try:
            observed = date.fromisoformat(normalized["observation_date"].strip())
            published = date.fromisoformat(normalized["publication_date"].strip())
            value = float(normalized["value"])
        except (ValueError, TypeError, KeyError):
            continue
        release_type = normalized["release_type"].strip().title()
        if release_type not in {"Flash", "Final"}:
            continue
        valid.append((observed, 1 if release_type == "Final" else 0, published, value, release_type))
    if not valid:
        return None
    observed, _release_priority, published, value, release_type = max(valid)
    return {
        "indicator": "pmi", "reference_period": observed.isoformat(),
        "observation_date": observed.isoformat(),
        "publication_date": published.isoformat(), "value": value,
        "unit": "headline manufacturing PMI", "source_name": "User-supplied S&P Global PMI release",
        "source_url": "https://www.pmi.spglobal.com/Public/Release/PressReleases",
        "reading_type": f"{release_type} PMI survey reading",
    }


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS macro_indicator_observations (
            indicator TEXT NOT NULL, reference_period TEXT NOT NULL, publication_date TEXT NOT NULL,
            observation_date TEXT, reading_type TEXT NOT NULL DEFAULT 'Observed',
            value REAL NOT NULL, unit TEXT NOT NULL, source_name TEXT NOT NULL, source_url TEXT,
            fetched_at TEXT NOT NULL, PRIMARY KEY(indicator,reference_period,source_name)
        );
        CREATE INDEX IF NOT EXISTS idx_macro_indicator_latest
            ON macro_indicator_observations(indicator,publication_date);
        CREATE TABLE IF NOT EXISTS macro_factor_decisions (
            decision_date TEXT PRIMARY KEY, computed_at TEXT NOT NULL, growth_state TEXT NOT NULL,
            rates_state TEXT NOT NULL, yield_direction TEXT NOT NULL, recommendation TEXT NOT NULL,
            reason TEXT NOT NULL, inputs_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS macro_refresh_log (
            refresh_id INTEGER PRIMARY KEY AUTOINCREMENT, refreshed_at TEXT NOT NULL,
            indicator TEXT NOT NULL, status TEXT NOT NULL, detail TEXT
        );
    """)
    columns = {row[1] for row in db.execute("PRAGMA table_info(macro_indicator_observations)")}
    if "observation_date" not in columns:
        db.execute("ALTER TABLE macro_indicator_observations ADD COLUMN observation_date TEXT")
    if "reading_type" not in columns:
        db.execute("ALTER TABLE macro_indicator_observations ADD COLUMN reading_type TEXT NOT NULL DEFAULT 'Observed'")
    # Backfill metadata for observations written before these columns existed.
    # These feeds provide actual readings/survey results, not forecasts.
    legacy_types = {
        "gdp": "Actual quarterly estimate",
        "inflation": "Household survey estimate",
        "bond_yield": "Market observation",
    }
    for indicator, reading_type in legacy_types.items():
        db.execute("""
            UPDATE macro_indicator_observations SET reading_type=?
            WHERE indicator=? AND reading_type='Observed'
        """, (reading_type, indicator))
    missing_dates = db.execute("""
        SELECT indicator,reference_period FROM macro_indicator_observations
        WHERE observation_date IS NULL
    """).fetchall()
    for indicator, reference_period in missing_dates:
        observed = observation_date_for(indicator, reference_period)
        if observed:
            db.execute("""
                UPDATE macro_indicator_observations SET observation_date=?
                WHERE indicator=? AND reference_period=? AND observation_date IS NULL
            """, (observed, indicator, reference_period))


def store_observation(db: sqlite3.Connection, item: dict, fetched_at: str) -> None:
    db.execute("""
        INSERT INTO macro_indicator_observations
            (indicator,reference_period,publication_date,observation_date,reading_type,value,unit,source_name,source_url,fetched_at)
        VALUES (:indicator,:reference_period,:publication_date,:observation_date,:reading_type,:value,:unit,:source_name,:source_url,:fetched_at)
        ON CONFLICT(indicator,reference_period,source_name) DO UPDATE SET
            publication_date=excluded.publication_date,observation_date=excluded.observation_date,
            reading_type=excluded.reading_type,value=excluded.value,unit=excluded.unit,
            source_url=excluded.source_url,fetched_at=excluded.fetched_at
    """, {"reading_type": "Observed", **item, "fetched_at": fetched_at})


def get_latest(db: sqlite3.Connection, indicator: str) -> dict | None:
    row = db.execute("""
        SELECT indicator,reference_period,observation_date,publication_date,value,unit,source_name,source_url,reading_type
        FROM macro_indicator_observations WHERE indicator=?
        ORDER BY publication_date DESC,reference_period DESC LIMIT 1
    """, (indicator,)).fetchone()
    keys = ("indicator", "reference_period", "observation_date", "publication_date", "value", "unit", "source_name", "source_url", "reading_type")
    return dict(zip(keys, row)) if row else None


def is_fresh(publication_date: str | None, today: date, max_age_days: int) -> tuple[bool, int | None]:
    if not publication_date:
        return False, None
    try:
        age_days = (today - date.fromisoformat(publication_date)).days
    except ValueError:
        return False, None
    return 0 <= age_days <= max_age_days, age_days


def classify_growth(gdp: float | None, pmi: float | None) -> dict:
    gdp_signal = None if gdp is None else 1 if gdp >= THRESHOLDS["gdp_up"] else -1 if gdp <= THRESHOLDS["gdp_down"] else 0
    pmi_signal = None if pmi is None else 1 if pmi > THRESHOLDS["pmi_expansion"] else -1 if pmi < THRESHOLDS["pmi_expansion"] else 0
    if pmi is None:
        pmi_interpretation = "Unavailable"
    elif pmi > THRESHOLDS["pmi_strong"]:
        pmi_interpretation = "Strong expansion"
    elif pmi > THRESHOLDS["pmi_expansion"]:
        pmi_interpretation = "Expansion"
    elif pmi < THRESHOLDS["pmi_expansion"]:
        pmi_interpretation = "Slowdown"
    else:
        pmi_interpretation = "Neutral"

    if gdp_signal is None or pmi_signal is None:
        growth = "Insufficient Data"
    elif gdp_signal == 1 and pmi_signal == 1:
        growth = "Up"
    elif gdp_signal == -1 and pmi_signal == -1:
        growth = "Down"
    else:
        growth = "Mixed / Neutral"
    return {"GDP Signal": gdp_signal, "PMI Signal": pmi_signal,
            "PMI Interpretation": pmi_interpretation, "Growth Environment": growth}


def classify_inflation(inflation: float | None) -> int | None:
    if inflation is None:
        return None
    if inflation > THRESHOLDS["inflation_up"]:
        return 1
    if inflation < THRESHOLDS["inflation_down"]:
        return -1
    return 0


def classify_yield_trend(previous_average: float | None, latest_average: float | None) -> int | None:
    if previous_average is None or latest_average is None:
        return None
    return 1 if latest_average > previous_average else -1 if latest_average < previous_average else 0


def classify_rates(inflation_signal: int | None, yield_signal: int | None) -> str:
    if inflation_signal is None:
        return "Insufficient Data"
    if inflation_signal == 1 and yield_signal is None:
        return "Provisionally Up"
    if yield_signal is None:
        return "Insufficient Data"
    if inflation_signal == 1 and yield_signal == 1:
        return "Up"
    if inflation_signal == -1 and yield_signal == -1:
        return "Down"
    return "Mixed / Neutral"


def factor_from_matrix(growth: str, rates: str) -> str:
    matrix = {
        ("Up", "Up"): "Value",
        ("Up", "Down"): "Momentum",
        ("Down", "Down"): "Quality",
    }
    return matrix.get((growth, rates), "No confirmed recommendation")


def nifty_factor_decision(
    gdp: float | None,
    pmi: float | None,
    inflation: float | None,
    yield_previous_average: float | None,
    yield_current_average: float | None,
) -> dict:
    """Apply configured thresholds, sustained-yield classification, and factor rules."""
    growth = classify_growth(gdp, pmi)
    inflation_signal = classify_inflation(inflation)
    yield_signal = classify_yield_trend(yield_previous_average, yield_current_average)
    rates = classify_rates(inflation_signal, yield_signal)
    matrix_rates = "Up" if rates == "Provisionally Up" else rates
    factor = factor_from_matrix(growth["Growth Environment"], matrix_rates)

    # Rising yields plus high inflation confirm Rates Up and therefore Value.
    # Keep the selection provisional only when the yield trend is flat or missing.
    provisional_value = (
        growth["Growth Environment"] == "Up"
        and inflation_signal == 1
        and yield_signal in (None, 0)
    )
    if provisional_value:
        factor = "Provisional Value"

    rate_confirmation = (
        "Provisional" if rates == "Provisionally Up"
        else "Confirmed" if rates in {"Up", "Down"}
        else "Conflicting" if inflation_signal is not None and yield_signal is not None and inflation_signal != yield_signal
        else "Unconfirmed"
    )
    return {
        **growth,
        "Inflation Signal": inflation_signal,
        "Bond Yield Signal": yield_signal,
        "Interest Rate Environment": rates,
        "Rate Confirmation": rate_confirmation,
        "Primary Factor": factor,
    }


PERFORMANCE_CHARACTER = {
    "Momentum": "Best for bull runs.",
    "Value": "Shines in recoveries.",
    "Quality": "Steadies portfolios in down or uncertain phases.",
}
DISCLAIMER = "This tool is for educational and informational purposes only. Please conduct your own research before making any investment decisions."


def confidence_for(recommendation: str, freshness: dict, decision: dict) -> dict:
    if recommendation == "Provisional Value":
        return {"level": "Moderate", "explanation": "Growth and inflation support Value, but the framework's provisional override prevents a fully confirmed pick."}
    if recommendation in PERFORMANCE_CHARACTER and all(item["fresh"] for item in freshness.values()) and decision["Rate Confirmation"] == "Confirmed":
        return {"level": "High", "explanation": "All required readings are fresh and the growth, inflation, and yield signals satisfy the decision rules."}
    return {"level": "Low", "explanation": "Signals are mixed, insufficient, or missing/stale, so no factor is confirmed."}


def macro_explanations(indicators: dict, freshness: dict, decision: dict, yield_direction: str,
                       yield_comparison: dict) -> dict:
    explanations = {}
    for name, label in (("gdp", "GDP"), ("pmi", "PMI"), ("inflation", "Inflation expectation"), ("bond_yield", "10-year yield")):
        item = indicators.get(name)
        if item is None:
            explanations[name] = f"{label}: unavailable; excluded from signals."
            continue
        if not freshness[name]["fresh"]:
            explanations[name] = f"{label}: {item['value']} from {item.get('reference_period')}; stale and excluded from signals."
            continue
        value = float(item["value"])
        if name == "gdp":
            interp = f"positive at or above {THRESHOLDS['gdp_up']:g}%" if decision["GDP Signal"] == 1 else f"negative at or below {THRESHOLDS['gdp_down']:g}%" if decision["GDP Signal"] == -1 else "in the neutral range"
            explanations[name] = f"GDP {value:.2f}% ({item.get('reference_period')}) is {interp}."
        elif name == "pmi":
            explanations[name] = f"PMI {value:.1f} ({item.get('reference_period')}) indicates {decision['PMI Interpretation'].lower()}; >{THRESHOLDS['pmi_strong']:g} is strong expansion."
        elif name == "inflation":
            interp = "rate pressure" if decision["Inflation Signal"] == 1 else "easing pressure" if decision["Inflation Signal"] == -1 else "neutral pressure"
            explanations[name] = f"One-year household inflation expectation {value:.2f}% ({item.get('reference_period')}) signals {interp}."
        else:
            prev_avg, latest_avg = yield_comparison.get("previous_window_average"), yield_comparison.get("latest_window_average")
            trend = f"5-session averages {prev_avg:.3f}% → {latest_avg:.3f}% ({yield_direction.lower()})" if prev_avg is not None and latest_avg is not None else yield_direction
            explanations[name] = f"Latest 10-year par yield is {value:.3f}%; {trend}."
    return explanations


def build_snapshot(db: sqlite3.Connection, timestamp: datetime) -> dict:
    today = timestamp.astimezone(INDIA_TZ).date()
    indicators = {name: get_latest(db, name) for name in ("gdp", "pmi", "inflation", "bond_yield")}
    freshness = {}
    for name, item in indicators.items():
        is_recent, age = is_fresh(item["publication_date"] if item else None, today, MAX_AGE_DAYS[name])
        freshness[name] = {"age_days": age, "max_age_days": MAX_AGE_DAYS[name],
                           "fresh": is_recent, "status": "Fresh" if is_recent else "Missing / stale"}

    count = 2 * YIELD_WINDOW_SIZE
    recent_yields = db.execute("""
        SELECT publication_date,observation_date,value,unit,source_name
        FROM macro_indicator_observations WHERE indicator='bond_yield'
        ORDER BY publication_date DESC LIMIT ?
    """, (count,)).fetchall()
    latest_yield_age = freshness["bond_yield"]["age_days"]
    unique_dates = len({row[0] for row in recent_yields}) == count
    same_series = len({(row[3], row[4]) for row in recent_yields}) == 1 if recent_yields else False
    fresh_yield_trend = (
        len(recent_yields) == count and unique_dates and same_series
        and freshness["bond_yield"]["fresh"]
    )
    freshness["bond_yield"]["fresh"] = fresh_yield_trend
    freshness["bond_yield"]["status"] = "Fresh" if fresh_yield_trend else "Missing / stale"

    yield_direction = "Insufficient Data"
    previous_yield_average = current_yield_average = None
    if fresh_yield_trend:
        current_yield_average = mean(float(row[2]) for row in recent_yields[:YIELD_WINDOW_SIZE])
        previous_yield_average = mean(float(row[2]) for row in recent_yields[YIELD_WINDOW_SIZE:count])
        trend_signal = classify_yield_trend(previous_yield_average, current_yield_average)
        yield_direction = "Sustained Rising" if trend_signal == 1 else "Sustained Falling" if trend_signal == -1 else "Flat"

    usable = lambda name: indicators[name]["value"] if freshness[name]["fresh"] else None
    decision = nifty_factor_decision(
        usable("gdp"), usable("pmi"), usable("inflation"), previous_yield_average, current_yield_average
    )
    growth = decision["Growth Environment"]
    rates = decision["Interest Rate Environment"]
    recommendation = decision["Primary Factor"]

    for name, item in indicators.items():
        if item:
            item["observation_period"] = item["reference_period"]
            item["observation_date"] = item.get("observation_date") or observation_date_for(name, item["reference_period"])
            item["source"] = item["source_name"]

    yield_comparison = {
        "sessions_per_window": YIELD_WINDOW_SIZE,
        "previous_window_average": previous_yield_average,
        "latest_window_average": current_yield_average,
        "observations": len(recent_yields),
        "series": "FBIL 10-year G-Sec par yield, semi-annual basis",
    }
    reasons = []
    missing = [name for name, fresh in freshness.items() if not fresh["fresh"]]
    if "pmi" in missing:
        reasons.append("No fresh licensed PMI CSV; PMI data is not scraped or republished.")
    if "gdp" in missing:
        reasons.append("GDP is missing, stale, or has no verified publication date.")
    if "inflation" in missing:
        reasons.append("RBI one-year household inflation expectation is missing or stale.")
    if "bond_yield" in missing:
        reasons.append(f"{count} fresh FBIL observations from the same series are required for the two five-session averages.")
    if not missing and growth == "Mixed / Neutral":
        reasons.append("GDP and PMI do not agree on a supported growth direction.")
    if not missing and rates == "Mixed / Neutral":
        reasons.append("Inflation and the sustained 10-year yield trend conflict or include a neutral signal.")
    if recommendation == "Provisional Value":
        reasons.append("Growth is Up and inflation pressure is positive; the specified override keeps Value provisional because yields are not confirmed as sustainably falling.")
    if recommendation == "No confirmed recommendation" and not reasons:
        reasons.append("The signal combination does not select a factor in the decision matrix.")
    if recommendation in PERFORMANCE_CHARACTER:
        reasons.append(f"{growth} growth and {rates} rates map to {recommendation}.")

    confidence = confidence_for(recommendation, freshness, decision)
    explanations = macro_explanations(indicators, freshness, decision, yield_direction, yield_comparison)
    snapshot = {
        "updated_at": timestamp.astimezone(INDIA_TZ).isoformat(timespec="seconds"),
        "recommendation": recommendation, "growth_state": growth, "rates_state": rates,
        "decision": decision, "confidence": confidence,
        "performance_character": PERFORMANCE_CHARACTER.get(recommendation),
        "macro_explanation": explanations, "disclaimer": DISCLAIMER,
        "thresholds": THRESHOLDS, "freshness_limits_days": MAX_AGE_DAYS,
        "yield_direction": yield_direction, "reason": " ".join(reasons),
        "yield_comparison": yield_comparison,
        "freshness": freshness, "indicators": indicators,
    }
    db.execute("""
        INSERT INTO macro_factor_decisions
            (decision_date,computed_at,growth_state,rates_state,yield_direction,recommendation,reason,inputs_json)
        VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(decision_date) DO UPDATE SET
            computed_at=excluded.computed_at,growth_state=excluded.growth_state,
            rates_state=excluded.rates_state,yield_direction=excluded.yield_direction,
            recommendation=excluded.recommendation,reason=excluded.reason,inputs_json=excluded.inputs_json
    """, (today.isoformat(), snapshot["updated_at"], growth, rates, yield_direction, recommendation,
          snapshot["reason"], json.dumps({"freshness": freshness, "indicators": indicators}, separators=(",", ":"))))
    return snapshot


def refresh_and_export() -> dict:
    if not DATABASE.exists():
        raise SystemExit(f"Existing database not found: {DATABASE}")
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    fetchers = [("gdp", fetch_gdp), ("inflation", fetch_inflation),
                ("bond_yield", fetch_fbil_yields), ("pmi", fetch_authorized_pmi_csv)]
    with sqlite3.connect(DATABASE) as db:
        ensure_schema(db)
        for name, fetcher in fetchers:
            try:
                result = fetcher()
                items = result if isinstance(result, list) else ([result] if result else [])
                for item in items:
                    store_observation(db, item, fetched_at)
                status = "saved" if items else "not supplied"
                detail = f"Saved {len(items)} observation(s)" if items else "No authorized PMI CSV supplied"
            except Exception as error:
                status, detail = "error", f"{type(error).__name__}: {error}"
            db.execute("INSERT INTO macro_refresh_log(refreshed_at,indicator,status,detail) VALUES (?,?,?,?)",
                       (fetched_at, name, status, detail))
            print(f"{name}: {status} — {detail}")
        snapshot = build_snapshot(db, datetime.now(timezone.utc))
        db.commit()
    PUBLIC_JSON.parent.mkdir(parents=True, exist_ok=True)
    PUBLIC_JSON.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Wrote {PUBLIC_JSON.relative_to(ROOT)} ({snapshot['recommendation']}).")
    return snapshot


if __name__ == "__main__":
    refresh_and_export()
