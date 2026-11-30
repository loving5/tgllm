import json
import os
import re
import shutil

from platformdirs import user_config_dir

from .jsonio import write_json_atomic

APP_NAME = "tgllm"
DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_HISTORY_LIMIT = 20
DEFAULT_REQUEST_TIMEOUT = 900


def default_config_dir():
    # appauthor=False avoids the doubled "...\tgllm\tgllm" directory that
    # platformdirs creates on Windows when appauthor defaults to appname.
    return user_config_dir(APP_NAME, appauthor=False)


def default_config_path():
    return os.path.join(default_config_dir(), "config.json")


def legacy_config_dir():
    # old layout: %LOCALAPPDATA%\tgllm\tgllm (appauthor == appname)
    return user_config_dir(APP_NAME, appauthor=APP_NAME)


def migrate_legacy_config(new_config_path, legacy_config_path):
    """Copy config/state from the old doubled-directory layout, if present."""
    if os.path.exists(new_config_path) or not os.path.exists(legacy_config_path):
        return False
    os.makedirs(os.path.dirname(new_config_path), exist_ok=True)
    shutil.copy2(legacy_config_path, new_config_path)
    legacy_state = os.path.join(os.path.dirname(legacy_config_path), "state.json")
    new_state = os.path.join(os.path.dirname(new_config_path), "state.json")
    if os.path.exists(legacy_state) and not os.path.exists(new_state):
        shutil.copy2(legacy_state, new_state)
    return True


def normalize_base_url(url):
    """Return (clean_url, changed).

    People often paste the URL they tested in a browser, e.g.
    "http://host:8787/v1/models". The client appends "/models" and
    "/chat/completions" itself, so those suffixes must go. Query strings and
    fragments are left alone.
    """
    if not isinstance(url, str):
        return url, False
    original = url
    url = url.strip()
    # Split off any query/fragment so only the path is normalized.
    cut = len(url)
    for mark in "?#":
        index = url.find(mark)
        if index != -1:
            cut = min(cut, index)
    head, tail = url[:cut], url[cut:]
    head = head.rstrip("/")
    for suffix in ("/chat/completions", "/models"):
        if head.endswith(suffix):
            head = head[:-len(suffix)]
    if "://" in head:
        scheme, rest = head.split("://", 1)
        rest = re.sub(r"/{2,}", "/", rest)
        head = scheme + "://" + rest
    head = head.rstrip("/")
    clean = head + tail
    return clean, clean != original


class ConfigError(Exception):
    """Raised when the config file exists but cannot be read or parsed."""


