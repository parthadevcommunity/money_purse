"""Compatibility launcher for Growth rank publishing."""
from runpy import run_module

run_module("market_analytics.publishing.publish_growth_ranks", run_name="__main__")
