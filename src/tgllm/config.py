import json
import os
import shutil

from platformdirs import user_config_dir

from .jsonio import write_json_atomic

APP_NAME = "tgllm"
DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_HISTORY_LIMIT = 20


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


class ConfigError(Exception):
    """Raised when the config file exists but cannot be read or parsed."""


class Config:
    """User configuration: bot token, allowed users, backend, defaults."""

    def __init__(self, path=None):
        self.path = path or os.environ.get("TGLLM_CONFIG") or default_config_path()
        self.token = ""
        self.allowed_users = []
        self.base_url = DEFAULT_BASE_URL
        self.model = ""
        self.history_limit = DEFAULT_HISTORY_LIMIT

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
                self.base_url = base_url.rstrip("/")
                self.model = model
                self.history_limit = int(data.get("history_limit", DEFAULT_HISTORY_LIMIT))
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
        self.base_url = (os.environ.get("TGLLM_BASE_URL") or self.base_url).rstrip("/")
        self.model = os.environ.get("TGLLM_MODEL") or self.model
        return existed

    def save(self):
        write_json_atomic(self.path, {
            "token": self.token,
            "allowed_users": self.allowed_users,
            "base_url": self.base_url,
            "model": self.model,
            "history_limit": self.history_limit,
        })

    def masked_token(self):
        if not self.token:
            return "(not set)"
        if len(self.token) <= 8:
            return "****"
        return self.token[:4] + "…" + self.token[-4:]

    def state_path(self):
        """Conversation state lives next to the config file."""
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), "state.json")

    def lock_path(self):
        """Single-instance lock; lives next to the config file too."""
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), "tgllm.lock")
