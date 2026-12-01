#!/bin/sh
# Installs "Artlist for Blender" on macOS or Linux and prepares the Claude Code connection.
# Usage: ./install.sh            (set BLENDER=/path/to/blender if Blender is not found)
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
ZIP=$(ls "$DIR"/artlist_blender-*.zip 2>/dev/null | sort | tail -1)
[ -n "$ZIP" ] || { echo "The artlist_blender-*.zip file must be next to this script."; exit 1; }

find_blender() {
    if [ -n "$BLENDER" ]; then echo "$BLENDER"; return; fi
    if command -v blender >/dev/null 2>&1; then command -v blender; return; fi
    for p in /Applications/Blender.app/Contents/MacOS/Blender "$HOME/Applications/Blender.app/Contents/MacOS/Blender" \
             /Applications/Blender*.app/Contents/MacOS/Blender /snap/bin/blender /usr/local/bin/blender \
             /opt/blender*/blender "$HOME"/blender*/blender "$HOME"/Applications/blender*/blender; do
        if [ -x "$p" ]; then echo "$p"; return; fi
    done
}
BL=$(find_blender | tail -1)
if [ -z "$BL" ]; then
    echo "Blender was not found. Install Blender 4.2 or newer, or run:  BLENDER=/path/to/blender ./install.sh"
    exit 1
fi
echo "Blender: $BL"
if OUT=$("$BL" --background --python-exit-code 1 --python "$DIR/install_addon.py" -- "$ZIP" 2>&1); then
    echo "$OUT" | grep "ARTLIST-INSTALL" || true
else
    echo "$OUT" | grep "ARTLIST-INSTALL" || echo "$OUT" | tail -5
    echo "Installation failed. With Blender 4.2 or newer you can also drag $(basename "$ZIP") onto the Blender window."
    exit 1
fi

# Claude Code: used to reach Artlist (Claude Code bridge) and by Scene builder
CLAUDE=$(command -v claude 2>/dev/null || true)
for p in "$HOME/.local/bin/claude" "$HOME/.claude/local/claude" /opt/homebrew/bin/claude /usr/local/bin/claude; do
    [ -z "$CLAUDE" ] && [ -x "$p" ] && CLAUDE="$p"
done
if [ -z "$CLAUDE" ]; then
    echo "Claude Code was not found. Install it from https://claude.com/claude-code and run this script again."
    exit 0
fi
if "$CLAUDE" mcp list 2>/dev/null | grep -qi "mcp.artlist.io"; then
    echo "Claude Code already has the Artlist server."
else
    "$CLAUDE" mcp add --scope user --transport http artlist https://mcp.artlist.io/mcp && echo "Added the Artlist server to Claude Code."
fi
echo
echo "Last step (once): sign in to Artlist by running"
echo "    $CLAUDE mcp login artlist"
echo "Then open Blender: the Artlist bar is at the bottom of the 3D Viewport."
