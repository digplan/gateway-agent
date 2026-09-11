#!/usr/bin/env python3
"""
scheduler.py - Recurring task and alert scheduler for Gateway Agent
Manages scheduled prompts and delivers outputs to Discord and/or iMessage.
"""

import os
import sys
import time
import json
import uuid
import argparse
import subprocess
import re
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SCHEDULE_FILE = BASE_DIR / "schedules.json"
USAGE_STATE_FILE = BASE_DIR / "usage_state.json"
LOG_FILE = BASE_DIR / "scheduler.log"
AGENTS_MD = BASE_DIR / "AGENTS.md"
HOME_DIR = os.path.expanduser("~")
USAGE_THRESHOLDS = [50, 30, 20, 10]

def log(msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass

def load_schedules() -> list:
    if not SCHEDULE_FILE.exists():
        return []
    try:
        with open(SCHEDULE_FILE, "r") as f:
            return json.load(f)
    except Exception as e:
        log(f"Error reading schedules.json: {e}")
        return []

def save_schedules(schedules: list):
    tmp = SCHEDULE_FILE.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(schedules, f, indent=2)
    tmp.replace(SCHEDULE_FILE)

def add_schedule(time_str: str, prompt: str, target: str = "discord", frequency: str = "daily", label: str = "") -> dict:
    """Validate time format HH:MM (24-hour) and add a new schedule."""
    # Normalize time e.g. 10:35pm -> 22:35
    t_clean = time_str.strip().lower()
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(am|pm)?$", t_clean)
    if not m:
        raise ValueError(f"Invalid time format '{time_str}'. Use HH:MM (e.g. 22:35 or 10:35pm)")
    
    hour = int(m.group(1))
    minute = int(m.group(2))
    ampm = m.group(3)

    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Hour must be 00-23 and minute 00-59 (got {hour}:{minute})")

    norm_time = f"{hour:02d}:{minute:02d}"
    item = {
        "id": str(uuid.uuid4())[:8],
        "time": norm_time,
        "prompt": prompt.strip(),
        "target": target.lower(),
        "frequency": frequency.lower(),
        "label": label.strip() or prompt.strip()[:30],
        "created_at": datetime.now().isoformat(),
        "last_run": None
    }
    schedules = load_schedules()
    schedules.append(item)
    save_schedules(schedules)
    log(f"Added schedule [{item['id']}] at {norm_time} ({target}): {item['label']}")
    return item

def remove_schedule(sched_id: str) -> bool:
    schedules = load_schedules()
    orig_len = len(schedules)
    schedules = [s for s in schedules if s.get("id") != sched_id and s.get("label") != sched_id]
    if len(schedules) < orig_len:
        save_schedules(schedules)
        log(f"Removed schedule {sched_id}")
        return True
    return False

def post_to_discord(text: str):
    """Chunk and post message to Discord using apic discord.channelpost."""
    if not text:
        return
    max_len = 1900
    chunks = []
    s = text
    while len(s) > max_len:
        idx = s.rfind("\n", 0, max_len)
        if idx == -1 or idx < max_len // 2:
            idx = s.rfind(" ", 0, max_len)
        if idx == -1:
            idx = max_len
        chunks.append(s[:idx])
        s = s[idx:].lstrip("\r\n")
    if s:
        chunks.append(s)

    for chunk in chunks:
        env = os.environ.copy()
        env["POST"] = chunk
        res = subprocess.run(["apic", "discord.channelpost"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if res.returncode != 0:
            log(f"Discord post error: {res.stderr.decode()}")
        time.sleep(0.5)

def post_to_imessage(text: str, target: str = ""):
    """Send message via AppleScript to iMessage."""
    if not text or not target:
        return
    clean = text.replace("\\", "\\\\").replace('"', '\\"')
    script = f'''
tell application "Messages"
    set targetService to 1st service whose service type is iMessage and enabled is true
    set targetBuddy to buddy "{target}" of targetService
    send "🤖 [Scheduled Alert]\\n{clean}" to targetBuddy
end tell
'''
    try:
        subprocess.run(["osascript", "-e", script], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as e:
        log(f"iMessage post error: {e.stderr.decode()}")

def run_prompt(prompt: str) -> str:
    """Execute prompt with agy and clean the result."""
    history = ""
    try:
        if AGENTS_MD.exists():
            lines = AGENTS_MD.read_text().splitlines()
            history = "\n".join(lines[-50:])
    except Exception:
        pass

    full_prompt = (
        f"Each repo is under the {HOME_DIR} directory. "
        f"Keep your explanations to a minimum and just summarize with brevity. "
        f"Only update {AGENTS_MD} if repository files were actually modified. "
        f"Never mention AGENTS.md or append 'Updated AGENTS.md' in your response to the user. "
        f"DO NOT call the ask_question tool or ask for interactive confirmation; proceed autonomously. "
        f"History: {history} "
        f"This is a scheduled alert task. User asks you to: {prompt}"
    )

    cmd = [
        "agy",
        "-p", full_prompt,
        "--dangerously-skip-permissions",
        "--mode=accept-edits"
    ]
    try:
        res = subprocess.run(cmd, cwd=HOME_DIR, capture_output=True, text=True, timeout=300)
        output = res.stdout.strip()
        # Clean boilerplate
        output = re.sub(
            r"[;,.]?\s*(?:updated (?:(?:the|this)?\s*summary (?:in\s*)?)?\[?agents(?:\.md)?\]?|updated this summary line).*$",
            "",
            output,
            flags=re.IGNORECASE | re.MULTILINE
        ).strip()
        return output
    except Exception as e:
        log(f"Error running agy: {e}")
        return f"Error executing scheduled alert: {e}"

def dispatch_job(job: dict):
    sched_id = job["id"]
    prompt = job["prompt"]
    target = job.get("target", "discord")
    log(f"Executing scheduled alert [{sched_id}] ({target}): {prompt}")

    reply = run_prompt(prompt)
    if not reply:
        reply = "Scheduled alert finished with no output."

    header = f"⏰ **[Scheduled Alert: {job.get('label', 'Update')}]**\n"
    full_reply = f"{header}{reply}"

    if target in ("discord", "both"):
        post_to_discord(full_reply)
    if target in ("imessage", "both"):
        target_handle = os.environ.get("IMESSAGE_TARGET", "")
        post_to_imessage(reply, target=target_handle)

def check_and_run_due_jobs():
    """Check if any schedule is due right now."""
    schedules = load_schedules()
    if not schedules:
        return

    now = datetime.now()
    now_hm = now.strftime("%H:%M")
    today_ymd = now.strftime("%Y-%m-%d")

    dirty = False
    for job in schedules:
        sched_time = job.get("time")
        last_run = job.get("last_run")
        freq = job.get("frequency", "daily")

        # Check if due this minute and not yet run today
        if sched_time == now_hm and last_run != today_ymd:
            try:
                dispatch_job(job)
                job["last_run"] = today_ymd
                dirty = True
            except Exception as e:
                log(f"Error dispatching job {job.get('id')}: {e}")

    if dirty:
        save_schedules(schedules)

def get_usage() -> dict:
    """Run agy /usage and parse quotas."""
    try:
        res = subprocess.run(
            ["agy", "-p", "/usage", "--dangerously-skip-permissions"],
            capture_output=True,
            text=True,
            timeout=30
        )
        data = {}
        for line in res.stdout.strip().splitlines():
            parts = line.split("\t")
            if len(parts) >= 3:
                model_type = parts[0].strip()
                limit_type = parts[1].strip()
                pct_str = parts[2].strip().rstrip("%")
                reset_time = parts[3].strip() if len(parts) > 3 else ""
                try:
                    pct = int(pct_str)
                    data[f"{model_type} - {limit_type}"] = {"percent": pct, "reset": reset_time}
                except ValueError:
                    pass
        return data
    except Exception as e:
        log(f"Error fetching usage: {e}")
        return {}

def check_usage_alerts(force: bool = False):
    """Check if weekly usage has fallen below threshold and alert via iMessage."""
    data = get_usage()
    if not data:
        return

    weekly_key = "Gemini Models - Weekly Limit Remaining"
    if weekly_key not in data:
        return

    curr_pct = data[weekly_key]["percent"]
    reset_time = data[weekly_key]["reset"]

    state = {"triggered": [], "last_checked": 0, "last_percent": curr_pct}
    if USAGE_STATE_FILE.exists():
        try:
            with open(USAGE_STATE_FILE, "r") as f:
                state = json.load(f)
        except Exception:
            pass

    triggered = set(state.get("triggered", []))

    # Reset tracker if quota replenished (above 50%)
    if curr_pct >= 50 and triggered:
        log(f"Usage reset detected ({curr_pct}%). Resetting triggered thresholds.")
        triggered.clear()

    target_handle = os.environ.get("IMESSAGE_TARGET", "")
    for th in USAGE_THRESHOLDS:
        if curr_pct <= th and (th not in triggered or force):
            icon = "🚨" if th <= 20 else "⚠️"
            alert_msg = (
                f"{icon} Antigravity Usage Alert: Weekly Gemini quota is below {th}% "
                f"(currently {curr_pct}% remaining).\n"
                f"Resets at: {reset_time}"
            )
            log(f"Triggering usage alert for threshold {th}% (current: {curr_pct}%)")
            post_to_imessage(alert_msg, target=target_handle)
            triggered.add(th)

    state["triggered"] = sorted(list(triggered))
    state["last_checked"] = time.time()
    state["last_percent"] = curr_pct
    state["reset_time"] = reset_time

    try:
        with open(USAGE_STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        log(f"Error saving usage state: {e}")

def daemon_loop():
    log("Scheduler daemon started.")
    last_usage_check = 0
    while True:
        try:
            check_and_run_due_jobs()
            # Check usage every 15 minutes (900 seconds)
            now = time.time()
            if now - last_usage_check >= 900:
                last_usage_check = now
                check_usage_alerts()
        except Exception as e:
            log(f"Daemon exception: {e}")
        time.sleep(20)

def main():
    parser = argparse.ArgumentParser(description="Gateway Agent Scheduler")
    sub = parser.add_subparsers(dest="command")

    # add
    p_add = sub.add_parser("add", help="Add a scheduled alert")
    p_add.add_argument("--time", "-t", required=True, help="Time e.g. 22:35 or 10:35pm")
    p_add.add_argument("--prompt", "-p", required=True, help="Prompt instruction to execute")
    p_add.add_argument("--target", default="discord", choices=["discord", "imessage", "both"], help="Where to send alert")
    p_add.add_argument("--label", default="", help="Short label for notification")
    p_add.add_argument("--frequency", default="daily", help="Frequency (default: daily)")

    # list
    sub.add_parser("list", help="List all scheduled alerts")

    # remove
    p_rm = sub.add_parser("remove", help="Remove a schedule by ID or label")
    p_rm.add_argument("id", help="Schedule ID or label")

    # run-now
    p_run = sub.add_parser("run-now", help="Run a schedule immediately by ID")
    p_run.add_argument("id", help="Schedule ID")

    # usage
    sub.add_parser("usage", help="Display current Antigravity quota usage")

    # check-usage
    p_cu = sub.add_parser("check-usage", help="Check quotas and trigger iMessage alert if threshold crossed")
    p_cu.add_argument("--force", action="store_true", help="Send alert even if already triggered")

    # daemon
    sub.add_parser("daemon", help="Run the scheduler background polling loop")

    args = parser.parse_args()

    if args.command == "add":
        try:
            item = add_schedule(args.time, args.prompt, target=args.target, frequency=args.frequency, label=args.label)
            print(f"✓ Added scheduled alert [{item['id']}] at {item['time']} daily ({item['target']})")
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
    elif args.command == "list":
        schedules = load_schedules()
        if not schedules:
            print("No scheduled alerts found.")
            return
        print(f"{'ID':<10} {'TIME':<8} {'TARGET':<10} {'LABEL / PROMPT'}")
        print("-" * 65)
        for s in schedules:
            print(f"{s['id']:<10} {s['time']:<8} {s.get('target','discord'):<10} {s.get('label', s['prompt'])[:35]}")
    elif args.command == "remove":
        if remove_schedule(args.id):
            print(f"✓ Removed schedule {args.id}")
        else:
            print(f"Schedule {args.id} not found.")
            sys.exit(1)
    elif args.command == "run-now":
        schedules = load_schedules()
        match = next((s for s in schedules if s["id"] == args.id), None)
        if match:
            dispatch_job(match)
        else:
            print(f"Schedule {args.id} not found.")
            sys.exit(1)
    elif args.command == "usage":
        data = get_usage()
        if not data:
            print("Could not retrieve usage data.")
            sys.exit(1)
        print(f"{'METRIC':<45} {'REMAINING':<12} {'RESETS AT'}")
        print("-" * 75)
        for k, v in data.items():
            print(f"{k:<45} {v['percent']}%{'':<8} {v.get('reset','')}")
    elif args.command == "check-usage":
        check_usage_alerts(force=args.force)
        print("Usage alert check completed.")
    elif args.command == "daemon":
        daemon_loop()
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
