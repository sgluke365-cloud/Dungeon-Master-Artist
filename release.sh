#!/usr/bin/env bash
# Make a new release of the Illustrated Dungeon Master.
#
#   1. Raise __version__ in dm.py
#   2. Add a "## [X.Y.Z] - YYYY-MM-DD" entry at the top of CHANGELOG.md
#   3. Run ./release.sh
#
# It checks both, commits everything, tags vX.Y.Z, and writes
# illustrated-dungeon-master-vX.Y.Z.zip next to this folder (in ../releases/ if there is one). Saved games and their pictures,
# the voice models (voice/) and test pictures are not included.
set -euo pipefail
cd "$(dirname "$0")"
GAME_DIR="$(pwd)"
FOLDER="$(basename "$GAME_DIR")"

command -v git >/dev/null || { echo "git isn't installed. On a Mac, run: xcode-select --install"; exit 1; }

VERSION="$(python3 -c 'import re, pathlib; m = re.search(r"^__version__ = \"([0-9]+\.[0-9]+\.[0-9]+)\"", pathlib.Path("dm.py").read_text(), re.M); print(m.group(1) if m else "")')"
[[ -n "$VERSION" ]] || { echo "Couldn't find __version__ = \"X.Y.Z\" in dm.py."; exit 1; }
TAG="v$VERSION"

[[ -d .git ]] || git init -q -b main

if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  echo "$TAG already exists. Raise __version__ in dm.py first."
  exit 1
fi

LATEST="$(git tag --list 'v*' --sort=-v:refname | head -n 1)"
if [[ -n "$LATEST" ]] && ! python3 -c 'import sys; v = lambda s: tuple(map(int, s.lstrip("v").split("."))); sys.exit(0 if v(sys.argv[1]) > v(sys.argv[2]) else 1)' "$VERSION" "$LATEST"; then
  echo "$VERSION isn't newer than the latest release, $LATEST."
  exit 1
fi

NOTES="$(awk -v v="$VERSION" '
  $0 ~ "^## \\[" v "\\]" { found = 1; next }
  found && /^## \[/ { exit }
  found { print }' CHANGELOG.md | sed '/^[[:space:]]*$/d')"
[[ -n "$NOTES" ]] || { echo "CHANGELOG.md has no entry for $VERSION. Add \"## [$VERSION] - $(date +%F)\" with what changed."; exit 1; }

# Use your git name if you have one set up, otherwise a neutral one.
WHO=()
git config user.name >/dev/null || WHO+=(-c user.name="Illustrated Dungeon Master")
git config user.email >/dev/null || WHO+=(-c user.email="local-dm@localhost")

git add -A
MESSAGE="Release $TAG"$'\n\n'"$NOTES"
[[ -n "${RELEASE_TRAILERS:-}" ]] && MESSAGE+=$'\n\n'"$RELEASE_TRAILERS"
# ${WHO[@]+...} keeps the bash that ships with macOS (3.2) happy when WHO is empty.
git ${WHO[@]+"${WHO[@]}"} commit -q --allow-empty -m "$MESSAGE"
git ${WHO[@]+"${WHO[@]}"} tag -a "$TAG" -m "Illustrated Dungeon Master $VERSION"

ZIP_DIR="$(dirname "$GAME_DIR")"
[[ -d "$ZIP_DIR/releases" ]] && ZIP_DIR="$ZIP_DIR/releases"  # game/ and releases/ side by side
ZIP="$ZIP_DIR/illustrated-dungeon-master-$TAG.zip"
rm -f "$ZIP"
(cd .. && zip -qr "$ZIP" "$FOLDER" -x "$FOLDER/saves/*" "$FOLDER/voice" "$FOLDER/voice/*" "$FOLDER/test-pictures/*" "$FOLDER/demo-pictures/*" "$FOLDER/.pictures-later" "*/__pycache__/*" "*.pyc" "*.tmp" "*.DS_Store")

echo "Released $TAG"
echo "  zip:     $ZIP"
echo "  history: $(git tag --list 'v*' --sort=-v:refname | tr '\n' ' ')"
