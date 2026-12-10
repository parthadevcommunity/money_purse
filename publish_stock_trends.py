"""Compatibility launcher for publishing watchlisted stock trends."""

from runpy import run_module

run_module("market_analytics.publishing.publish_stock_trends", run_name="__main__")
