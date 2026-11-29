"""Telegram bot handlers. Config and state are injected by run()."""

import asyncio
import html
import time

from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters

from . import llm
from .lock import InstanceLock
from .state import ChatState

CFG = None
STATE = None
MSG_LIMIT = 4000  # Telegram max is 4096, leave headroom
EDIT_INTERVAL = 1.2  # seconds between message edits while streaming

_lock = asyncio.Lock()


# ---------- text sizing ----------

def _utf16_len(text):
    """Telegram's 4096 limit counts UTF-16 code units, not code points."""
    return len(text.encode("utf-16-le")) // 2


def _chunk_text(text, limit=MSG_LIMIT):
    """Split `text` into chunks of at most `limit` UTF-16 code units."""
    chunks, current, size = [], [], 0
    for ch in text:
        width = _utf16_len(ch)
        if size + width > limit and current:
            chunks.append("".join(current))
            current, size = [], 0
        current.append(ch)
        size += width
    if current:
        chunks.append("".join(current))
    return chunks


def _truncate_utf16(text, limit):
    """Return `text` cut to at most `limit` UTF-16 code units."""
    if _utf16_len(text) <= limit:
        return text
    out, size = [], 0
    for ch in text:
        width = _utf16_len(ch)
        if size + width > limit:
            break
        out.append(ch)
        size += width
    return "".join(out)


# ---------- streaming reply ----------

async def _keep_typing(chat):
    try:
        while True:
            await asyncio.sleep(4)
            await chat.send_action("typing")
    except asyncio.CancelledError:
        pass


async def _refresh_messages(sent, reply_to, text):
    """Edit/send messages so `sent` together show `text` (chunked to MSG_LIMIT)."""
    text = text or "…"
    chunks = _chunk_text(text)
    for i, chunk in enumerate(chunks):
        try:
            if i < len(sent):
                if sent[i].text != chunk:
                    sent[i] = await sent[i].edit_text(chunk)
            else:
                sent.append(await reply_to.reply_text(chunk))
        except Exception as e:
            print("Message update failed:", e)
    # If the final text is shorter than what was streamed (e.g. an error
    # replaced partial output), drop the now-superfluous messages.
    while len(sent) > len(chunks):
        extra = sent.pop()
        try:
            await extra.delete()
        except Exception as e:
            print("Could not delete extra message:", e)


async def _generate_and_reply(message):
    """Stream a completion for the current state and deliver it via `message`."""
    loop = asyncio.get_running_loop()
    q = asyncio.Queue()
    payload = llm.build_payload(STATE.model, STATE.messages(),
                                think=STATE.think, temperature=STATE.temperature)

    def worker():
        try:
            for kind, text in llm.stream_chat(CFG.base_url, payload):
                loop.call_soon_threadsafe(q.put_nowait, (kind, text))
            loop.call_soon_threadsafe(q.put_nowait, ("done", ""))
        except Exception as e:
            loop.call_soon_threadsafe(q.put_nowait, ("error", str(e)))

    worker_task = asyncio.create_task(asyncio.to_thread(worker))
    typing_task = asyncio.create_task(_keep_typing(message.chat))
    await message.chat.send_action("typing")

    sent = [await message.reply_text("…")]
    thinking_parts, answer_parts = [], []
    error = None
    last_edit = 0.0

    while True:
        kind, text = await q.get()
        if kind == "done":
            break
        if kind == "error":
            error = text
            break
        (thinking_parts if kind == "think" else answer_parts).append(text)
        now = time.monotonic()
        if now - last_edit >= EDIT_INTERVAL:
            last_edit = now
            display = "".join(answer_parts) or "💭 thinking…"
            await _refresh_messages(sent, message, display)

    typing_task.cancel()
    await worker_task

    if error:
        print("Request failed:", error)
        await _refresh_messages(sent, message, "Request failed: " + error)
        return

    thinking = "".join(thinking_parts).strip()
    answer = "".join(answer_parts)
    # Fallback for models that embed <think> tags in content instead of reasoning_content
    if "</think>" in answer:
        before, after = answer.split("</think>", 1)
        thinking = (thinking + "\n" + before.replace("<think>", "")).strip()
        answer = after.strip()

    await _refresh_messages(sent, message, answer or "(empty reply)")
    # Don't persist an empty assistant turn: some backends reject empty content
    # on the next request.
    if answer.strip():
        STATE.history.append({"role": "assistant", "content": answer})
        STATE.save()

    if thinking:
        print("\n--- THINKING ---\n" + thinking + "\n--- END THINKING ---\n")
        shown = _truncate_utf16(thinking, 3500)
        if shown != thinking:
            shown += "\n… (truncated)"
        try:
            await message.reply_html("<blockquote expandable>"
                                     + html.escape(shown) + "</blockquote>")
        except Exception as e:
            print("Could not send thinking message:", e)


