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

echo ""
echo "Setting up Ollama and local models..."
./scripts/setup_local_llm.sh

echo ""
echo "Setup complete."
echo "Next:"
echo "  python3 scripts/verify_local_llm.py"
echo "  python3 nse_search_app.py"