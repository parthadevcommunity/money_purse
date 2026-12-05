"""Compatibility launcher for the Growth NSE gap scanner."""
from runpy import run_module

run_module("market_analytics.growth.growth_nse_gap_scan", run_name="__main__")
