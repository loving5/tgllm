"""Terminal interface: tgllm setup / run / doctor / config."""

import argparse
import getpass
import json
import os
import sys
import tempfile
import time
import traceback

import requests
from telegram.error import Conflict

from . import __version__, bot, llm
from .config import (Config, ConfigError, DEFAULT_BASE_URL,
                     normalize_base_url)
from .lock import AlreadyRunning
from .state import ChatState

TELEGRAM_API = "https://api.telegram.org"

_color_on = False
_COLORS = {
    "green": "\033[32m", "red": "\033[31m", "yellow": "\033[33m",
    "cyan": "\033[36m", "bold": "\033[1m", "reset": "\033[0m",
}


def _init_color():
    global _color_on
    if sys.stdout.isatty():
        if sys.platform == "win32":
            os.system("")  # enable ANSI VT processing on Windows
        _color_on = True


def _init_stdio():
    """Keep logging from crashing when output is redirected.

    On Windows before Python 3.15, redirected stdout uses the locale code page
    (often cp1252), so printing user text or model output containing emoji
    raises UnicodeEncodeError. UTF-8 with replacement keeps it going. Terminal
    output is left alone.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is None or stream.isatty():
                continue
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def c(text, color):
    return _COLORS[color] + text + _COLORS["reset"] if _color_on else text


def ok(msg):
    print(c("✅ ", "green") + msg)


def fail(msg):
    print(c("❌ ", "red") + msg)


def info(msg):
    print(c("ℹ️  ", "cyan") + msg)


def ask(prompt, default=None, secret=False):
    suffix = " [" + default + "]" if default else ""
    label = c("? ", "bold") + prompt + suffix + ": "
    if secret:
        try:
            value = getpass.getpass(label).strip()
        except (getpass.GetPassWarning, EOFError):
            value = input(label).strip()
    else:
        value = input(label).strip()
    return value or (default or "")


def ask_yes_no(prompt, default=True):
    hint = "Y/n" if default else "y/N"
    value = input(c("? ", "bold") + prompt + " [" + hint + "]: ").strip().lower()
    if not value:
        return default
    return value.startswith("y")


# ---------- telegram helpers ----------

def validate_token(token):
    """Return bot username if valid, 'invalid' if rejected, None if unverifiable."""
    try:
        r = requests.get(TELEGRAM_API + "/bot" + token + "/getMe", timeout=10)
    except requests.RequestException:
        return None
    if r.ok:
        return r.json()["result"].get("username", "?")
    if r.status_code in (401, 404):
        return "invalid"
    return None  # server error / rate limit: can't verify either way


def _ack_updates(token, offset):
    """Best-effort: confirm updates up to `offset` so the bot doesn't replay them."""
    try:
        requests.get(TELEGRAM_API + "/bot" + token + "/getUpdates",
                     params={"offset": offset, "timeout": 0}, timeout=10)
    except requests.RequestException:
        pass


def wait_for_user_message(token, timeout=120):
    """Poll getUpdates until someone messages the bot.

    Returns (user_id, label, status) where status is "ok", "timeout" or
    "conflict" (another bot instance is already polling). Accepts messages
    that arrived before the wait started.
    """
    url = TELEGRAM_API + "/bot" + token + "/getUpdates"
    offset = None
    deadline = time.time() + timeout
    while time.time() < deadline:
        params = {"timeout": 10}
        if offset is not None:
            params["offset"] = offset
        try:
            r = requests.get(url, params=params, timeout=25)
        except requests.RequestException:
            continue
        if r.status_code == 409:
            return None, None, "conflict"
        if not r.ok:
            continue
        try:
            updates = r.json().get("result", [])
        except ValueError:
            continue  # non-JSON error page (proxy, gateway, ...)
        for update in updates:
            offset = update["update_id"] + 1
            msg = update.get("message") or update.get("edited_message")
            if msg and msg.get("from") and not msg["from"].get("is_bot"):
                user = msg["from"]
                label = "@" + user["username"] if user.get("username") \
                    else user.get("first_name", "?")
                _ack_updates(token, offset)
                return user["id"], label, "ok"
    return None, None, "timeout"


