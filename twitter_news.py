"""Compatibility launcher for the Twitter news capture tool."""

from runpy import run_module

run_module("market_analytics.tools.twitter_news", run_name="__main__")
