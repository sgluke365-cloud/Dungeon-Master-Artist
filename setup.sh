#!/usr/bin/env bash
# One-time setup: downloads a base model that fits your Mac and builds the
# "dungeon-master" model from the Modelfile.
#
#   ./setup.sh               pick a model automatically from your Mac's memory
#   ./setup.sh gemma4:26b    use a specific base model instead
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v ollama >/dev/null 2>&1; then
  echo "Ollama isn't installed yet."
  echo "  Install it from https://ollama.com/download (or: brew install ollama),"
  echo "  open it once, then run ./setup.sh again."
  exit 1
fi

if ! ollama list >/dev/null 2>&1; then
  echo "Ollama is installed but not running. Open the Ollama app (or run 'ollama serve'), then try again."
  exit 1
fi

if [[ $# -ge 1 ]]; then
  BASE="$1"
else
  MEM_GB=$(( $(sysctl -n hw.memsize 2>/dev/null || echo 17179869184) / 1073741824 ))
  if   (( MEM_GB >= 32 )); then BASE="gemma4:26b"
  elif (( MEM_GB >= 14 )); then BASE="gemma4:12b"
  else                          BASE="qwen3.5:4b"
  fi
  echo "Your Mac has ${MEM_GB} GB of memory -> using ${BASE}"
fi

echo "Downloading ${BASE} (only needed once)..."
ollama pull "$BASE"

TMP_MODELFILE="$(mktemp)"
trap 'rm -f "$TMP_MODELFILE"' EXIT
sed "s|^FROM .*|FROM ${BASE}|" Modelfile > "$TMP_MODELFILE"

echo "Building the dungeon-master model..."
ollama create dungeon-master -f "$TMP_MODELFILE"

echo
echo "Done. Start a game with:   python3 dm.py"
echo "Or chat freely with:       ollama run dungeon-master"
