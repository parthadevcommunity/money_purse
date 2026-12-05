"""Compatibility launcher for the scheduled daily refresh."""
from runpy import run_module

run_module("market_analytics.scheduling.daily_refresh_publish", run_name="__main__")