# ---------- helpers ----------

def _is_allowed(update):
    return update.effective_user and update.effective_user.id in CFG.allowed_users


def _arg_text(update):
    """Everything after the command name, preserving newlines.

    Splitting on any whitespace (not just the first space) matters when the
    prompt starts on the next line: ``/system`` then Shift+Enter then text.
    """
    parts = update.message.text.split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def _check_backend():
    names = llm.list_models(CFG.base_url)
    if names is None:
        return "Cannot reach backend at " + CFG.base_url
    if STATE.model in names:
        return "Backend OK, model found: " + STATE.model
    return "Backend reachable but model not found. Installed: " + ", ".join(names)


# ---------- command handlers ----------

HELP_TEXT = (
    "Just send me a message and I'll pass it to your local model.\n\n"
    "Commands:\n"
    "/system - show or set the system prompt\n"
    "/preset - save and switch prompt presets\n"
    "/model - list or switch models\n"
    "/think - toggle thinking on/off\n"
    "/temp - set temperature\n"
    "/reset - clear the conversation\n"
    "/retry - regenerate the last reply\n"
    "/undo - remove the last exchange\n"
    "/users - manage allowed users\n"
    "/settings - show current settings\n"
    "/ping - check the bot and backend"
)


async def start_cmd(update, ctx):
    if not _is_allowed(update):
        return
    await update.message.reply_text("Hi! " + HELP_TEXT)


async def help_cmd(update, ctx):
    if not _is_allowed(update):
        return
    await update.message.reply_text(HELP_TEXT)


async def ping(update, ctx):
    if not _is_allowed(update):
        return
    await update.message.reply_text("Bot is alive.\n" + _check_backend())


async def system_cmd(update, ctx):
    if not _is_allowed(update):
        return
    arg = _arg_text(update)
    if not arg:
        await update.message.reply_text(
            "Current system prompt:\n" + (STATE.system_prompt or "(none)"))
    elif arg == "clear":
        STATE.system_prompt = ""
        STATE.save()
        await update.message.reply_text("System prompt cleared.")
    else:
        STATE.system_prompt = arg
        STATE.save()
        await update.message.reply_text("System prompt set ✅")


async def preset_cmd(update, ctx):
    if not _is_allowed(update):
        return
    arg = _arg_text(update)
    if not arg or arg == "list":
        if STATE.presets:
            lines = ["Saved presets:"] + ["• " + n for n in sorted(STATE.presets)]
            await update.message.reply_text("\n".join(lines))
        else:
            await update.message.reply_text(
                "No presets saved. Use: /preset save <name> <prompt text>")
        return
    if arg.startswith("save "):
        name, _, text = arg[5:].partition(" ")
        if not name or not text.strip():
            await update.message.reply_text("Usage: /preset save <name> <prompt text>")
            return
        STATE.presets[name] = text.strip()
        STATE.save()
        await update.message.reply_text("Preset '" + name + "' saved ✅")
        return
    if arg.startswith("del "):
        name = arg[4:].strip()
        if STATE.presets.pop(name, None) is not None:
            STATE.save()
            await update.message.reply_text("Preset '" + name + "' deleted.")
        else:
            await update.message.reply_text("No preset named '" + name + "'.")
        return
    if arg in STATE.presets:
        STATE.system_prompt = STATE.presets[arg]
        STATE.save()
        await update.message.reply_text("System prompt set from preset '" + arg + "' ✅")
    else:
        await update.message.reply_text("No preset named '" + arg + "'. See /preset list")


