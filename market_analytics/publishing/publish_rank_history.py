#!/usr/bin/env python3
"""Export saved V2 rank snapshots as static JSON for GitHub Pages."""

from __future__ import annotations

import json
import sqlite3
from bisect import bisect_left
from statistics import mean, median
from pathlib import Path


from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
PUBLIC_DIR = ROOT / "docs"
RANKS_DIR = PUBLIC_DIR / "ranks"
SECTOR_OVERRIDES = {
    "ARTEMISMED": "Healthcare",
    "GUJRAFFIA": "Basic Materials",
    "OLIL": "Industrials",
    "SPECIALITY": "Consumer Cyclical",
    "WILLAMAGOR": "Financial Services",
    "ZAGGLE": "Technology",
    "ZODIAC": "Utilities",
}
SECTOR_INDEXES = {
    "Technology": "^CNXIT", "Financial Services": "NIFTY_FIN_SERVICE.NS",
    "Healthcare": "^CNXPHARMA", "Consumer Defensive": "^CNXFMCG",
    "Consumer Cyclical": "^CNXAUTO", "Industrials": "^CNXINFRA",
    "Basic Materials": "^CNXMETAL", "Energy": "^CNXENERGY",
    "Utilities": "^CNXENERGY", "Communication Services": "^CNXMEDIA",
    "Real Estate": "^CNXREALTY",
}


def select_snapshots(available: list[str], requested: list[str] | None) -> list[str]:
    """Return the stored snapshots to export, validating explicit date filters."""
    if not requested:
        return list(available)
    missing = [value for value in dict.fromkeys(requested) if value not in set(available)]
    if missing:
        raise SystemExit(
            "Requested snapshot date(s) not available: " + ", ".join(missing)
        )
    wanted = set(requested)
    return [value for value in available if value in wanted]


def number(value) -> float | None:
    try:
        parsed = float(str(value).replace("%", "").replace(",", "").strip())
        return parsed if parsed == parsed else None
    except (TypeError, ValueError):
        return None


def boolean(value) -> bool | None:
    if value in (True, 1, "True", "true", "1"):
        return True
    if value in (False, 0, "False", "false", "0"):
        return False
    return None


def split_groups(groups: dict) -> dict:
    sectors, by_cap = {}, {}
    for (sector, cap), value in groups.items():
        if cap is None:
            sectors[sector] = value
        else:
            by_cap.setdefault(sector, {})[cap] = value
    return {"sectors": sectors, "sector_market_caps": by_cap}


def _sector_momentum_for_snapshot(rows: list[dict], index_prices: dict, snapshot_date: str) -> dict:
    sector_tickers = {}
    for row in rows:
        sector = row["Sector"]
        ticker = row["Sector_Index"] or SECTOR_INDEXES.get(sector)
        if sector and sector != "Unclassified" and ticker:
            sector_tickers.setdefault(sector, ticker)

    result = {}
    for sector, ticker in sorted(sector_tickers.items()):
        available = [item for item in index_prices.get(ticker, []) if item[0] <= snapshot_date]
        if len(available) >= 2:
            prior_date, prior_close = available[-2]
            current_date, current_close = available[-1]
            if prior_close:
                result[sector] = {
                    "index": ticker,
                    "change_pct": round((current_close / prior_close - 1) * 100, 2),
                    "from_date": prior_date,
                    "to_date": current_date,
                }
                continue
        result[sector] = {
            "index": ticker,
            "change_pct": None,
            "from_date": None,
            "to_date": None,
        }
    return result


