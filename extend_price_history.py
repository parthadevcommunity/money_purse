"""Compatibility launcher for price-history extension."""
from runpy import run_module

run_module("market_analytics.momentum.extend_price_history", run_name="__main__")
