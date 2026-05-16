#!/usr/bin/env python3
"""
Telegram Bot → OpenAI Codex 远程控制脚本
用法：在 Telegram 发送 /codex 你的任务描述
"""

import json
import itertools
import selectors
import subprocess
import requests
import threading
import time
import os

# ========== 配置区 ==========
def required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value else default


BOT_TOKEN = required_env("TELEGRAM_BOT_TOKEN")
ALLOWED_CHAT_ID = required_env("TELEGRAM_ALLOWED_CHAT_ID")
WORK_DIR = os.path.expanduser(os.environ.get("TELECODEX_WORK_DIR", "~/telegram_bot"))
HEARTBEAT_INTERVAL = env_int("TELECODEX_HEARTBEAT_INTERVAL", 30)
WARN_TIMEOUT = env_int("TELECODEX_WARN_TIMEOUT", 180)
HARD_TIMEOUT = env_int("TELECODEX_HARD_TIMEOUT", 300)
# ============================

BASE_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"
offset = 0
task_counter = itertools.count(1)


def send_message(text: str, chat_id: str = ALLOWED_CHAT_ID, reply_to_message_id: int | None = None):
    """发送消息回 Telegram"""
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "Markdown"
    }
    if reply_to_message_id:
        payload["reply_parameters"] = {"message_id": reply_to_message_id}

    try:
        resp = requests.post(f"{BASE_URL}/sendMessage", json=payload, timeout=10)

        if not resp.ok:
            print(f"[发送消息失败] HTTP {resp.status_code}: {resp.text}")
            payload.pop("parse_mode", None)
            requests.post(f"{BASE_URL}/sendMessage", json=payload, timeout=10)
    except Exception as e:
        print(f"[发送消息失败] {e}")


def next_task_id() -> str:
    """生成短任务 ID，方便 TG 并行任务区分"""
    return f"T{next(task_counter):04d}"


def task_prefix(ctx: dict) -> str:
    prefix = f"[{ctx['task_id']}]"
    if ctx.get("session_id"):
        prefix += f" [`{ctx['session_id']}`]"
    return prefix


def send_task_message(ctx: dict, text: str):
    """发送任务消息：带任务 ID，并回复原始 /codex 消息"""
    send_message(
        f"{task_prefix(ctx)}\n{text}",
        chat_id=ctx["chat_id"],
        reply_to_message_id=ctx.get("reply_to_message_id"),
    )


def heartbeat_worker(stop_event: threading.Event, start_time: float, ctx: dict):
    """
    后台线程：每隔 HEARTBEAT_INTERVAL 秒发一次心跳
    超过 WARN_TIMEOUT 秒后额外发超时警告
    """
    warned = False
    while not stop_event.is_set():
        stop_event.wait(timeout=HEARTBEAT_INTERVAL)
        if stop_event.is_set():
            break

        elapsed = int(time.time() - start_time)

        if not warned and elapsed >= WARN_TIMEOUT:
            send_task_message(
                ctx,
                f"⚠️ *任务已运行 {elapsed} 秒，耗时较长...*\n"
                f"Codex 仍在工作，请耐心等待（最长 {HARD_TIMEOUT} 秒后强制终止）。"
            )
            warned = True
        else:
            send_task_message(ctx, f"⏳ 任务执行中，已等待 *{elapsed}* 秒...")


def truncate_text(text: str, limit: int = 3000) -> str:
    """限制 Telegram 单条消息长度"""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n\n（内容过长，已截断）"


def summarize_command(command: str) -> str:
    """压缩 Codex 执行的 shell 命令，避免 TG 过长"""
    return truncate_text(command.replace("\n", " "), 300)


