#!/bin/bash
# Illustrated Dungeon Master: double-click this file to connect the pictures to Cloudflare.
#
# It asks for your Cloudflare Account ID and a Workers AI API token, checks them with a small
# test picture, and saves them on this Mac only (in ~/.config/story-pictures, readable only by you).
# Written for the bash that comes with macOS (3.2).

cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
printf '\033]0;Set up Cloudflare\007'
clear 2>/dev/null

if ! command -v python3 >/dev/null 2>&1; then
  printf '\n  This needs Python 3.9 or newer. If your Mac offers to install the command line developer tools, click Install, then try again.\n\n'
  exit 1
fi

if python3 storypictures.py setup; then
  printf '  Want to see characters keep their looks? The demo draws a three-picture story\n'
  printf '  (6 pictures, out of about 100 free a day).\n\n'
  answer=n
  read -r -p "  Draw the demo now? [y/N] " answer || answer=n
  case "$answer" in
    [yY]*) python3 storypictures.py demo ;;
  esac
fi
printf '\n  You can close this window now.\n\n'
