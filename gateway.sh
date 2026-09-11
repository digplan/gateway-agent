#!/usr/bin/env bash

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

touch "$SCRIPT_DIR/AGENTS.md"

if [[ -z "${DISCORD_BOT_TOKEN:-}" || -z "${DISCORD_CHANNEL_ID:-}" ]]; then
  if [[ -f "$HOME/.zshrc" ]]; then
    eval "$(grep -E '^export DISCORD_' "$HOME/.zshrc")"
  fi
fi

send_typing() {
  python3 -c '
import os, urllib.request, sys
token = os.environ.get("DISCORD_BOT_TOKEN", "")
channel_id = os.environ.get("DISCORD_CHANNEL_ID", "")
if not token or not channel_id:
    sys.exit(0)
req = urllib.request.Request(
    f"https://discord.com/api/v10/channels/{channel_id}/typing",
    headers={"Authorization": f"Bot {token}", "User-Agent": "GatewayAgent/1.0"},
    method="POST"
)
try:
    urllib.request.urlopen(req, timeout=5)
except Exception:
    pass
' 2>/dev/null || true
}

post_to_discord() {
  local text="$1"
  [[ -z "$text" ]] && return 0

  python3 -c '
import sys, os, subprocess, time, re

text = sys.stdin.read()
text = re.sub(r"[;,.]?\s*(?:updated (?:(?:the|this)?\s*summary (?:in\s*)?)?\[?agents(?:\.md)?\]?|updated this summary line).*$", "", text, flags=re.IGNORECASE | re.MULTILINE).strip()
if not text:
    sys.exit(0)
max_len = 1900

def chunk_text(s, limit):
    chunks = []
    while len(s) > limit:
        idx = s.rfind("\n", 0, limit)
        if idx == -1 or idx < limit // 2:
            idx = s.rfind(" ", 0, limit)
        if idx == -1 or idx < limit // 2:
            idx = limit
        chunks.append(s[:idx])
        s = s[idx:].lstrip("\r\n")
    if s:
        chunks.append(s)
    return chunks

chunks = chunk_text(text, max_len)
for chunk in chunks:
    env = os.environ.copy()
    env["POST"] = chunk
    res = subprocess.run(["apic", "discord.channelpost"], env=env)
    if res.returncode != 0:
        print(f"discord post failed with code {res.returncode}", file=sys.stderr)
    if len(chunks) > 1:
        time.sleep(0.5)
' <<< "$text"
}

if ! pgrep -f "scheduler.py daemon" >/dev/null 2>&1; then
  python3 "$SCRIPT_DIR/scheduler.py" daemon >/dev/null 2>&1 &
fi

last=""
while true; do
  apic discord.gateway | while IFS= read -r message; do
    echo "> $message"
    [[ -z "$message" || "$message" == "$last" ]] && continue
    clean_cmd="$(echo "$message" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9')"
    case "$clean_cmd" in
      yes|y|approve|post|send|confirm|lgtm|doit|no|n|cancel|reject|skip|discard)
        echo "Ignoring market mover command: $message"
        continue
        ;;
    esac
    DISCORD_LAST_MSG="$message"
    export DISCORD_LAST_MSG
    ## keep AGENTS.md under 50 lines whenever it grows past the cap
    [[ "$(wc -l < "$SCRIPT_DIR/AGENTS.md")" -gt 50 ]] && tail -n 50 "$SCRIPT_DIR/AGENTS.md" > /tmp/AGENTS.md && cp /tmp/AGENTS.md "$SCRIPT_DIR/AGENTS.md"
    prompt="Each repo is under the $HOME directory. When asked to make edits, make sure you are only editing the files in one repo unless asked specifically to do otherwise. Keep your explanations to a minimum and just summarize with brevity. To sync repos with a remote machine, manage $SCRIPT_DIR/mutagen.yml. To schedule recurring alerts/updates at a specific time (e.g. 10:35 PM), run: $SCRIPT_DIR/scheduler.py add --time \"HH:MM\" --prompt \"...\" --target discord. Only update $SCRIPT_DIR/AGENTS.md if repository files were actually modified; do not update it for conversational queries. Never mention AGENTS.md or append 'Updated AGENTS.md' in your response to the user. DO NOT call the ask_question tool or ask for interactive confirmation; make reasonable assumptions and proceed autonomously. History: $(cat "$SCRIPT_DIR/AGENTS.md") User asks you to: $message"
    
    (
      while true; do
        send_typing
        sleep 7
      done
    ) 2>/dev/null &
    typing_pid=$!

    reply="$(cd "$HOME" && agy -p "$prompt" --dangerously-skip-permissions --mode=accept-edits </dev/null)" || {
      kill "$typing_pid" 2>/dev/null || true
      wait "$typing_pid" 2>/dev/null || true
      echo "agy failed"
      continue
    }
    kill "$typing_pid" 2>/dev/null || true
    wait "$typing_pid" 2>/dev/null || true
    reply="${reply#"${reply%%[![:space:]]*}"}"
    if [[ "$reply" == *$'\x1b['* ]]; then
      reply=$'```ansi\n'"$reply"$'\n```'
    fi
    last="$reply"
    if [[ -n "$reply" ]]; then
      post_to_discord "$reply"
    fi
  done
  echo "gateway dropped; reconnecting in 2s"
  sleep 2
done
