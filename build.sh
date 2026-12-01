#!/bin/sh
# Rebuilds the extension zip and the repository index in docs/ (needs Blender 4.2+).
# Usage: BLENDER=/path/to/blender sh build.sh
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
BL=${BLENDER:-blender}
rm -f "$DIR"/docs/artlist_blender-*.zip
"$BL" --command extension build --source-dir "$DIR/artlist_blender" --output-dir "$DIR/docs"
"$BL" --command extension server-generate --repo-dir "$DIR/docs"
