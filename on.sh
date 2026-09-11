#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="$HOME/Library/LaunchAgents"
PLIST_NAME="com.chris.gateway-agent.plist"

mkdir -p "$TARGET_DIR"
cp "$SCRIPT_DIR/$PLIST_NAME" "$TARGET_DIR/$PLIST_NAME"

launchctl unload "$TARGET_DIR/$PLIST_NAME" 2>/dev/null || true
launchctl load -w "$TARGET_DIR/$PLIST_NAME"

echo "gateway-agent LaunchAgent installed and loaded successfully."

