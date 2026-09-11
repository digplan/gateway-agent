#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$SCRIPT_DIR/mutagen.yml"

echo "Pausing repository sync..."
mutagen project pause -f "$CONFIG"
