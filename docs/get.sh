#!/bin/sh
# One-line installer: downloads the latest "Artlist for Blender" package and installs it.
#   curl -fsSL https://songch9511.github.io/artlist-blender-addon/get.sh | sh
set -e
BASE="https://songch9511.github.io/artlist-blender-addon"
TMP=$(mktemp -d)
ZIP=$(curl -fsSL "$BASE/index.json" | tr ',' '\n' | grep '"archive_url"' | head -1 | sed 's/.*"\.\/\([^"]*\)".*/\1/')
[ -n "$ZIP" ] || { echo "Could not read the package list from $BASE"; exit 1; }
for f in "$ZIP" install.sh install_addon.py; do
    curl -fsSL "$BASE/$f" -o "$TMP/$f"
done
sh "$TMP/install.sh"
