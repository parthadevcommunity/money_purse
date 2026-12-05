"""Compatibility launcher for rank-history publishing."""
from runpy import run_module

run_module("market_analytics.publishing.publish_rank_history", run_name="__main__")
