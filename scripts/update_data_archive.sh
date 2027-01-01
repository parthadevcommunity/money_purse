#!/usr/bin/env bash
# Rebuild the data archive zip and compute its SHA256.
#
# Usage: ./scripts/update_data_archive.sh
#
# After it finishes:
#   1. Upload money_purse_data.zip to Google Drive (replace the old file).
#   2. Set sharing to "Anyone with the link".
#   3. Update SHA256 in config/data_archive.txt with the printed hash.
#   4. If you uploaded a new file (not replaced in place), update FILE_ID too.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

ARCHIVE="money_purse_data.zip"

echo "Building archive..."
rm -f "$ARCHIVE"
zip -r "$ARCHIVE" \
    nse_stock_prices.sqlite3 \
    data/rag/chroma/ \
    data/raw/concalls/ \
    reports/nifty500_concalls_progress.json

echo ""
echo "Computing SHA256..."
HASH=$(sha256sum "$ARCHIVE" | awk '{print $1}')
SIZE=$(du -h "$ARCHIVE" | cut -f1)

echo ""
echo "========================================"
echo "Archive: $ARCHIVE"
echo "Size:   $SIZE"
echo "SHA256: $HASH"
echo "========================================"
echo ""
echo "Next steps:"
echo "  1. Upload $ARCHIVE to Google Drive (replace the old file)."
echo "  2. Set sharing to 'Anyone with the link'."
echo "  3. Update config/data_archive.txt:"
echo "     SHA256=$HASH"
echo "  4. If you uploaded a new file, update FILE_ID too."
echo ""
echo "To test the download after updating config:"
echo "  ./scripts/get_data.sh --force"
echo ""
echo "To save disk space after upload:"
echo "  rm $ARCHIVE"
