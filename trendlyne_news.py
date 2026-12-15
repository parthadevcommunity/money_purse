"""Compatibility launcher for the Trendlyne news tool."""

from runpy import run_module

run_module("market_analytics.tools.trendlyne_news", run_name="__main__")