# ---------- setup wizard ----------

def _set_base_url(cfg, value):
    """Clean a backend URL and tell the user when it was adjusted."""
    clean, changed = normalize_base_url(value)
    if changed:
        info("Using " + clean
             + " (endpoints are added automatically; /models is not part of the URL)")
    cfg.base_url = clean


def cmd_setup(args):
    cfg = Config(args.config)
    # re-running setup should prefill from the existing config
    if cfg.exists():
        try:
            cfg.load()
        except ConfigError:
            pass  # broken config: the wizard is exactly how you replace it
        if getattr(cfg, "base_url_was_normalized", False):
            info("Using " + cfg.base_url + " (backend URL adjusted)")
    # these attrs only exist when argparse parsed the setup subcommand
    arg_token = getattr(args, "token", None)
    arg_owner_ids = getattr(args, "owner_id", None)
    arg_url = getattr(args, "url", None)
    arg_model = getattr(args, "model", None)
    legacy = {}

    # offer to import a legacy ./config.json (tgllm <= 0.0 style) as defaults
    if os.path.exists("config.json") and os.path.abspath("config.json") != os.path.abspath(cfg.path):
        try:
            with open("config.json", encoding="utf-8") as f:
                legacy = json.load(f)
            info("Found config.json in the current directory — using its values as defaults.")
        except Exception:
            pass

    print(c("\ntgllm setup", "bold") + " — let's get your bot running.\n")

    # --- token ---
    if arg_token:
        cfg.token = arg_token
    else:
        print("Create a bot with @BotFather on Telegram if you haven't yet:")
        print("  https://t.me/BotFather → /newbot → copy the token it gives you.\n")
        while True:
            if cfg.token and ask_yes_no("Keep the saved bot token?", True):
                token = cfg.token
            else:
                token = ask("Bot token", secret=True)
            if not token:
                continue
            print("Validating token...")
            result = validate_token(token)
            if result == "invalid":
                fail("Telegram rejected that token. Check it and try again.")
            elif result is None:
                if ask_yes_no("Cannot reach Telegram right now. Save this token anyway?", False):
                    cfg.token = token
                    break
            else:
                ok("Token valid — your bot is @" + result)
                cfg.token = token
                break

    # --- allowed users ---
    if arg_owner_ids:
        try:
            cfg.allowed_users = [int(i) for i in arg_owner_ids]
        except ValueError:
            fail("--owner-id must be one or more numeric Telegram user IDs.")
            return 1
    else:
        if cfg.allowed_users and ask_yes_no(
                "Keep the existing allowed users ("
                + ", ".join(str(u) for u in cfg.allowed_users) + ")?", True):
            pass
        else:
            cfg.allowed_users = []
            legacy_id = legacy.get("owner_id")
            if legacy_id and ask_yes_no("Use your existing user ID (" + str(legacy_id) + ")?", True):
                cfg.allowed_users.append(int(legacy_id))
            else:
                print("\nTo authorize yourself, tgllm needs your Telegram user ID.")
                print("Just send any message to your bot — I'll watch for it for 2 minutes.")
                print("(If you already sent one, that works too.)\n")
                while not cfg.allowed_users:
                    uid, label, status = wait_for_user_message(cfg.token)
                    if status == "conflict":
                        fail("Another instance of the bot is already polling Telegram.")
                        info("Stop it first (close any running 'tgllm run'), then run setup again.")
                        return 1
                    if uid is None:
                        fail("No message received within 2 minutes.")
                        if ask_yes_no("Try again?", True):
                            continue
                        manual = ask("Enter your numeric user ID manually (e.g. from @userinfobot)")
                        if manual.isdigit():
                            uid, label = int(manual), "manual entry"
                        else:
                            continue
                    ok("Detected user " + label + " (id " + str(uid) + ")")
                    if label != "manual entry" and not ask_yes_no("Is this you?", True):
                        info("Okay, waiting for a different message...")
                        continue
                    cfg.allowed_users.append(uid)
        # Offer to add more whether the owner kept the old list or was detected.
        while ask_yes_no("Add another allowed user?", False):
            print("Ask them to send any message to your bot — watching for 2 minutes...")
            uid, label, status = wait_for_user_message(cfg.token)
            if status == "conflict":
                fail("Another instance of the bot is polling Telegram. Skipping.")
            elif uid is None:
                fail("No message received. Skipping.")
            elif uid in cfg.allowed_users:
                info("That user is already allowed.")
            else:
                ok("Detected user " + label + " (id " + str(uid) + ")")
                cfg.allowed_users.append(uid)

    # --- backend ---
    if arg_url:
        _set_base_url(cfg, arg_url)
    else:
        print("\nWhich OpenAI-compatible backend should the bot use?")
        print("  Ollama:      http://localhost:11434/v1  (default)")
        print("  LM Studio:   http://localhost:1234/v1")
        print("  llama.cpp:   http://localhost:8080/v1\n")
        _set_base_url(cfg, ask(
            "Backend URL",
            default=legacy.get("base_url") or cfg.base_url or DEFAULT_BASE_URL))

    print("Checking " + cfg.base_url + " ...")
    api_key = getattr(cfg, "api_key", None) or None
    models = llm.list_models(cfg.base_url, api_key=api_key)
    if models is None and not api_key:
        status = llm.last_models_status()
        if status in (401, 403):
            info("The backend wants an API key (HTTP " + str(status) + ").")
            if ask_yes_no("Enter an API key now?", True):
                cfg.api_key = ask("API key", secret=True)
                api_key = cfg.api_key
                models = llm.list_models(cfg.base_url, api_key=api_key)
        elif not cfg.base_url.rstrip("/").endswith("/v1"):
            alternative = cfg.base_url.rstrip("/") + "/v1"
            if llm.list_models(alternative) is not None:
                info("Found an OpenAI-compatible API at " + alternative)
                if ask_yes_no("Use " + alternative + "?", True):
                    cfg.base_url = alternative
                    models = llm.list_models(alternative)
    if models is None:
        fail("Cannot reach the backend.")
        info("Start it first, then run setup again. You can still save this "
             "config, but the bot won't work until it's reachable.")
    else:
        ok("Backend reachable, " + str(len(models)) + " model(s) installed.")

    # --- model ---
    if arg_model:
        cfg.model = arg_model
    elif models:
        print("\nPick a default model:")
        for i, name in enumerate(models, 1):
            print("  " + str(i) + ") " + name)
        default_model = legacy.get("model") or cfg.model
        while True:
            choice = ask("Model number or name",
                         default=default_model if default_model in models else None)
            if not choice:
                if default_model:
                    cfg.model = default_model
                    break
                info("Enter a number from the list or a model name.")
                continue
            if choice.isdigit() and 1 <= int(choice) <= len(models):
                cfg.model = models[int(choice) - 1]
                break
            cfg.model = choice
            if choice not in models:
                info("'" + choice + "' is not installed — saving anyway.")
            break
    elif not cfg.model:
        cfg.model = ask("Default model name (e.g. qwen3:14b)",
                        default=legacy.get("model") or None)

    cfg.save()
    print()
    ok("Config saved to " + cfg.path)
    print("\nYou're all set! Start the bot with:  " + c("tgllm run", "bold"))


