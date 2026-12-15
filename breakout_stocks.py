"""Compatibility launcher for the breakout stock scanner."""

from runpy import run_module

run_module("market_analytics.momentum.breakout_stocks", run_name="__main__")
