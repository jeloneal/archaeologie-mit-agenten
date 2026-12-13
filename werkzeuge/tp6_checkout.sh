#!/usr/bin/env bash
# tp6_checkout.sh <projekt-hauptcheckout> <ziel> <branch> [basis]
# Legt für den Adapter dos_tp6 einen eigenen Git-Worktree des Projekts an und bindet die nicht eingecheckten
# Werkzeuge (venv, Compiler, extrahierte Overlays) per Symlink ein, die Original-Spieldateien (poolrad/) als Kopie.
# Entspricht dem, was das Projekt-eigene `make claim` tut, ohne dessen Sperren und Übergaben.
set -eu
MAIN=$(realpath "$1"); ZIEL=$2; BRANCH=$3; BASIS=${4:-main}
if [ -e "$ZIEL" ]; then echo "existiert schon: $ZIEL"; exit 1; fi
if git -C "$MAIN" rev-parse --verify -q "refs/heads/$BRANCH" >/dev/null; then
  git -C "$MAIN" worktree add "$ZIEL" "$BRANCH"
else
  git -C "$MAIN" worktree add -b "$BRANCH" "$ZIEL" "$BASIS"
fi
ZIEL=$(realpath "$ZIEL")
for rel in .venv build/toolchain build/re tools/vendor tools/setup/env.local.sh; do
  if [ -e "$MAIN/$rel" ] && [ ! -e "$ZIEL/$rel" ]; then
    mkdir -p "$(dirname "$ZIEL/$rel")"; ln -s "$MAIN/$rel" "$ZIEL/$rel"
  fi
done
# Spieldateien: alles in poolrad/, was nicht eingecheckt ist
( cd "$MAIN/poolrad" && find . -type f ! -name README.md -print0 ) | while IFS= read -r -d '' f; do
  mkdir -p "$ZIEL/poolrad/$(dirname "$f")"; cp -p "$MAIN/poolrad/$f" "$ZIEL/poolrad/$f"
done
echo "Checkout $ZIEL auf $BRANCH (Basis $BASIS) bereit"
