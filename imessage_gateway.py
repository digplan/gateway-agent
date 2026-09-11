#!/usr/bin/env python3
"""
imessage_gateway.py - iMessage Gateway for Antigravity (agy)
Listens for text & voice messages sent to self in iMessage,
transcribes voice notes via Apple Silicon MLX Whisper,
runs agy, and replies via AppleScript.
"""

import re
import os
import sys
import time
import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Optional, Tuple, Dict, Any

# Bot prefix used to distinguish bot replies from user inputs
BOT_PREFIX = "🤖 "
CHAT_DB = os.path.expanduser("~/Library/Messages/chat.db")
SCRIPT_DIR = str(Path(__file__).resolve().parent)
STATE_FILE = os.path.join(SCRIPT_DIR, "imessage_state.json")
AGENTS_MD = os.path.join(SCRIPT_DIR, "AGENTS.md")
DEFAULT_MODEL = "mlx-community/whisper-tiny"

# Whitelist of authorized senders.
# Configure via ALLOWED_SENDERS env var (comma-separated), e.g.:
#   export ALLOWED_SENDERS="user@example.com,+15551234567"
DEFAULT_ALLOWED_SENDERS = set()

def is_authorized_sender(sender_handle: Optional[str], is_from_me: bool) -> bool:
    """Strictly verify if the message is from an authorized sender."""
    if is_from_me:
        return True
    if not sender_handle:
        return False
    raw = sender_handle.strip().lower()
    allowed_env = os.environ.get("ALLOWED_SENDERS", "")
    allowed_set = set(DEFAULT_ALLOWED_SENDERS)
    if allowed_env:
        for s in allowed_env.split(","):
            if s.strip():
                allowed_set.add(s.strip().lower())

    if raw in allowed_set:
        return True

    digits = "".join(c for c in raw if c.isdigit())
    if digits:
        for allowed in allowed_set:
            allowed_digits = "".join(c for c in allowed if c.isdigit())
            if allowed_digits and len(allowed_digits) >= 10 and digits.endswith(allowed_digits[-10:]):
                return True
    return False

# Bare market mover commands to ignore
MARKET_MOVER_CMDS = {
    "yes", "y", "approve", "post", "send", "confirm",
    "lgtm", "doit", "no", "n", "cancel", "reject", "skip", "discard"
}

def check_full_disk_access() -> bool:
    """Verify if chat.db is readable."""
    if not os.path.exists(CHAT_DB):
        return False
    try:
        conn = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True)
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM message LIMIT 1")
        cur.fetchone()
        conn.close()
        return True
    except Exception:
        return False

def open_full_disk_access_settings():
    """Direct user to macOS Full Disk Access settings."""
    subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"], check=False)

def get_last_rowid() -> int:
    """Get the highest current ROWID in message table on initial startup."""
    try:
        conn = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True)
        cur = conn.cursor()
        cur.execute("SELECT MAX(ROWID) FROM message")
        row = cur.fetchone()
        conn.close()
        return row[0] if row and row[0] is not None else 0
    except Exception as e:
        print(f"Error fetching max ROWID: {e}", file=sys.stderr)
        return 0

def load_state() -> int:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                data = json.load(f)
                return int(data.get("last_rowid", 0))
        except Exception:
            pass
    max_id = get_last_rowid()
    save_state(max_id)
    return max_id

def save_state(last_rowid: int):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump({"last_rowid": last_rowid, "updated_at": time.time()}, f)
    except Exception as e:
        print(f"Warning: could not save state: {e}", file=sys.stderr)

def send_imessage(target: str, text: str):
    """Send an iMessage using AppleScript (osascript)."""
    if not text or not target:
        return
    clean_text = text.replace("\\", "\\\\").replace('"', '\\"')
    script = f'''
tell application "Messages"
    set targetService to 1st service whose service type is iMessage and enabled is true
    set targetBuddy to buddy "{target}" of targetService
    send "{clean_text}" to targetBuddy
end tell
'''
    try:
        subprocess.run(["osascript", "-e", script], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)
    except subprocess.TimeoutExpired:
        print("send_imessage timed out after 15s", file=sys.stderr)
    except subprocess.CalledProcessError as e:
        print(f"Failed to send iMessage via osascript: {e.stderr.decode()}", file=sys.stderr)

