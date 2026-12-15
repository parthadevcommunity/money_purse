"""Compatibility launcher for the NSE search app."""

from runpy import run_module

run_module("market_analytics.tools.nse_search_app", run_name="__main__")