# ---------- doctor ----------

def cmd_doctor(args):
    cfg = Config(args.config)
    print(c("\ntgllm doctor", "bold") + "\n")

    if not cfg.exists():
        fail("No config file found at " + cfg.path)
        if any(os.environ.get(k) for k in
               ("TGLLM_TOKEN", "TGLLM_ALLOWED_USERS", "TGLLM_BASE_URL", "TGLLM_MODEL")):
            info("TGLLM_* environment variables are ignored without a config file.")
        info("Run 'tgllm setup' to create one.")
        return 1
    ok("Config file: " + cfg.path)
    cfg.load()
    if getattr(cfg, "base_url_was_normalized", False):
        info("Using " + cfg.base_url + " (backend URL adjusted)")

    failures = 0

    def bad(msg):
        nonlocal failures
        failures += 1
        fail(msg)

    if not cfg.token:
        bad("No bot token configured — run 'tgllm setup'.")
    else:
        result = validate_token(cfg.token)
        if result == "invalid":
            bad("Bot token is invalid (Telegram rejected it).")
        elif result is None:
            bad("Could not validate token (network or Telegram error).")
        else:
            ok("Bot token valid (@" + result + ")")

    if cfg.allowed_users:
        ok("Allowed users: " + ", ".join(str(u) for u in cfg.allowed_users))
    else:
        bad("No allowed users configured — nobody will be able to use the bot.")

    api_key = getattr(cfg, "api_key", None) or None
    models = llm.list_models(cfg.base_url, api_key=api_key)
    if models is None:
        status = llm.last_models_status()
        if status in (401, 403):
            bad("Backend at " + cfg.base_url + " requires auth (HTTP "
                + str(status) + "). Set api_key with 'tgllm setup'.")
        else:
            bad("Backend unreachable at " + cfg.base_url
                + " (is it running?)")
    else:
        ok("Backend reachable at " + cfg.base_url + " (" + str(len(models)) + " models)")
        if not cfg.model:
            bad("No default model configured.")
        elif cfg.model in models:
            ok("Default model installed: " + cfg.model)
        else:
            bad("Default model '" + cfg.model + "' is not installed on the backend.")
        if cfg.model:
            probe = llm.check_chat(
                cfg.base_url, cfg.model, api_key=api_key,
                timeout=min(20, getattr(cfg, "request_timeout", 20)))
            if probe.get("ok"):
                ok("Chat works (model " + cfg.model + ", first token "
                   + str(round(probe["latency"], 2)) + "s)")
            else:
                bad("Chat failed: " + probe.get("error", "?"))

    state = cfg.state_path()
    try:
        state_dir = os.path.dirname(os.path.abspath(state))
        os.makedirs(state_dir, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=state_dir):
            pass
        ok("State file location writable: " + state)
    except OSError:
        bad("Cannot write state file at " + state)
    return 1 if failures else 0


