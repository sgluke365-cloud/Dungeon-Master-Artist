#!/bin/bash
# Illustrated Dungeon Master: double-click this file to play.
#
# It starts Ollama if it isn't running, builds the AI model the first time, offers to set up
# the pictures (Cloudflare) and narration once, and opens the game in your browser. To stop, click Quit in the game,
# or close this window. The game saves after every turn.
#
# Written for the bash that comes with macOS (3.2), so keep it simple.

cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH:/Applications/Ollama.app/Contents/Resources:$HOME/Applications/Ollama.app/Contents/Resources"

PORT="${ILLUSTRATED_DM_PORT:-8766}"  # not 8765, so Local Dungeon Master can run alongside
OLLAMA_URL="${OLLAMA_HOST:-127.0.0.1:11434}"
case "$OLLAMA_URL" in
  http://*|https://*) ;;
  *) OLLAMA_URL="http://$OLLAMA_URL" ;;
esac

say() { printf '  %s\n' "$@"; }

finish() {  # finish "message" [exit code]
  echo
  say "$1" "You can close this window now."
  echo
  exit "${2:-0}"
}

fetch() { curl -s --noproxy '*' -m "${2:-3}" "$1" 2>/dev/null; }
ollama_up() { fetch "$OLLAMA_URL/api/tags" >/dev/null; }
has_model() { fetch "$OLLAMA_URL/api/tags" 5 | grep -Eq '"name": *"dungeon-master(:|")'; }

printf '\033]0;Illustrated Dungeon Master\007'  # window title
clear 2>/dev/null
echo
say "⚔  ILLUSTRATED DUNGEON MASTER  ⚔"
echo

# Already running? Then just open it, so two copies never write the same save.
if fetch "http://127.0.0.1:$PORT/api/hello" | grep -q 'Illustrated Dungeon Master'; then
  open "http://127.0.0.1:$PORT/"
  finish "The game is already running, so I opened it in your browser."
fi

if ! command -v python3 >/dev/null 2>&1 ||
   ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
  finish "This game needs Python 3.9 or newer. If your Mac offers to install the command line developer tools, click Install, then double-click this file again." 1
fi

STARTED_OLLAMA=""
if ! ollama_up; then
  say "Starting Ollama..."
  if [ -d /Applications/Ollama.app ] || [ -d "$HOME/Applications/Ollama.app" ]; then
    open -g -a Ollama
  elif command -v ollama >/dev/null 2>&1; then
    ollama serve >/tmp/local-dm-ollama.log 2>&1 &
    STARTED_OLLAMA=$!
  else
    finish "Ollama isn't installed. Get it from https://ollama.com/download, open it once, then double-click this file again." 1
  fi
  tries=0
  until ollama_up; do
    tries=$((tries + 1))
    if [ "$tries" -ge 45 ]; then
      finish "Ollama didn't start. Open the Ollama app yourself, then double-click this file again." 1
    fi
    sleep 1
  done
fi

if ! has_model; then
  say "First time here: the game needs to download and build its AI model." \
      "It's a one-time download of about 3 to 18 GB, depending on your Mac's memory."
  echo
  if ! read -r -p "  Press Enter to start, or close this window to cancel. " _; then
    finish "Cancelled." 1
  fi
  ./setup.sh || finish "Setup didn't finish. The messages above say what went wrong." 1
  has_model || finish "The model still isn't there. Double-click this file to try again." 1
  echo
fi

# Pictures are optional: offer to connect Cloudflare once (a free account and a token).
if ! python3 -c 'import storypictures, sys; sys.exit(0 if storypictures.is_set_up() else 1)' 2>/dev/null \
   && [ ! -f .pictures-later ]; then
  say "This game draws a picture of every moment, online with Cloudflare (free, about 100 pictures a day)." \
      "It needs a free Cloudflare account and an API token. The steps are in README.md, under Pictures."
  echo
  answer=n
  read -r -p "  Connect Cloudflare now? [Y/n] " answer || answer=n
  case "$answer" in
    [nN]*)
      touch .pictures-later
      say "No problem. To do it later, double-click Set up Cloudflare in this folder." ;;
    *)
      python3 storypictures.py setup || say "Pictures aren't set up yet, so the game starts with silhouettes." \
                                           "Double-click Set up Cloudflare to try again." ;;
  esac
  echo
fi

# Narration and listening use the same voice models as Local Dungeon Master. If that game is next
# door with its voice set up, share it instead of downloading another 1 GB.
if [ -L voice ] && [ ! -e voice ]; then
  rm -f voice  # the other game moved: link again below
fi
if [ ! -e voice ]; then
  for other in "../../local-dm/voice" "../../Dungeon Master AI/game/voice" \
               "../local-dm/voice" "../Dungeon Master AI/game/voice"; do
    if [ -x "$other/env/bin/python" ]; then
      ln -s "$other" voice && say "Sharing the voice with Local Dungeon Master ($other)." && echo
      break
    fi
  done
fi

# The voice is optional: offer it once. Narration (Kokoro) reads the story aloud;
# listening (Parakeet) lets the player say what they do.
EARS_MODEL="voice/ears/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
has_narration() { [ -x voice/env/bin/python ] && [ -s voice/kokoro-v1.0.onnx ]; }
has_listening() { [ -x voice/env/bin/python ] && [ -s "$EARS_MODEL/encoder.int8.onnx" ]; }
offer() {  # offer QUESTION WHAT NO-THANKS-FILE: ask once, run ./setup-voice.sh WHAT on yes
  answer=n
  read -r -p "  $1 [Y/n] " answer || answer=n
  case "$answer" in
    [nN]*)
      mkdir -p voice && touch "$3"
      say "No problem. To add it later, run ./setup-voice.sh from the game folder." ;;
    *)
      ./setup-voice.sh $2 || say "Voice setup didn't finish, so the game starts without it." \
                                 "Run ./setup-voice.sh to try again." ;;
  esac
  echo
}
if ! has_narration && [ ! -f voice/.no-thanks ]; then
  say "New: the Dungeon Master can read the story aloud, with its own voice for each character," \
      "and listen when you say what you do instead of typing it." \
      "Setting it up downloads about 1 GB, once. Everything stays on this Mac."
  echo
  offer "Set up the voice now?" "" voice/.no-thanks
  [ -f voice/.no-thanks ] && touch voice/.no-thanks-listening
elif ! has_listening && [ ! -f voice/.no-thanks-listening ]; then
  say "New: the Dungeon Master can listen. Click the microphone and say what you do instead of typing it." \
      "Setting it up downloads about 500 MB, once. Your voice never leaves this Mac."
  echo
  offer "Set up listening now?" listening voice/.no-thanks-listening
fi

say "Opening the game in your browser. Leave this window open while you play."
python3 dm.py --web --port "$PORT"

if [ -n "$STARTED_OLLAMA" ]; then
  kill "$STARTED_OLLAMA" 2>/dev/null
fi
finish "Game closed. Your adventure is saved."
