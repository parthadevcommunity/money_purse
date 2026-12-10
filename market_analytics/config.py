"""Shared configuration constants for market analytics pipelines.

Centralizing these values keeps thresholds, clamp bounds and limits in one
place so experiments and tuning are reproducible instead of scattered as
magic numbers across modules.
"""
from __future__ import annotations

# Growth ranking
GROWTH_MIN_COVERAGE = 0.60
GROWTH_MIN_PEER_COUNT = 5
GROWTH_CLAMP_MAGNITUDE = 200.0  # bounds for growth %, ROE/ROCE and margin metrics

# Momentum
MOMENTUM_MIN_HISTORY_DAYS = 252
"""Minimum price history required before a momentum score is emitted."""
