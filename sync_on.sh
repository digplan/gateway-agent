#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$SCRIPT_DIR/mutagen.yml"

echo "Starting repository sync..."
mutagen project start -f "$CONFIG"
mutagen project list -f "$CONFIG"
