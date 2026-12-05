"""Compatibility launcher for transcript downloading."""
from runpy import run_module

run_module("market_analytics.tools.download_transcript", run_name="__main__")
