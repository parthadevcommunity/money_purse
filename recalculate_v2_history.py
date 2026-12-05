"""Compatibility launcher for V2 rank recalculation."""
from runpy import run_module

run_module("market_analytics.momentum.recalculate_v2_history", run_name="__main__")
