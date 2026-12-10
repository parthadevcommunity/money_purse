"""Compatibility launcher for the stock trend dashboard."""

from runpy import run_module

run_module("market_analytics.momentum.stock_trend_dashboard", run_name="__main__")