def handle_codex_event(event: dict, state: dict, ctx: dict):
    """把 Codex JSON 事件转换成 Telegram 关键节点消息"""
    event_type = event.get("type")

    if event_type == "thread.started":
        thread_id = event.get("thread_id", "")
        state["thread_id"] = thread_id
        ctx["session_id"] = thread_id
        send_task_message(ctx, f"🧵 *Codex 会话已创建*\n`{thread_id}`")
        return

    if event_type == "turn.started":
        send_task_message(ctx, "🧠 *Codex 开始思考/执行...*")
        return

    if event_type != "item.completed" and event_type != "item.started":
        return

    item = event.get("item", {})
    item_type = item.get("type")
    status = item.get("status", "completed")

    if item_type == "command_execution":
        command = item.get("command", "")

        if event_type == "item.started":
            send_task_message(ctx, f"🛠️ *正在执行命令*\n`{summarize_command(command)}`")
            return

        exit_code = item.get("exit_code")
        output = item.get("aggregated_output", "").strip()
        state["commands"].append({
            "command": command,
            "exit_code": exit_code,
            "output": output,
        })

        icon = "✅" if exit_code == 0 else "⚠️"
        message = f"{icon} *命令完成*（退出码 {exit_code}）\n`{summarize_command(command)}`"
        if output:
            message += f"\n```\n{truncate_text(output, 1200)}\n```"
        send_task_message(ctx, message)
        return

    if item_type == "agent_message":
        message_text = item.get("text", "").strip()
        if message_text:
            state["final_message"] = message_text
            send_task_message(ctx, f"💬 *Codex 回复*\n{truncate_text(message_text, 3000)}")
        return

    if item_type:
        send_task_message(ctx, f"📌 *Codex 节点完成*\n`{item_type}` / `{status}`")


def run_codex(prompt: str, ctx: dict):
    """执行 codex 命令，流式上报关键节点和最终结果"""
    send_task_message(ctx, f"⚙️ *开始执行任务：*\n{prompt}")
    os.makedirs(WORK_DIR, exist_ok=True)

    start_time = time.time()
    stop_event = threading.Event()
    hb_thread = threading.Thread(
        target=heartbeat_worker,
        args=(stop_event, start_time, ctx),
        daemon=True
    )
    hb_thread.start()

    process = None
    state = {
        "thread_id": "",
        "commands": [],
        "final_message": "",
        "stderr": [],
        "raw_stdout": [],
        "event_errors": [],
    }

    try:
        process = subprocess.Popen(
            [
                "codex",
                "-a", "never",
                "-s", "danger-full-access",
                "exec",
                "--skip-git-repo-check",
                "--json",
                prompt,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=WORK_DIR,
            env=os.environ,
            bufsize=1,
        )

        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ, "stdout")
        selector.register(process.stderr, selectors.EVENT_READ, "stderr")

        while True:
            elapsed = int(time.time() - start_time)
            if elapsed >= HARD_TIMEOUT and process.poll() is None:
                process.kill()
                send_task_message(ctx, f"⏰ *强制超时！*（{elapsed} 秒）\n任务已被终止。")
                break

            events = selector.select(timeout=1)
            for key, _ in events:
                line = key.fileobj.readline()
                if not line:
                    try:
                        selector.unregister(key.fileobj)
                    except Exception:
                        pass
                    continue

                line = line.strip()
                if not line:
                    continue

                if key.data == "stderr":
                    state["stderr"].append(line)
                    if "Reading additional input from stdin" not in line:
                        print(f"[codex stderr] {line}")
                    continue

                state["raw_stdout"].append(line)
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    print(f"[codex stdout] {line}")
                    continue

                try:
                    handle_codex_event(event, state, ctx)
                except Exception as e:
                    print(f"[事件解析失败] {e}: {line}")
                    state["event_errors"].append(str(e))

            if process.poll() is not None:
                for stream_name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
                    for line in stream:
                        line = line.strip()
                        if not line:
                            continue
                        if stream_name == "stderr":
                            state["stderr"].append(line)
                            continue
                        state["raw_stdout"].append(line)
                        try:
                            try:
                                handle_codex_event(json.loads(line), state, ctx)
                            except Exception as e:
                                print(f"[事件解析失败] {e}: {line}")
                                state["event_errors"].append(str(e))
                        except json.JSONDecodeError:
                            print(f"[codex stdout] {line}")
                break

        return_code = process.wait(timeout=5)
        elapsed = int(time.time() - start_time)

        if return_code == 0:
            final_message = state["final_message"] or "执行完毕，无最终文本。"
            summary = (
                f"🏁 *任务结束*（耗时 {elapsed} 秒）\n"
                f"命令数：{len(state['commands'])}\n"
                f"最终回复：\n{truncate_text(final_message, 3000)}"
            )
            send_task_message(ctx, summary)
        else:
            details = "\n".join(state["stderr"][-10:]) or "\n".join(state["raw_stdout"][-10:]) or "无错误详情"
            send_task_message(
                ctx,
                f"⚠️ *Codex 执行失败*（耗时 {elapsed} 秒，退出码 {return_code}）\n"
                f"```\n{truncate_text(details, 3000)}\n```"
            )

    except FileNotFoundError:
        send_task_message(ctx, "❌ 找不到 `codex` 命令，请确认已运行：\n`npm install -g @openai/codex`")
    except Exception as e:
        send_task_message(ctx, f"❌ 执行出错：{e}")
    finally:
        if process and process.poll() is None:
            process.kill()
        stop_event.set()
        hb_thread.join(timeout=5)