def summarize_snapshot(rows: list[dict]) -> dict:
    score_groups: dict[tuple[str, str | None], list[int]] = {}
    trend_groups: dict[tuple[str, str | None], list[int]] = {}
    returns: dict[str, dict[tuple[str, str | None], list[float]]] = {
        horizon: {} for horizon in ("1M", "3M", "6M")
    }
    universe_returns: dict[str, list[float]] = {key: [] for key in returns}
    cap_universe_returns: dict[str, dict[str, list[float]]] = {
        key: {} for key in returns
    }
    missing_sector = missing_market_cap = 0
    valid_caps = {"Large Cap", "Mid Cap", "Small Cap"}

    def add_group(groups, key, values, value):
        counts = groups.setdefault(key, [0] * len(values))
        counts[value] += 1

    for row in rows:
        sector, cap = row["Sector"], row["Market_Cap"]
        if not sector or sector == "Unclassified":
            missing_sector += 1
            continue
        cap = cap if cap in valid_caps else None
        if cap is None:
            missing_market_cap += 1
        keys = [(sector, None)] + ([(sector, cap)] if cap else [])

        score = number(row.get("Momentum_V2_Score_%"))
        if score is not None:
            for key in keys:
                counts = score_groups.setdefault(key, [0, 0, 0])
                counts[0 if score >= 75 else 1] += 1
                if number(row.get("V2_52W_High")) is None:
                    counts[2] += 1

        above_ema = boolean(row.get("V2_Close_Above_EMA50"))
        ema_bull = boolean(row.get("V2_EMA20_Above_EMA50"))
        if above_ema is not None and ema_bull is not None:
            state = 0 if above_ema and ema_bull else 1 if not above_ema and not ema_bull else 2
            for key in keys:
                add_group(trend_groups, key, (0, 1, 2), state)

        for horizon in returns:
            value = number(row.get(f"Return_{horizon}_%"))
            if value is None:
                continue
            universe_returns[horizon].append(value)
            if cap:
                cap_universe_returns[horizon].setdefault(cap, []).append(value)
            for key in keys:
                returns[horizon].setdefault(key, []).append(value)

    score_summary = {}
    for key, (positive, below, missing_52w) in score_groups.items():
        total = positive + below
        score_summary[key] = {
            "strong_count": positive,
            "below_threshold_count": below,
            "total_count": total,
            "scoreable_52w_count": total - missing_52w,
            "missing_52w_count": missing_52w,
            "strong_pct": round(positive / total * 100, 2) if total else None,
        }

    trend_summary = {}
    for key, (bullish, bearish, neutral) in trend_groups.items():
        total = bullish + bearish + neutral
        trend_summary[key] = {
            "bullish_count": bullish,
            "bearish_count": bearish,
            "neutral_count": neutral,
            "total_count": total,
            "bullish_pct": round(bullish / total * 100, 2) if total else None,
            "bearish_pct": round(bearish / total * 100, 2) if total else None,
            "neutral_pct": round(neutral / total * 100, 2) if total else None,
            "net_breadth": round((bullish - bearish) / total * 100, 2) if total else None,
        }

    relative = {}
    for horizon, groups in returns.items():
        universe_median = median(universe_returns[horizon]) if universe_returns[horizon] else None
        cap_medians = {
            cap: median(values)
            for cap, values in cap_universe_returns[horizon].items() if values
        }
        values = {}
        for key, samples in groups.items():
            sector_median = median(samples)
            benchmark = universe_median if key[1] is None else cap_medians.get(key[1])
            values[key] = {
                "sector_median_pct": round(sector_median, 2),
                "universe_median_pct": round(benchmark, 2) if benchmark is not None else None,
                "relative_strength_pct": round(sector_median - benchmark, 2) if benchmark is not None else None,
                "stock_count": len(samples),
            }
        relative[horizon] = split_groups(values)

    return {
        "trend": {**split_groups(trend_summary), "excluded_missing_sector": missing_sector},
        "strong_score": {**split_groups(score_summary), "excluded_missing_sector": missing_sector},
        "relative_strength": relative,
        "excluded_missing_sector": missing_sector,
        "excluded_missing_market_cap": missing_market_cap,
    }


def summarize_forward_returns(outcomes: list[tuple], sector_map: dict, caps: dict) -> dict:
    grouped: dict[int, dict[tuple[str, str | None], list[float]]] = {}
    universe: dict[int, list[float]] = {}
    cap_universe: dict[int, dict[str, list[float]]] = {}
    for horizon, symbol, return_pct in outcomes:
        if return_pct is None:
            continue
        sector = SECTOR_OVERRIDES.get(symbol, sector_map.get(symbol, (None, None))[0])
        if not sector or sector == "Unclassified":
            continue
        cap = caps.get(symbol)
        cap = cap if cap in ("Large Cap", "Mid Cap", "Small Cap") else None
        value = float(return_pct)
        grouped.setdefault(horizon, {}).setdefault((sector, None), []).append(value)
        universe.setdefault(horizon, []).append(value)
        if cap:
            grouped[horizon].setdefault((sector, cap), []).append(value)
            cap_universe.setdefault(horizon, {}).setdefault(cap, []).append(value)

    result = {}
    for horizon, groups in grouped.items():
        values = {}
        for key, samples in groups.items():
            benchmark_samples = universe[horizon] if key[1] is None else cap_universe.get(horizon, {}).get(key[1], [])
            benchmark = mean(benchmark_samples) if benchmark_samples else None
            sector_mean = mean(samples)
            values[key] = {
                "mean_return_pct": round(sector_mean, 2),
                "median_return_pct": round(median(samples), 2),
                "universe_mean_pct": round(benchmark, 2) if benchmark is not None else None,
                "excess_mean_pct": round(sector_mean - benchmark, 2) if benchmark is not None else None,
                "stock_count": len(samples),
            }
        result[str(horizon)] = split_groups(values)
    return result