async def model_cmd(update, ctx):
    if not _is_allowed(update):
        return
    arg = _arg_text(update)
    if not arg:
        names = llm.list_models(CFG.base_url)
        text = "Current model: " + STATE.model
        if names:
            text += "\n\nInstalled:\n" + "\n".join("• " + n for n in names)
        await update.message.reply_text(text)
        return
    names = llm.list_models(CFG.base_url)
    if names is not None and arg not in names:
        text = "Model '" + arg + "' not found."
        if names:
            text += " Installed:\n" + "\n".join("• " + n for n in names)
        else:
            text += " The backend reports no installed models."
        await update.message.reply_text(text)
        return
    STATE.model = arg
    STATE.save()
    await update.message.reply_text("Model set to " + arg + " ✅")


async def think_cmd(update, ctx):
    if not _is_allowed(update):
        return
    arg = _arg_text(update).lower()
    if arg in ("on", "off"):
        STATE.think = arg == "on"
        STATE.save()
        await update.message.reply_text("Thinking " + arg + " ✅")
    else:
        await update.message.reply_text(
            "Thinking is " + ("on" if STATE.think else "off") + ". Usage: /think on|off")


async def temp_cmd(update, ctx):
    if not _is_allowed(update):
        return
    arg = _arg_text(update).lower()
    if not arg:
        current = STATE.temperature if STATE.temperature is not None else "model default"
        await update.message.reply_text("Temperature: " + str(current)
                                        + "\nUsage: /temp <0.0-2.0> or /temp default")
        return
    if arg == "default":
        STATE.temperature = None
        STATE.save()
        await update.message.reply_text("Temperature reset to model default ✅")
        return
    try:
        value = float(arg)
        if not 0.0 <= value <= 2.0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Usage: /temp <0.0-2.0> or /temp default")
        return
    STATE.temperature = value
    STATE.save()
    await update.message.reply_text("Temperature set to " + str(value) + " ✅")


async def reset_cmd(update, ctx):
    if not _is_allowed(update):
        return
    STATE.history.clear()
    STATE.save()
    await update.message.reply_text("History cleared 🧹 (system prompt unchanged)")


async def undo_cmd(update, ctx):
    if not _is_allowed(update):
        return
    removed = 0
    while STATE.history and removed < 2:
        STATE.history.pop()
        removed += 1
    STATE.save()
    if removed:
        await update.message.reply_text("Removed last exchange ↩️")
    else:
        await update.message.reply_text("History is already empty.")


async def retry_cmd(update, ctx):
    if not _is_allowed(update):
        return
    async with _lock:
        if STATE.history and STATE.history[-1]["role"] == "assistant":
            STATE.history.pop()
        if not STATE.history or STATE.history[-1]["role"] != "user":
            await update.message.reply_text("Nothing to retry.")
            return
        STATE.save()
        print("Retrying last message")
        await _generate_and_reply(update.message)


async def users_cmd(update, ctx):
    if not _is_allowed(update):
        return
    arg = _arg_text(update).lower()
    if not arg:
        lines = ["Allowed users:"] + ["• " + str(u) for u in CFG.allowed_users]
        if update.effective_user.id == CFG.allowed_users[0]:
            lines.append("\nUsage: /users add <id> or /users remove <id>")
        else:
            lines.append("\nOnly the bot owner can change this list.")
        await update.message.reply_text("\n".join(lines))
        return
    if update.effective_user.id != CFG.allowed_users[0]:
        await update.message.reply_text("Only the bot owner can change the user list.")
        return
    parts = arg.split()
    if len(parts) == 2 and parts[0] in ("add", "remove") and parts[1].lstrip("-").isdigit():
        uid = int(parts[1])
        if parts[0] == "add":
            if uid in CFG.allowed_users:
                await update.message.reply_text(str(uid) + " is already allowed.")
            else:
                CFG.allowed_users.append(uid)
                CFG.save()
                await update.message.reply_text("Added user " + str(uid) + " ✅")
        else:
            if len(CFG.allowed_users) <= 1:
                await update.message.reply_text("Cannot remove the last allowed user.")
            elif uid == CFG.allowed_users[0]:
                await update.message.reply_text(
                    "You can't remove yourself. Remove other users, or edit the config file.")
            elif uid in CFG.allowed_users:
                CFG.allowed_users.remove(uid)
                CFG.save()
                await update.message.reply_text("Removed user " + str(uid) + " ✅")
            else:
                await update.message.reply_text(str(uid) + " is not in the allowed list.")
        return
    await update.message.reply_text("Usage: /users, /users add <id>, /users remove <id>")


