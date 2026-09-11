#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$HOME/Library/LaunchAgents/com.gateway-agent.plist"
launchctl unload -w "$TARGET" 2>/dev/null || true
pkill -f "$SCRIPT_DIR/gateway.sh" || true
pkill -f "apic discord.gateway" || true
pkill -f "scheduler.py" || true
echo "gateway-agent stopped and disabled."