class Config:
    """User configuration: bot token, allowed users, backend, defaults."""

    def __init__(self, path=None):
        self.path = path or os.environ.get("TGLLM_CONFIG") or default_config_path()
        self.token = ""
        self.allowed_users = []
        self.base_url = DEFAULT_BASE_URL
        self.base_url_was_normalized = False
        self.api_key = ""
        self.model = ""
        self.history_limit = DEFAULT_HISTORY_LIMIT
        self.request_timeout = DEFAULT_REQUEST_TIMEOUT
        self.max_tokens = None
        self.extra_body = {}
        self.extra_headers = {}
        self.per_user_history = False
        self.stop_button = True

    def exists(self):
        return os.path.exists(self.path)

    def load(self):
        """Load config file, then apply env var overrides. Returns True if a file existed.

        Raises ConfigError if the file exists but is unreadable or malformed.
        """
        existed = self.exists()
        if not existed and self.path == default_config_path():
            migrate_legacy_config(self.path,
                                  os.path.join(legacy_config_dir(), "config.json"))
            existed = self.exists()
        if existed:
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError) as e:
                raise ConfigError("Cannot read config file " + self.path + ": " + str(e))
            try:
                token = data.get("token", "")
                if not isinstance(token, str):
                    raise ConfigError("token must be a string")
                self.token = token
                users = data.get("allowed_users", [])
                if not isinstance(users, list):
                    raise ConfigError(
                        "allowed_users must be a list of Telegram user IDs")
                if "owner_id" in data and data["owner_id"] not in users:  # legacy key
                    users.append(data["owner_id"])
                self.allowed_users = [int(u) for u in users]
                base_url = data.get("base_url", DEFAULT_BASE_URL)
                model = data.get("model", "")
                if not isinstance(base_url, str) or not isinstance(model, str):
                    raise ConfigError("base_url and model must be strings")
                self.base_url, self.base_url_was_normalized = normalize_base_url(base_url)
                self.model = model

                api_key = data.get("api_key", "")
                if not isinstance(api_key, str):
                    raise ConfigError("api_key must be a string")
                self.api_key = api_key

                self.history_limit = int(data.get("history_limit", DEFAULT_HISTORY_LIMIT))

                timeout = data.get("request_timeout", DEFAULT_REQUEST_TIMEOUT)
                if (isinstance(timeout, bool)
                        or not isinstance(timeout, (int, float))
                        or timeout <= 0):
                    raise ConfigError("request_timeout must be a positive number")
                self.request_timeout = timeout

                max_tokens = data.get("max_tokens")
                if max_tokens is not None:
                    if (isinstance(max_tokens, bool)
                            or not isinstance(max_tokens, int)
                            or max_tokens <= 0):
                        raise ConfigError("max_tokens must be a positive integer")
                self.max_tokens = max_tokens

                extra_body = data.get("extra_body", {})
                if not isinstance(extra_body, dict):
                    raise ConfigError("extra_body must be an object")
                self.extra_body = dict(extra_body)

                extra_headers = data.get("extra_headers", {})
                if not isinstance(extra_headers, dict):
                    raise ConfigError("extra_headers must be an object")
                self.extra_headers = dict(extra_headers)

                per_user = data.get("per_user_history", False)
                if not isinstance(per_user, bool):
                    raise ConfigError("per_user_history must be true or false")
                self.per_user_history = per_user

                stop_button = data.get("stop_button", True)
                if not isinstance(stop_button, bool):
                    raise ConfigError("stop_button must be true or false")
                self.stop_button = stop_button
            except (AttributeError, TypeError, ValueError) as e:
                raise ConfigError("Config file has invalid values ("
                                  + self.path + "): " + str(e))
        # env vars take precedence
        self.token = os.environ.get("TGLLM_TOKEN") or self.token
        if os.environ.get("TGLLM_ALLOWED_USERS"):
            try:
                self.allowed_users = [int(u) for u in
                                      os.environ["TGLLM_ALLOWED_USERS"].split(",") if u.strip()]
            except ValueError:
                raise ConfigError("TGLLM_ALLOWED_USERS must be comma-separated user IDs.")
        self.api_key = os.environ.get("TGLLM_API_KEY") or self.api_key
        env_url = os.environ.get("TGLLM_BASE_URL")
        if env_url:
            self.base_url, env_changed = normalize_base_url(env_url)
            self.base_url_was_normalized = self.base_url_was_normalized or env_changed
        self.model = os.environ.get("TGLLM_MODEL") or self.model

        env_timeout = os.environ.get("TGLLM_REQUEST_TIMEOUT")
        if env_timeout:
            try:
                value = float(env_timeout)
            except ValueError:
                raise ConfigError("TGLLM_REQUEST_TIMEOUT must be a number.")
            if value <= 0:
                raise ConfigError("TGLLM_REQUEST_TIMEOUT must be positive.")
            self.request_timeout = value

        env_max_tokens = os.environ.get("TGLLM_MAX_TOKENS")
        if env_max_tokens:
            try:
                value = int(env_max_tokens)
            except ValueError:
                raise ConfigError("TGLLM_MAX_TOKENS must be an integer.")
            if value <= 0:
                raise ConfigError("TGLLM_MAX_TOKENS must be positive.")
            self.max_tokens = value
        return existed

    def save(self):
        write_json_atomic(self.path, {
            "token": self.token,
            "allowed_users": self.allowed_users,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.model,
            "history_limit": self.history_limit,
            "request_timeout": self.request_timeout,
            "max_tokens": self.max_tokens,
            "extra_body": self.extra_body,
            "extra_headers": self.extra_headers,
            "per_user_history": self.per_user_history,
            "stop_button": self.stop_button,
        })

    def masked_token(self):
        if not self.token:
            return "(not set)"
        if len(self.token) <= 8:
            return "****"
        return self.token[:4] + "…" + self.token[-4:]

    def masked_api_key(self):
        if not self.api_key:
            return "(not set)"
        if len(self.api_key) <= 8:
            return "****"
        return self.api_key[:4] + "…" + self.api_key[-4:]

    def state_path(self):
        """Conversation state lives next to the config file."""
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), "state.json")

    def lock_path(self):
        """Single-instance lock; lives next to the config file too."""
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), "tgllm.lock")
