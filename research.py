"""Compatibility launcher for the research context brief.

    python3 research.py RELIANCE
    python3 research.py RELIANCE --json
"""
from runpy import run_module

run_module("market_analytics.tools.research_context", run_name="__main__")
