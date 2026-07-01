#!/usr/bin/env bash
# Package the add-on as a Blender-installable .zip.
# Output:  dist/zer0one_lab_<version>.zip
set -euo pipefail

cd "$(dirname "$0")/.."

VERSION=$(grep -oE '"version": \([0-9, ]+\)' zer0one_lab/__init__.py | head -1 | grep -oE '[0-9]+' | paste -sd '.' -)
[ -z "$VERSION" ] && { echo "could not parse version from __init__.py"; exit 1; }

OUT="dist/zer0one_lab_${VERSION}.zip"
mkdir -p dist
rm -f "$OUT"

# Blender expects the zip to contain the top-level package folder.
zip -r "$OUT" zer0one_lab -x '*.pyc' '*__pycache__*' > /dev/null

echo "✓ built ${OUT} ($(du -h "$OUT" | cut -f1))"