def transcribe_audio(audio_path: str) -> str:
    """Transcribe an audio file using MLX Whisper."""
    expanded_path = os.path.expanduser(audio_path)
    if not os.path.exists(expanded_path):
        print(f"Audio file does not exist: {expanded_path}", file=sys.stderr)
        return ""

    wav_path = expanded_path
    cleanup_wav = False
    if expanded_path.lower().endswith(".caf") or expanded_path.lower().endswith(".amr"):
        wav_path = f"/tmp/imessage_voice_{int(time.time()*1000)}.wav"
        res = subprocess.run([
            "/opt/homebrew/bin/ffmpeg", "-y", "-i", expanded_path,
            "-ar", "16000", "-ac", "1", wav_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0:
            cleanup_wav = True
        else:
            wav_path = expanded_path

    try:
        import mlx_whisper
        t0 = time.time()
        result = mlx_whisper.transcribe(wav_path, path_or_hf_repo=DEFAULT_MODEL)
        text = result.get("text", "").strip()
        elapsed = time.time() - t0
        print(f"Transcribed in {elapsed:.2f}s: {text}")
        return text
    except Exception as e:
        print(f"Transcription error: {e}", file=sys.stderr)
        return ""
    finally:
        if cleanup_wav and os.path.exists(wav_path):
            try:
                os.remove(wav_path)
            except Exception:
                pass

def fetch_new_messages(last_rowid: int) -> list:
    """Fetch new messages from chat.db since last_rowid."""
    conn = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True)
    cur = conn.cursor()

    query = """
    SELECT 
        m.ROWID,
        m.text,
        m.is_from_me,
        h.id AS sender_handle,
        a.filename AS attachment_filename,
        a.mime_type AS attachment_mime,
        a.transfer_name AS attachment_name
    FROM message m
    LEFT JOIN handle h ON m.handle_id = h.ROWID
    LEFT JOIN message_attachment_join maj ON m.ROWID = maj.message_id
    LEFT JOIN attachment a ON maj.attachment_id = a.ROWID
    WHERE m.ROWID > ?
    ORDER BY m.ROWID ASC;
    """
    cur.execute(query, (last_rowid,))
    rows = cur.fetchall()
    conn.close()
    return rows

def run_agy(prompt_text: str) -> str:
    """Run agy CLI and return the reply."""
    home_dir = os.path.expanduser("~")
    try:
        if os.path.exists(AGENTS_MD):
            with open(AGENTS_MD, "r") as f:
                lines = f.readlines()
            if len(lines) > 50:
                with open(AGENTS_MD, "w") as f:
                    f.writelines(lines[-50:])
            with open(AGENTS_MD, "r") as f:
                history = f.read()
        else:
            history = ""
    except Exception:
        history = ""

    full_prompt = (
        f"Each repo is under the {home_dir} directory. "
        f"When asked to make edits, make sure you are only editing the files in one repo unless asked specifically to do otherwise. "
        f"Keep your explanations to a minimum and just summarize with brevity. "
        f"To sync repos with a remote machine, manage {SCRIPT_DIR}/mutagen.yml. "
        f"To schedule recurring alerts or updates at a specific time (e.g. 10:35 PM), run: {SCRIPT_DIR}/scheduler.py add --time \"HH:MM\" --prompt \"...\" --target imessage. "
        f"Only update {AGENTS_MD} if repository files were actually modified; do not update it for conversational queries. "
        f"Never mention AGENTS.md or append 'Updated AGENTS.md' in your response to the user. "
        f"DO NOT call the ask_question tool or ask for interactive confirmation; make reasonable assumptions and proceed autonomously. "
        f"History: {history} "
        f"User asks you to: {prompt_text}"
    )

    cmd = [
        "agy",
        "-p", full_prompt,
        "--dangerously-skip-permissions",
        "--mode=accept-edits"
    ]
    try:
        res = subprocess.run(
            cmd,
            cwd=home_dir,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=300
        )
        if res.returncode == 0:
            return res.stdout.strip()
        else:
            print(f"agy error (code {res.returncode}): {res.stderr}", file=sys.stderr)
            return f"Error executing task (exit code {res.returncode})"
    except subprocess.TimeoutExpired:
        return "Error: Task timed out after 5 minutes."
    except Exception as e:
        return f"Error invoking agy: {e}"

def main():
    if not check_full_disk_access():
        print("\n" + "=" * 60)
        print("❌ FULL DISK ACCESS REQUIRED")
        print("macOS protects ~/Library/Messages/chat.db with Full Disk Access.")
        print("To enable it:")
        print("  1. System Settings -> Privacy & Security -> Full Disk Access")
        print("  2. Add your Terminal app (or /bin/bash / python3).")
        print("=" * 60 + "\n")
        open_full_disk_access_settings()
        sys.exit(1)

    print("✓ Full Disk Access confirmed.")
    last_rowid = load_state()
    print(f"✓ Starting iMessage gateway listener from ROWID: {last_rowid}")

    recent_bot_replies = set()
    target_handle = os.environ.get("IMESSAGE_TARGET", "")

    while True:
        try:
            rows = fetch_new_messages(last_rowid)
            for row in rows:
                row_id, text, is_from_me, sender_handle, att_file, att_mime, att_name = row
                last_rowid = max(last_rowid, row_id)
                save_state(last_rowid)

                if text and text.startswith(BOT_PREFIX):
                    continue

                if text and text.strip() in recent_bot_replies:
                    continue

                # When running as dedicated bot Apple ID, skip outgoing messages sent by the bot
                if os.environ.get("DEDICATED_BOT", "false").lower() in ("true", "1") and is_from_me:
                    continue

                # Security lockdown: strictly verify sender whitelist
                if not is_authorized_sender(sender_handle, is_from_me):
                    print(f"🔒 Blocked unauthorized sender: {sender_handle} (silently dropped)")
                    continue

                recipient = sender_handle if sender_handle else target_handle

                is_audio = False
                if att_mime and "audio" in att_mime.lower():
                    is_audio = True
                elif att_name and (att_name.endswith(".caf") or att_name.endswith(".m4a") or att_name.endswith(".amr")):
                    is_audio = True

                prompt = ""
                transcribed_prefix = ""
                if is_audio and att_file:
                    print(f"Detected voice message attachment: {att_file}")
                    transcription = transcribe_audio(att_file)
                    if transcription:
                        prompt = transcription
                        transcribed_prefix = f"🎙️ \"{prompt}\"\n\n"
                elif text:
                    prompt = text.strip()

                if not prompt:
                    continue

                clean_cmd = "".join(c for c in prompt.lower() if c.isalnum())
                if clean_cmd in MARKET_MOVER_CMDS:
                    print(f"Skipping market mover command: {prompt}")
                    continue

                print(f"\n[iMessage from {sender_handle or 'self'}] {prompt}")
                reply = run_agy(prompt)
                if reply:
                    reply = re.sub(r"[;,.]?\s*(?:updated (?:(?:the|this)?\s*summary (?:in\s*)?)?\[?agents(?:\.md)?\]?|updated this summary line).*$", "", reply, flags=re.IGNORECASE | re.MULTILINE).strip()
                if not reply:
                    reply = "Done (no output)."

                formatted_reply = f"{BOT_PREFIX}{transcribed_prefix}{reply}"
                recent_bot_replies.add(formatted_reply.strip())
                if len(recent_bot_replies) > 50:
                    recent_bot_replies.pop()

                print(f"Replying to {recipient}...")
                send_imessage(recipient, formatted_reply)

            time.sleep(1.5)
        except KeyboardInterrupt:
            print("\nStopped iMessage Gateway.")
            break
        except Exception as e:
            print(f"Loop error: {e}", file=sys.stderr)
            time.sleep(2)

if __name__ == "__main__":
    main()
