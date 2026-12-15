"""Compatibility launcher for the NSE search index tool."""

from runpy import run_module

run_module("market_analytics.tools.nse_search_index", run_name="__main__")