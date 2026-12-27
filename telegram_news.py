"""Compatibility launcher for the Telegram news capture tool."""

from runpy import run_module

run_module("market_analytics.tools.telegram_news", run_name="__main__")
