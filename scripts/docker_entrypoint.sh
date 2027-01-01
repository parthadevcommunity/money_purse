#!/usr/bin/env bash
set -e

cd /app

# If the database is missing, download the data archive
if [ ! -f "nse_stock_prices.sqlite3" ]; then
    echo "Database not found. Downloading data archive..."
    python3 scripts/download_data.py || {
        echo "Data download failed. Mount data manually or set FILE_ID in config/data_archive.txt."
        exit 1
    }
fi

# Run the command passed to the container
exec "$@"