# ---------- config / run ----------

def cmd_config(args):
    cfg = Config(args.config)
    if not cfg.exists():
        fail("No config file found at " + cfg.path)
        info("Run 'tgllm setup' to create one.")
        return 1
    cfg.load()
    state = ChatState(cfg.state_path())
    state.load()
    print(c("\ntgllm config", "bold") + "\n")
    print("  Config file:    " + cfg.path)
    print("  State file:     " + cfg.state_path())
    print("  Bot token:      " + cfg.masked_token())
    print("  API key:        " + cfg.masked_api_key())
    print("  Allowed users:  " + (", ".join(str(u) for u in cfg.allowed_users) or "(none)"))
    print("  Backend URL:    " + cfg.base_url)
    print("  Default model:  " + (cfg.model or "(none)"))
    print("  Active model:   " + (state.model or cfg.model or "(none)") + "  (from /model)")
    print("  History limit:  " + str(cfg.history_limit))
    print("  Request timeout:" + " " + str(cfg.request_timeout) + "s")
    print("  Max tokens:     " + str(cfg.max_tokens or "(model default)"))
    print("  Per-user hist.: " + ("yes" if cfg.per_user_history else "no"))
    print("  Stop button:    " + ("yes" if cfg.stop_button else "no"))
    return 0


