"""Compatibility launcher for the momentum dashboard."""
from runpy import run_module

run_module("market_analytics.momentum.momentum_dashboard", run_name="__main__")
