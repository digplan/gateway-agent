# gateway-agent

A lightweight, always-on AI agent bridge that connects **Discord** and **iMessage** to an AI assistant ([Antigravity CLI](https://github.com/google/anthropic-model-spec)). Messages arrive through Discord's gateway API or macOS iMessage; the agent processes them with `agy`, and replies are posted back to the originating channel.

Runs as a macOS LaunchAgent — boots automatically, reconnects on failure, and stays out of the way.

## Architecture

```
┌──────────────┐     ┌──────────────┐
│   Discord    │     │   iMessage   │
│  (gateway)   │     │  (chat.db)   │
└──────┬───────┘     └──────┬───────┘
       │                    │
       ▼                    ▼
┌──────────────┐     ┌──────────────────┐
│  gateway.sh  │     │ imessage_gateway │
│  (bash loop) │     │    (Python)      │
└──────┬───────┘     └──────┬───────────┘
       │                    │
       └────────┬───────────┘
                │
                ▼
        ┌───────────────┐
        │   agy (CLI)   │
        │  AI assistant │
        └───────┬───────┘
                │
                ▼
        ┌───────────────┐
        │  Reply back   │
        │  to channel   │
        └───────────────┘

        ┌───────────────┐
        │  scheduler.py │  (cron-like alerts,
        │   (daemon)    │   usage monitoring)
        └───────────────┘
```

## Components

| File | Purpose |
|------|---------|
| `gateway.sh` | Main loop — listens to Discord gateway via `apic`, builds prompts, runs `agy`, posts replies. Manages a typing indicator while processing. |
| `imessage_gateway.py` | Polls macOS `chat.db` for new iMessages, transcribes voice memos with [MLX Whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper), runs `agy`, replies via AppleScript. Includes sender whitelist and anti-loop guards. |
| `scheduler.py` | Daemon for recurring scheduled alerts. Supports daily prompts delivered to Discord or iMessage, plus automatic quota usage monitoring with threshold alerts. |
| `on.sh` / `off.sh` | Start and stop the macOS LaunchAgent service. |
| `mutagen.yml.example` | [Mutagen](https://mutagen.io/) config template for real-time bidirectional file sync between machines. Copy to `mutagen.yml` and edit paths. |
| `sync_on.sh` / `sync_off.sh` / `sync_status.sh` | Helpers to manage Mutagen sync sessions. |

## Prerequisites

- **macOS** (LaunchAgent, AppleScript, `chat.db` access)
- **[Antigravity CLI (`agy`)](https://github.com/google/anthropic-model-spec)** — the AI assistant backend
- **[apicat (`apic`)](https://github.com/digplan/apicat)** — for Discord gateway and channel posting
- **Python 3** with `mlx-whisper` (for iMessage voice transcription on Apple Silicon)
- **ffmpeg** (for audio format conversion)
- A **Discord bot token** and channel ID
- **Full Disk Access** granted to your terminal (for iMessage gateway)

## Setup

1. **Clone the repo:**
   ```bash
   git clone https://github.com/digplan/gateway-agent.git
   cd gateway-agent
   ```

2. **Configure Discord credentials:**
   ```bash
   cp com.chris.gateway-agent.plist.example com.chris.gateway-agent.plist
   ```
   Edit the plist and fill in your `DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`, and `DISCORD_WEBHOOK_URL`. Adjust paths to match your system.

3. **Set environment variables** (alternatively, export in `~/.zshrc`):
   ```bash
   export DISCORD_BOT_TOKEN="your-token"
   export DISCORD_CHANNEL_ID="your-channel-id"
   ```

4. **Install the LaunchAgent and start:**
   ```bash
   ./on.sh
   ```

5. **To stop:**
   ```bash
   ./off.sh
   ```

## iMessage Gateway

The iMessage gateway requires **Full Disk Access** for the terminal running Python (to read `~/Library/Messages/chat.db`).

```bash
python3 imessage_gateway.py
```

Voice memos are automatically transcribed using MLX Whisper on Apple Silicon. Configure authorized senders via the `ALLOWED_SENDERS` environment variable (comma-separated).

## Scheduler

The scheduler daemon runs automatically alongside the Discord gateway. You can also manage schedules directly:

```bash
# Add a daily alert
python3 scheduler.py add --time "22:00" --prompt "Check deployment status" --target discord

# List schedules
python3 scheduler.py list

# Remove a schedule
python3 scheduler.py remove <id>

# Check quota usage
python3 scheduler.py usage
```

## File Sync

The agent typically runs on an always-on machine (e.g. a headless server or desktop), while day-to-day development happens on a laptop. Rather than relying on git push/pull to keep repositories in sync between the two, [Mutagen](https://mutagen.io/) provides real-time bidirectional file sync — faster and with less friction.

```bash
cp mutagen.yml.example mutagen.yml  # Edit with your machine-specific paths
./sync_on.sh                        # Start sync
./sync_status.sh                    # Check status
./sync_off.sh                       # Pause sync
```

## Security Notes

- The `.plist` file containing credentials is **gitignored**. Use `com.chris.gateway-agent.plist.example` as a template.
- The iMessage gateway enforces a **sender whitelist** — unauthorized messages are silently dropped.
- Bot replies are prefixed with 🤖 and tracked to prevent echo loops.

## License

[MIT](LICENSE)