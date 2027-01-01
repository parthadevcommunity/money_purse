#!/usr/bin/env bash
# Download and extract the money_purse data archive.
# Usage: ./scripts/get_data.sh
set -e
cd "$(dirname "$0")/.."
python3 scripts/download_data.py "$@"