def cmd_run(args):
    cfg = Config(args.config)
    if not cfg.exists():
        fail("No config file found at " + cfg.path)
        if sys.stdin.isatty() and ask_yes_no("Run the setup wizard now?", True):
            return cmd_setup(args)
        info("Run 'tgllm setup' first.")
        return 1
    cfg.load()
    if getattr(cfg, "base_url_was_normalized", False):
        info("Using " + cfg.base_url + " (backend URL adjusted)")
    if not cfg.token or not cfg.allowed_users:
        fail("Config is incomplete (need token and at least one allowed user).")
        info("Run 'tgllm setup' to fix it.")
        return 1
    result = validate_token(cfg.token)
    if result == "invalid":
        fail("Telegram rejected the bot token.")
        info("Run 'tgllm setup' to configure a valid token.")
        return 1
    if result is None:
        info("Cannot reach Telegram to validate the token — starting anyway.")
    else:
        ok("Bot token valid (@" + result + ")")
    try:
        bot.run(cfg)
    except KeyboardInterrupt:
        print("\nStopped.")
    except AlreadyRunning as e:
        fail(str(e))
        info("Stop the other instance first, then start one bot.")
        return 1
    except Conflict:
        fail("Another process is already polling this bot token (Telegram Conflict).")
        info("Stop the other tgllm instance, or use a different bot token.")
        return 1
    except Exception as e:
        if "token" in str(e).lower():
            fail("Telegram rejected the bot token.")
            info("Run 'tgllm setup' to configure a valid token.")
            return 1
        raise
    return 0


# ---------- entry point ----------

def _pause():
    try:
        input("\nPress Enter to close...")
    except (EOFError, KeyboardInterrupt):
        pass


def interactive_menu(args):
    """Shown when tgllm is launched with no subcommand (e.g. double-clicked)."""
    print(c("\ntgllm " + __version__, "bold") + " — chat with your local LLMs from Telegram\n")
    actions = {"1": cmd_run, "2": cmd_setup, "3": cmd_doctor, "4": cmd_config}
    labels = [("1", "Start the bot"), ("2", "Setup wizard"),
              ("3", "Health check (doctor)"), ("4", "Show current config")]
    while True:
        for key, label in labels:
            print("  " + c(key, "cyan") + ") " + label)
        print("  " + c("q", "cyan") + ") Quit\n")
        try:
            choice = input(c("? ", "bold") + "Choice: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice in ("q", "quit", "exit"):
            return 0
        if choice in actions:
            try:
                result = actions[choice](args)
            except ConfigError as e:
                fail(str(e))
                info("Fix or delete the config file, then run setup again.")
                _pause()
                return 1
            except Exception:
                traceback.print_exc()
                fail("Something went wrong — see the error above.")
                _pause()
                return 1
            if choice == "1":  # run blocks until stopped; pause so the window stays open
                _pause()
                return result or 0
            print()
        else:
            print("Unknown choice.\n")


def main(argv=None):
    _init_stdio()
    _init_color()
    parser = argparse.ArgumentParser(
        prog="tgllm",
        description="Chat with your local LLMs from Telegram.")
    parser.add_argument("--version", action="version", version="tgllm " + __version__)
    parser.add_argument("--config", help="Path to config file (default: per-user config dir)")
    sub = parser.add_subparsers(dest="command")

    # Accept --config after the subcommand too. SUPPRESS keeps the top-level
    # value when the flag is not repeated.
    def add_config(p):
        p.add_argument("--config", default=argparse.SUPPRESS,
                       help="Path to config file")

    p_setup = sub.add_parser("setup", help="Interactive setup wizard")
    add_config(p_setup)
    p_setup.add_argument("--token", help="Telegram bot token")
    p_setup.add_argument("--owner-id", nargs="+", help="Allowed Telegram user ID(s)")
    p_setup.add_argument("--url", help="OpenAI-compatible backend URL")
    p_setup.add_argument("--model", help="Default model name")

    p_run = sub.add_parser("run", help="Start the bot")
    add_config(p_run)
    p_doctor = sub.add_parser("doctor", help="Check config, token, and backend health")
    add_config(p_doctor)
    p_config = sub.add_parser("config", help="Show current configuration")
    add_config(p_config)

    args = parser.parse_args(argv)
    if not args.command:
        if sys.stdin.isatty():
            return interactive_menu(args)
        parser.print_help()
        return 0
    handlers = {"setup": cmd_setup, "run": cmd_run, "doctor": cmd_doctor, "config": cmd_config}
    try:
        return handlers[args.command](args) or 0
    except ConfigError as e:
        fail(str(e))
        info("Fix or delete the config file, then run 'tgllm setup' again.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
