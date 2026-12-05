"""Compatibility launcher for Value rank publishing."""
from runpy import run_module

run_module("market_analytics.publishing.publish_value_ranks", run_name="__main__")
