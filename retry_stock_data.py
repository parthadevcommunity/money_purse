"""Compatibility launcher for the momentum retry utility."""
from runpy import run_module

run_module("market_analytics.momentum.retry_stock_data", run_name="__main__")
