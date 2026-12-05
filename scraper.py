"""Compatibility launcher for the scraper utility."""
from runpy import run_module

run_module("market_analytics.tools.scraper", run_name="__main__")