def export_rank_history() -> int:
    if not DATABASE.is_file():
        raise SystemExit(f"Database not found: {DATABASE}. Run the scanner first.")

    PUBLIC_DIR.mkdir(exist_ok=True)
    RANKS_DIR.mkdir(exist_ok=True)
    with sqlite3.connect(DATABASE) as connection:
        snapshots = connection.execute(
            "SELECT DISTINCT snapshot_date FROM momentum_rank_history "
            "WHERE model='V2' ORDER BY snapshot_date DESC"
        ).fetchall()
        if not snapshots:
            raise SystemExit("No saved V2 ranks found. Run the scanner first.")
        caps = dict(connection.execute("SELECT symbol,category FROM market_cap_categories"))
        company_names = dict(connection.execute(
            "SELECT symbol,company FROM value_stock_universe WHERE company IS NOT NULL"
        )) if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='value_stock_universe'"
        ).fetchone() else {}
        latest_valuation_periods = dict(connection.execute(
            "SELECT symbol,nse_period_end FROM value_metric_input_inventory WHERE nse_period_end IS NOT NULL"
        )) if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='value_metric_input_inventory'"
        ).fetchone() else {}
        sectors = {
            symbol: (sector, sector_index)
            for symbol, sector, sector_index in connection.execute(
                "SELECT symbol,sector,sector_index FROM stock_classifications"
            )
        } if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_classifications'"
        ).fetchone() else {}
        subsectors = {}
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_classifications'"
        ).fetchone():
            try:
                subsectors = {
                    symbol: subsector
                    for symbol, subsector in connection.execute(
                        "SELECT symbol,subsector FROM stock_classifications"
                    )
                }
            except sqlite3.Error:
                subsectors = {}
        index_prices = {}
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='index_daily_prices'"
        ).fetchone():
            for ticker, trade_date, close in connection.execute(
                "SELECT index_ticker,trade_date,close FROM index_daily_prices "
                "ORDER BY index_ticker,trade_date"
            ):
                index_prices.setdefault(ticker, []).append((trade_date, close))

        daily_closes: dict[str, tuple[list[int], list[float]]] = {}
        for symbol, trade_date, close in connection.execute(
            "SELECT symbol,trade_date,close FROM daily_prices "
            "WHERE close IS NOT NULL ORDER BY symbol,trade_date"
        ):
            dates, closes = daily_closes.setdefault(symbol, ([], []))
            dates.append(int(trade_date.replace("-", "")))
            closes.append(float(close))

        breadth_history = []
        stock_history = {}
        for (snapshot_date,) in snapshots:
            valuation = {}
            valuation_periods = {}
            value_table = None
            for candidate in ("value_factor_scores", "value_provisional_rank_preview"):
                if connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (candidate,)
                ).fetchone() and connection.execute(
                    f"SELECT 1 FROM {candidate} WHERE snapshot_date=? LIMIT 1", (snapshot_date,)
                ).fetchone():
                    value_table = candidate
                    break
            if value_table:
                for symbol, metrics_json, *period in connection.execute(
                    f"SELECT symbol,metrics_json," +
                    ("nse_period_end " if value_table == "value_provisional_rank_preview" else "NULL ") +
                    f"FROM {value_table} WHERE snapshot_date=?", (snapshot_date,)
                ):
                    metrics = json.loads(metrics_json or "{}")
                    valuation[symbol] = metrics
                    if period and period[0]:
                        valuation_periods[symbol] = period[0]
            else:
                for symbol, inputs_json, period_end in connection.execute(
                    "SELECT symbol,inputs_json,nse_period_end FROM value_metric_input_inventory"
                ) if connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='value_metric_input_inventory'"
                ).fetchone() else []:
                    inputs = json.loads(inputs_json or "{}")
                    valuation[symbol] = {"PE": inputs.get("pe"), "EV_EBITDA": inputs.get("ev_ebitda")}
                    valuation_periods[symbol] = period_end
            records = connection.execute(
                "SELECT symbol,rank,score,momentum_status,close,metrics_json "
                "FROM momentum_rank_history WHERE model='V2' AND snapshot_date=? "
                "ORDER BY rank,symbol",
                (snapshot_date,),
            ).fetchall()
            snapshot_key = int(snapshot_date.replace("-", ""))
            rows = []
            for symbol, rank, score, status, close, metrics_json in records:
                metrics = json.loads(metrics_json) if metrics_json else {}
                day_change = None
                price_difference = None
                history = daily_closes.get(symbol)
                if history and close:
                    index = bisect_left(history[0], snapshot_key) - 1
                    if index >= 0 and history[1][index]:
                        previous_close = history[1][index]
                        day_change = round((close / previous_close - 1) * 100, 2)
                        price_difference = round(float(close) - float(previous_close), 2)
                sector, sector_index = sectors.get(symbol, (None, None))
                sector = SECTOR_OVERRIDES.get(symbol, sector)
                if sector in {"Financial Services", "Industrials"}:
                    sector_index = SECTOR_INDEXES.get(sector) or sector_index
                elif sector and not sector_index:
                    sector_index = SECTOR_INDEXES.get(sector) or sector_index
                rows.append({
                    "Rank": rank,
                    "Stock": symbol,
                    "Company_Name": company_names.get(symbol, "") or symbol,
                    "Sector": sector or metrics.get("Sector") or "Unclassified",
                    "Subsector": subsectors.get(symbol, "") or metrics.get("Subsector", "") or "",
                    "Market_Cap": caps.get(symbol, "Unclassified"),
                    "PE": valuation.get(symbol, {}).get("PE", valuation.get(symbol, {}).get("pe")),
                    "EV_EBITDA": valuation.get(symbol, {}).get("EV_EBITDA",
                        valuation.get(symbol, {}).get("ev_ebitda")),
                    "Valuation_Period": valuation_periods.get(symbol) or latest_valuation_periods.get(symbol, ""),
                    "Momentum_V2_Score_%": score,
                    "Momentum_Status": status or metrics.get("Momentum_Status", ""),
                    "Close": close,
                    "Day_Change_%": day_change,
                    "Day_Change": price_difference,
                    "Price_Difference": price_difference,
                    "Return_1M_%": metrics.get("Return_1M_%", ""),
                    "Return_3M_%": metrics.get("Return_3M_%", ""),
                    "Return_6M_%": metrics.get("Return_6M_%", ""),
                    "Sector_Index": sector_index or metrics.get("Sector_Index", ""),
                    "V2_Close_Above_EMA50": metrics.get("V2_Close_Above_EMA50"),
                    "V2_EMA20_Above_EMA50": metrics.get("V2_EMA20_Above_EMA50"),
                    "V2_52W_High": metrics.get("V2_52W_High"),
                })
            for row in rows:
                symbol = row["Stock"]
                entry = stock_history.setdefault(symbol, {
                    "company": row["Company_Name"],
                    "sector": row["Sector"],
                    "market_cap": row["Market_Cap"],
                    "points": [],
                })
                entry["company"] = row["Company_Name"] or entry["company"]
                entry["sector"] = row["Sector"] or entry["sector"]
                entry["market_cap"] = row["Market_Cap"] or entry["market_cap"]
                entry["points"].append({
                    "date": snapshot_date,
                    "rank": row["Rank"],
                    "score": row["Momentum_V2_Score_%"],
                    "close": row["Close"],
                    "day_change": row["Day_Change_%"],
                    "day_change_amount": row["Price_Difference"],
                    "price_difference": row["Price_Difference"],
                    "status": row["Momentum_Status"],
                })
            sector_momentum = _sector_momentum_for_snapshot(rows, index_prices, snapshot_date)
            breadth = summarize_snapshot(rows)
            forward_rows = connection.execute(
                "SELECT horizon,symbol,return_pct FROM rank_forward_outcomes "
                "WHERE model='V2' AND snapshot_date=? AND horizon IN (5,20,60)",
                (snapshot_date,),
            ).fetchall() if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rank_forward_outcomes'"
            ).fetchone() else []
            breadth["forward_returns"] = summarize_forward_returns(
                forward_rows,
                sectors,
                caps,
            )
            breadth_history.append({"snapshot_date": snapshot_date, **breadth})
            payload = {
                "snapshot_date": snapshot_date,
                "rows": rows,
                "sector_momentum": sector_momentum,
                "sector_breadth": breadth,
            }
            (RANKS_DIR / f"{snapshot_date}.json").write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )

    index = {"snapshot_dates": [row[0] for row in snapshots]}
    (PUBLIC_DIR / "ranks-index.json").write_text(
        json.dumps(index, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    (PUBLIC_DIR / "sector-breadth.json").write_text(
        json.dumps({"snapshots": breadth_history}, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    _dates = [row[0] for row in snapshots]
    _date_to_i = {dt: i for i, dt in enumerate(_dates)}
    (PUBLIC_DIR / "stock-momentum-history.json").write_text(
        json.dumps(
            {
                "d": _dates,
                "s": {
                    symbol: [
                        info["company"],
                        info["sector"],
                        info["market_cap"],
                        sorted(
                            [
                                [_date_to_i[p["date"]], p["rank"], p["score"], p["close"], p["day_change"]]
                                for p in info["points"]
                            ],
                            key=lambda point: point[0],
                        ),
                    ]
                    for symbol, info in sorted(stock_history.items())
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ) + "\n",
        encoding="utf-8",
    )
    print(f"Exported {len(snapshots)} V2 rank snapshots to {RANKS_DIR}")
    return len(snapshots)


if __name__ == "__main__":
    export_rank_history()
