#!/bin/bash
# Set up this project on a new machine.
#
# Run from the project root:
#   ./scripts/setup_all.sh
#
# This installs Python packages and then runs scripts/setup_local_llm.sh.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "Installing Python packages..."
python3 -m pip install -r requirements.txt

if command -v tesseract >/dev/null 2>&1; then
  TESSDATA="$(tesseract --print-tessdata-dir 2>/dev/null || true)"
  if [ -z "$TESSDATA" ]; then
    TESSDATA="$(dirname "$(command -v tesseract)")/../share/tessdata"
  fi
  if [ -d "$TESSDATA" ] && [ ! -f "$TESSDATA/tel.traineddata" ]; then
    echo "Downloading Telugu OCR data for Tesseract..."
    curl -sSL -o "$TESSDATA/tel.traineddata" \
      https://github.com/tesseract-ocr/tessdata_best/raw/main/tel.traineddata || true
  fi
else
  echo "Note: 'tesseract' is not installed. Telegram image OCR will be skipped."
  echo "  macOS: brew install tesseract"
  echo "  Ubuntu/Debian: sudo apt-get install -y tesseract-ocr"
  echo "  Then run this script again to add Telugu OCR data."
fi

if [ ! -f "$ROOT/nse_stock_prices.sqlite3" ]; then
  echo "Note: nse_stock_prices.sqlite3 is not in Git."
  echo "  Download ready data: ./scripts/get_data.sh"
  echo "  Or copy from another machine, or rebuild data with the README commands."
fi

echo ""
echo "Setting up Ollama and local models..."
./scripts/setup_local_llm.sh

echo ""

echo ""
echo "News pollers (optional, macOS only):"
echo "  If the LaunchAgent plists exist in ~/Library/LaunchAgents, load them with:"
echo "  for s in nse bse trendlyne telegram twitter; do"
echo "    launchctl bootstrap \"gui/$(id -u)\" \"$HOME/Library/LaunchAgents/com.parthadevcommunity.moneypurse.poll-$s.plist\""
echo "    launchctl kickstart -k \"gui/$(id -u)/com.parthadevcommunity.moneypurse.poll-$s\""
echo "  done"
echo "  Logs: logs/poll_<source>.log"

echo "Setup complete."
echo "Next:"
echo "  python3 scripts/verify_local_llm.py"
echo "  python3 nse_search_app.py"
echo ""
echo "See README.md section 'New machine setup (fresh clone)' for data and jobs."