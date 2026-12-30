#!/bin/bash
# Set up the local Ollama model that db_ask, concall_ai and the web app use.
#
#   ./scripts/setup_local_llm.sh              # start server, pull model, smoke test
#   ./scripts/setup_local_llm.sh --check      # check only, change nothing
#   ./scripts/setup_local_llm.sh --install    # install Ollama with Homebrew (macOS) if missing
#   ./scripts/setup_local_llm.sh --build-analyst   # also build money-purse-analyst from Modelfile
#
# Model and host come from OLLAMA_MODEL and OLLAMA_HOST. Defaults:
#   qwen2.5-coder:7b and http://127.0.0.1:11434
# Full guide: docs/local-llm-setup.md
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODEL="${OLLAMA_MODEL:-qwen3:8b}"
EMBED_MODEL="${OLLAMA_EMBED_MODEL:-nomic-embed-text}"
HOST="${OLLAMA_HOST:-http://127.0.0.1:11434}"
HOST="${HOST%/}"
API="$HOST/api"
INSTALL=0
CHECK=0
BUILD=0

while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK=1 ;;
    --install) INSTALL=1 ;;
    --build-analyst) BUILD=1 ;;
    --model) MODEL="${2:?--model needs a name}"; shift ;;
    --host) HOST="${2:?--host needs a URL}"; HOST="${HOST%/}"; API="$HOST/api"; shift ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '%s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

say "Repo:  $ROOT"
say "Model: $MODEL"
say "Embed: $EMBED_MODEL"
say "Host:  $HOST"
say ""

# 1. Ollama must be on PATH.
if ! command -v ollama >/dev/null 2>&1; then
  if [ "$INSTALL" = "1" ] && [ "$(uname -s)" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
    say "Ollama is not installed. Installing with Homebrew..."
    brew install ollama
  else
    say "FAIL: 'ollama' is not on PATH."
    say "macOS: brew install ollama   (or download from https://ollama.com/download)"
    say "Linux: curl -fsSL https://ollama.com/install.sh | sh"
    say "Then run this script again. Use --install to let this script install it on macOS."
    exit 2
  fi
fi
say "Ollama binary: $(command -v ollama)"
say "Ollama version: $(ollama --version 2>&1 | head -n 1)"

# 2. The server must answer.
server_up() { curl -fsS --max-time 3 "$API/tags" >/dev/null 2>&1; }

if server_up; then
  say "Server: already running at $HOST"
elif [ "$CHECK" = "1" ]; then
  say "FAIL: no Ollama server at $HOST. Start it with: ollama serve"
  exit 1
else
  say "Server: not running. Starting it..."
  if [ "$(uname -s)" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then
      brew services start ollama >/dev/null 2>&1 || true
    fi
    if ! server_up; then
      mkdir -p "$HOME/.ollama"
      nohup ollama serve >>"$HOME/.ollama/serve.log" 2>&1 &
    fi
  elif command -v systemctl >/dev/null 2>&1; then
    systemctl --user start ollama >/dev/null 2>&1 || true
    if ! server_up; then
      mkdir -p "$HOME/.ollama"
      nohup ollama serve >>"$HOME/.ollama/serve.log" 2>&1 &
    fi
  else
    mkdir -p "$HOME/.ollama"
    nohup ollama serve >>"$HOME/.ollama/serve.log" 2>&1 &
  fi
  for _ in $(seq 1 30); do
    server_up && break
    sleep 1
  done
  server_up || fail "the server did not start. Run 'ollama serve' and read the error."
  say "Server: started at $HOST"
fi

# 3. Resources. A 7B model needs about 6 GB RAM and 5 GB disk.
if [ "$(uname -s)" = "Darwin" ]; then
  RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
else
  RAM_GB=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1048576 ))
fi
DISK_GB=$(( $(df -k "$ROOT" | awk 'NR==2{print $4}') / 1048576 ))
say "RAM:    ${RAM_GB} GB"
say "Disk free: ${DISK_GB} GB"
[ "$RAM_GB" -lt 8 ] && say "WARN: less than 8 GB RAM. A 7B model may swap and slow the laptop."
[ "$DISK_GB" -lt 10 ] && say "WARN: less than 10 GB free disk. The model needs about 5 GB."

# 4. The model must be pulled.
have_model() { ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -qx "$MODEL"; }
if have_model; then
  say "Model: already pulled"
elif [ "$CHECK" = "1" ]; then
  say "FAIL: model '$MODEL' is not pulled. Run this script without --check."
  exit 1
else
  say "Model: pulling '$MODEL' (about 5 GB, one time)..."
  ollama pull "$MODEL"
  have_model || fail "pull finished but '$MODEL' is not in 'ollama list'."
  say "Model: pulled"
fi

# 4b. The embedding model is needed for concall RAG.
have_embed() { ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -qx "$EMBED_MODEL"; }
if have_embed; then
  say "Embed model: already pulled"
elif [ "$CHECK" = "1" ]; then
  say "FAIL: embedding model '$EMBED_MODEL' is not pulled. Run this script without --check."
  exit 1
else
  say "Embed model: pulling '$EMBED_MODEL' (about 274 MB, one time)..."
  ollama pull "$EMBED_MODEL"
  have_embed || fail "pull finished but '$EMBED_MODEL' is not in 'ollama list'."
  say "Embed model: pulled"
fi

# 5. Optional: build the tuned model from the Modelfile.
if [ "$BUILD" = "1" ]; then
  if [ "$CHECK" = "1" ]; then
    say "Skip: cannot build in --check mode"
  else
    say "Building money-purse-analyst from Modelfile.money_purse..."
    ollama create money-purse-analyst -f "$ROOT/Modelfile.money_purse"
    say "Built: money-purse-analyst"
  fi
fi

# 6. One real generation to prove the model loads and answers.
if [ "$CHECK" = "1" ]; then
  say ""
  say "CHECK PASSED. No change was made."
  exit 0
fi

say "Running one test question..."
REPLY="$(curl -fsS --max-time 180 -X POST "$API/chat" \
  -H 'Content-Type: application/json' \
  -d "{\"model\":\"$MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply with the single word OK.\"}],\"stream\":false,\"options\":{\"temperature\":0,\"num_predict\":8}}" || true)"
case "$REPLY" in
  *'"content"'*) say "Test question: model answered" ;;
  *) fail "the model did not answer. Response: ${REPLY:0:200}" ;;
esac

say ""
say "Done. Next:"
say "  python3 scripts/verify_local_llm.py          # full check with a database question"
say "  python3 -m market_analytics.tools.db_ask query --question \"which stock is rank 1 in V2 momentum?\""
say "  python3 -m market_analytics.tools.concall_rag build --apply  # chunk and embed concalls"
say "  python3 nse_search_app.py                    # web app on http://127.0.0.1:8790"
