"""Compatibility launcher for the legacy Nifty stock downloader."""
from runpy import run_module

run_module("market_analytics.momentum.nifty_stock-data_donwload", run_name="__main__")