def handle_message(msg: dict):
    """处理收到的消息"""
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = msg.get("text", "").strip()

    if chat_id != ALLOWED_CHAT_ID:
        print(f"[忽略] 非白名单用户: {chat_id}")
        return

    print(f"[收到] {text}")

    if text == "/start":
        send_message(
            "👋 你好！我是你的 Codex 远程助手。\n\n"
            "📌 *使用方法：*\n"
            "`/codex 你的任务描述`\n\n"
            "📁 *当前工作目录：*\n"
            f"`{WORK_DIR}`\n\n"
            "💡 *示例：*\n"
            "`/codex 写一个Python脚本读取CSV文件并统计行数`"
        )
    elif text.startswith("/codex "):
        prompt = text[7:].strip()
        if prompt:
            ctx = {
                "task_id": next_task_id(),
                "chat_id": chat_id,
                "reply_to_message_id": msg.get("message_id"),
            }
            worker = threading.Thread(
                target=run_codex,
                args=(prompt, ctx),
                daemon=True,
                name=f"codex-{ctx['task_id']}",
            )
            worker.start()
            send_task_message(ctx, "📥 *任务已加入后台执行队列*\n后续进度都会回复到这条指令。")
        else:
            send_message("⚠️ 请在 `/codex` 后面加上任务描述。", chat_id=chat_id, reply_to_message_id=msg.get("message_id"))
    elif text == "/codex":
        send_message("⚠️ 用法：`/codex 你的任务描述`", chat_id=chat_id, reply_to_message_id=msg.get("message_id"))
    elif text == "/pwd":
        send_message(f"📁 当前工作目录：\n`{WORK_DIR}`")
    elif text == "/ls":
        try:
            files = os.listdir(WORK_DIR)
            file_list = "\n".join(files) if files else "（空目录）"
            send_message(f"📂 *{WORK_DIR}*\n```\n{file_list}\n```")
        except Exception as e:
            send_message(f"❌ 读取目录失败：{e}")
    elif text == "/help":
        send_message(
            "📖 *可用命令：*\n\n"
            "`/codex <任务>` — 让 Codex 执行任务\n"
            "`/pwd` — 查看工作目录\n"
            "`/ls` — 列出工作目录文件\n"
            "`/help` — 显示帮助"
        )


def main():
    global offset
    print(f"🚀 Bot 已启动！工作目录：{WORK_DIR}")
    print(f"📡 监听 Telegram 消息中...")
    send_message("🟢 *Bot 已上线！*\n发送 `/help` 查看使用方法。")

    while True:
        try:
            resp = requests.get(
                f"{BASE_URL}/getUpdates",
                params={"offset": offset, "timeout": 30},
                timeout=35
            )
            updates = resp.json().get("result", [])

            for update in updates:
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                if msg:
                    handle_message(msg)

        except requests.exceptions.ConnectionError:
            print("[网络] 连接断开，5秒后重试...")
            time.sleep(5)
        except Exception as e:
            print(f"[错误] {e}")
            time.sleep(2)


if __name__ == "__main__":
    main()
