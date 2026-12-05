#!/bin/bash
# One-time setup for the game's voice:
#   narration  the Dungeon Master reads the story aloud (Kokoro, about 340 MB)
#   listening  you say what you do instead of typing it (Parakeet speech recognition, about 480 MB)
#
#   ./setup-voice.sh              both
#   ./setup-voice.sh narration    only narration
#   ./setup-voice.sh listening    only listening
#
# Both need Python 3.10 or newer, so this makes a private Python just for the voice (in
# voice/env, using uv) and downloads the models into voice/. Nothing is installed system-wide
# and no admin password is needed. Everything runs on this Mac: your voice never leaves it.
# To remove it all, delete the voice folder. Running this again skips what's already done.
#
# Written for the bash that comes with macOS (3.2).
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

VOICE_DIR="voice"
KOKORO_PACKAGE="kokoro-onnx==0.6.1"
EARS_PACKAGES="sherpa-onnx==2.0.3 numpy"
MODEL_BASE="${KOKORO_MODEL_BASE:-https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1}"
EARS_MODEL="sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
EARS_BASE="${EARS_MODEL_BASE:-https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models}"

say() { printf '  %s\n' "$@"; }

NARRATION=yes
LISTENING=yes
case "${1:-}" in
  "") ;;
  narration) LISTENING=no ;;
  listening) NARRATION=no ;;
  *) say "Usage: ./setup-voice.sh [narration|listening]"; exit 2 ;;
esac

echo
if [ "$NARRATION" = yes ] && [ "$LISTENING" = yes ]; then
  say "Setting up the voice: narration (Kokoro) and listening (Parakeet)"
elif [ "$NARRATION" = yes ]; then
  say "Setting up narration (Kokoro)"
else
  say "Setting up listening (Parakeet speech recognition)"
fi
echo

if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv, a small tool that sets up Python for the voice..."
  if command -v brew >/dev/null 2>&1 && brew install uv; then
    :
  else
    curl -LsSf https://astral.sh/uv/install.sh | sh
  fi
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null 2>&1 || { say "Couldn't install uv. See https://docs.astral.sh/uv/ and try again."; exit 1; }
fi

mkdir -p "$VOICE_DIR"
if [ ! -x "$VOICE_DIR/env/bin/python" ]; then
  say "Making a private Python 3.12 for the voice..."
  uv venv --quiet --python 3.12 "$VOICE_DIR/env"
fi
PY="$VOICE_DIR/env/bin/python"

fetch() {  # fetch URL FILE: download to FILE unless it's already there
  if [ -s "$2" ]; then
    say "$(basename "$2") is already downloaded."
    return
  fi
  say "Downloading $(basename "$2")..."
  curl -L --fail --progress-bar -o "$2.part" "$1"
  mv "$2.part" "$2"
}

if [ "$NARRATION" = yes ]; then
  say "Installing Kokoro..."
  uv pip install --quiet --python "$PY" "$KOKORO_PACKAGE"
  fetch "$MODEL_BASE/voices-v1.0.bin" "$VOICE_DIR/voices-v1.0.bin"
  fetch "$MODEL_BASE/kokoro-v1.0.onnx" "$VOICE_DIR/kokoro-v1.0.onnx"
  echo
  say "Testing narration..."
  "$PY" voice.py --test
  echo
fi

if [ "$LISTENING" = yes ]; then
  say "Installing speech recognition..."
  uv pip install --quiet --python "$PY" $EARS_PACKAGES
  mkdir -p "$VOICE_DIR/ears"
  if [ -s "$VOICE_DIR/ears/$EARS_MODEL/encoder.int8.onnx" ] && [ -s "$VOICE_DIR/ears/$EARS_MODEL/tokens.txt" ]; then
    say "The listening model is already downloaded."
  else
    fetch "$EARS_BASE/$EARS_MODEL.tar.bz2" "$VOICE_DIR/ears/$EARS_MODEL.tar.bz2"
    say "Unpacking it..."
    rm -rf "$VOICE_DIR/ears/$EARS_MODEL"
    tar -xjf "$VOICE_DIR/ears/$EARS_MODEL.tar.bz2" -C "$VOICE_DIR/ears"
    rm -f "$VOICE_DIR/ears/$EARS_MODEL.tar.bz2"
  fi
  echo
  say "Testing listening..."
  sample="$VOICE_DIR/ears/$EARS_MODEL/test_wavs/0.wav"
  if [ -f "$sample" ]; then
    "$PY" listen.py --test "$sample"
  else
    "$PY" listen.py --test
  fi
  rm -rf "$VOICE_DIR/ears/$EARS_MODEL/test_wavs"
  echo
fi

if [ "$NARRATION" = yes ]; then
  say "Narration is ready. In the game, click Voice to choose the narrator or turn it off."
fi
if [ "$LISTENING" = yes ]; then
  say "Listening is ready. In the game, click the microphone and say what you do." \
      "The first time, your browser and your Mac ask to allow the microphone: say Allow."
fi