async def settings_cmd(update, ctx):
    if not _is_allowed(update):
        return
    temp = STATE.temperature if STATE.temperature is not None else "model default"
    prompt = STATE.system_prompt
    if len(prompt) > 100:
        prompt = prompt[:100] + "…"
    lines = [
        "⚙️ Settings",
        "Model: " + STATE.model,
        "Thinking: " + ("on" if STATE.think else "off"),
        "Temperature: " + str(temp),
        "History: " + str(max(0, min(len(STATE.history), STATE.history_limit))) + " messages",
        "System prompt: " + (prompt or "(none)"),
        "Presets: " + (", ".join(sorted(STATE.presets)) or "(none)"),
        "Backend: " + CFG.base_url,
        "Allowed users: " + str(len(CFG.allowed_users)),
    ]
    await update.message.reply_text("\n".join(lines))


# ---------- message handler ----------

async def reply(update, ctx):
    if not _is_allowed(update):
        print("Ignored message from user id", update.effective_user.id)
        return
    if _lock.locked():
        await update.message.reply_text("⏳ Still generating — your message is queued.")
    async with _lock:
        print("Got message:", update.message.text[:50])
        STATE.history.append({"role": "user", "content": update.message.text})
        STATE.save()
        start = time.time()
        await _generate_and_reply(update.message)
        print("Replied in", round(time.time() - start, 1), "seconds")


# ---------- startup ----------

async def _post_init(app):
    await app.bot.set_my_commands([
        ("start", "Show a short intro"),
        ("help", "List commands"),
        ("ping", "Check bot and backend"),
        ("system", "Set / show / clear system prompt"),
        ("preset", "Save / apply / list prompt presets"),
        ("model", "Show installed models or switch"),
        ("think", "Toggle thinking on/off"),
        ("temp", "Set temperature (or 'default')"),
        ("reset", "Clear conversation history"),
        ("retry", "Regenerate last reply"),
        ("undo", "Remove last exchange"),
        ("users", "Manage allowed users"),
        ("settings", "Show current settings"),
    ])


def run(cfg):
    """Start polling. Blocks until interrupted."""
    global CFG, STATE
    # Refuse a second instance before touching state or Telegram: two pollers
    # split updates between them, which silently breaks commands like /system.
    lock = InstanceLock(cfg.lock_path()).acquire()
    try:
        CFG = cfg
        STATE = ChatState(cfg.state_path(), cfg.history_limit)
        STATE.load()
        if not STATE.model:
            STATE.model = cfg.model

        print("Starting bot...")
        print(_check_backend())
        app = ApplicationBuilder().token(cfg.token).post_init(_post_init).build()
        app.add_handler(CommandHandler("start", start_cmd))
        app.add_handler(CommandHandler("help", help_cmd))
        app.add_handler(CommandHandler("ping", ping))
        app.add_handler(CommandHandler("system", system_cmd))
        app.add_handler(CommandHandler("preset", preset_cmd))
        app.add_handler(CommandHandler("model", model_cmd))
        app.add_handler(CommandHandler("think", think_cmd))
        app.add_handler(CommandHandler("temp", temp_cmd))
        app.add_handler(CommandHandler("reset", reset_cmd))
        app.add_handler(CommandHandler("undo", undo_cmd))
        app.add_handler(CommandHandler("retry", retry_cmd))
        app.add_handler(CommandHandler("users", users_cmd))
        app.add_handler(CommandHandler("settings", settings_cmd))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, reply))
        print("Waiting for messages.")
        app.run_polling()
    finally:
        lock.release()
