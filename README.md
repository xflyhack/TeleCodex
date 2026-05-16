# TeleCodex

TeleCodex is a small Telegram bot that lets you run OpenAI Codex CLI tasks remotely from Telegram.

It supports:

- `/codex <prompt>` to start a Codex task
- parallel Codex tasks using background threads
- per-task IDs like `[T0001]`
- Telegram reply threading so progress messages point back to the original command
- Codex session/thread IDs in progress messages for later follow-up
- streaming Codex JSON events into Telegram progress updates
- heartbeat, long-running warnings, and hard timeout handling

## Requirements

- Python 3.10+
- `requests`
- Codex CLI installed and authenticated
- A Telegram bot token from BotFather
- Your allowed Telegram chat ID

Install Codex CLI if needed:

```bash
npm install -g @openai/codex
codex --version
```

## Setup

Clone the repo:

```bash
git clone git@github.com:xflyhack/TeleCodex.git
cd TeleCodex
```

Create a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Create your environment file:

```bash
cp .env.example .env
```

Edit `.env` and replace the placeholders:

```bash
TELEGRAM_BOT_TOKEN=your_botfather_token
TELEGRAM_ALLOWED_CHAT_ID=your_telegram_chat_id
TELECODEX_WORK_DIR=~/telegram_bot
```

Load the environment and run:

```bash
set -a
source .env
set +a
.venv/bin/python telegram_codex_bot.py
```

## Configuration

Required variables:

| Variable | Description |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from BotFather. Do not commit this value. |
| `TELEGRAM_ALLOWED_CHAT_ID` | Only this Telegram chat ID is allowed to control the bot. |

Optional variables:

| Variable | Default | Description |
| --- | --- | --- |
| `TELECODEX_WORK_DIR` | `~/telegram_bot` | Working directory where Codex commands run. |
| `TELECODEX_HEARTBEAT_INTERVAL` | `30` | Seconds between heartbeat messages. |
| `TELECODEX_WARN_TIMEOUT` | `180` | Seconds before long-running warning. |
| `TELECODEX_HARD_TIMEOUT` | `300` | Seconds before force-killing a Codex task. |

## Usage

In Telegram:

```text
/start
/help
/pwd
/ls
/codex 运行 pwd，然后告诉我当前目录
```

For each `/codex` command, TeleCodex replies to the original Telegram message and prefixes progress messages with a task ID. After Codex starts, messages also include the Codex session/thread ID.

Example:

```text
[T0001] [`019e31a7-4299-7983-91e2-4447aa75981b`]
💬 Codex 回复
当前目录是 `/Users/you/project`。
```

## Security Notes

- Never hard-code or commit your Telegram bot token.
- `.env` is ignored by Git.
- Keep `TELEGRAM_ALLOWED_CHAT_ID` set so unknown users cannot control your machine.
- This bot runs Codex with `danger-full-access`; only run it on a machine and chat account you trust.
- If a token was ever committed or shared, revoke it in BotFather and generate a new one.

## License

MIT
