"""Compatibility launcher for momentum backtesting."""
from runpy import run_module

run_module("market_analytics.momentum.backtest_momentum_history", run_name="__main__")
