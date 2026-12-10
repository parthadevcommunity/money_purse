"""Shared calculations for financial metrics used across ranking models."""

from __future__ import annotations

import math
from typing import TypeAlias

Number: TypeAlias = int | float | None


def calculate_ratio(
    numerator: Number,
    denominator: Number,
    *,
    multiplier: float = 1.0,
    positive_denominator: bool = False,
) -> float | None:
    if numerator is None or denominator is None:
        return None
    try:
        numerator_value = float(numerator)
        denominator_value = float(denominator)
    except (TypeError, ValueError):
        return None
    if (
        not math.isfinite(numerator_value)
        or not math.isfinite(denominator_value)
        or not math.isfinite(multiplier)
        or (positive_denominator and denominator_value <= 0)
        or (not positive_denominator and denominator_value == 0)
    ):
        return None
    result = numerator_value / denominator_value * multiplier
    return result if math.isfinite(result) else None


def average_equity(opening_equity: Number, closing_equity: Number) -> float | None:
    if opening_equity is None or closing_equity is None:
        return None
    try:
        opening = float(opening_equity)
        closing = float(closing_equity)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(opening) or not math.isfinite(closing):
        return None
    return (opening + closing) / 2


def calculate_roe(net_income: Number, average_equity_value: Number) -> float | None:
    # Negative equity is not a meaningful ROE denominator; treat it as missing.
    return calculate_ratio(net_income, average_equity_value, multiplier=100, positive_denominator=True)

def calculate_roce(ebit: Number, capital_employed: Number) -> float | None:
    # Negative capital employed is not a meaningful ROCE denominator.
    return calculate_ratio(ebit, capital_employed, multiplier=100, positive_denominator=True)

def calculate_debt_equity(total_debt: Number, total_equity: Number) -> float | None:
    # Negative equity makes the ratio meaningless (and would rank as "best").
    return calculate_ratio(total_debt, total_equity, positive_denominator=True)


def calculate_growth_rate(current: Number, previous: Number) -> float | None:
    if current is None or previous is None:
        return None
    try:
        current_value = float(current)
        previous_value = float(previous)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(current_value) or not math.isfinite(previous_value):
        return None
    return calculate_ratio(current_value - previous_value, abs(previous_value), multiplier=100)
