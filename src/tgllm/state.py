import json
import os

from .jsonio import write_json_atomic


class ChatState:
    """Runtime settings + history, persisted to a JSON file on every change."""

    def __init__(self, path, history_limit=20, per_user_history=False):
        self.path = path
        self.history_limit = history_limit
        self.per_user_history = bool(per_user_history)
        self.model = ""
        self.system_prompt = ""
        self.think = True
        self.temperature = None  # None = model default
        self.history = []
        self.histories = {}  # {str(user_id): [messages]} when per-user is on
        self.presets = {}

    def load(self):
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            # Hand-edited or corrupt values must never reach the request: a
            # string temperature or a numeric system prompt makes backends
            # fail, and bool("false") would silently mean True.
            model = data.get("model", self.model)
            if isinstance(model, str):
                self.model = model
            prompt = data.get("system_prompt", "")
            if isinstance(prompt, str):
                self.system_prompt = prompt
            think = data.get("think", self.think)
            if isinstance(think, bool):
                self.think = think
            temperature = data.get("temperature")
            if temperature is None or (
                    isinstance(temperature, (int, float))
                    and not isinstance(temperature, bool)):
                self.temperature = temperature
            history = data.get("history", [])
            self.history = ([m for m in history if isinstance(m, dict)]
                            if isinstance(history, list) else [])
            histories = data.get("histories", {})
            if isinstance(histories, dict):
                cleaned = {}
                for user_id, messages in histories.items():
                    if isinstance(messages, list):
                        cleaned[str(user_id)] = [
                            m for m in messages if isinstance(m, dict)]
                self.histories = cleaned
            per_user = data.get("per_user_history")
            if isinstance(per_user, bool):
                self.per_user_history = per_user
            presets = data.get("presets", {})
            self.presets = presets if isinstance(presets, dict) else {}
        except Exception as e:
            print("Could not load state file:", e)

    def active_history(self, user_id=None):
        """The list the current turn should read and append to."""
        if self.per_user_history and user_id is not None:
            return self.histories.setdefault(str(user_id), [])
        return self.history

    def _window_from(self, history):
        """Trim one history list to the configured limit and user-turn start.

        Never begins with a non-user turn (some backends reject that), and a
        limit of zero or less means no history at all.
        """
        try:
            limit = int(self.history_limit)
        except (TypeError, ValueError):
            limit = 20
        if limit <= 0:
            return []
        hist = list(history[-limit:])
        while hist and (not isinstance(hist[0], dict)
                        or hist[0].get("role") != "user"):
            hist = hist[1:]
        return hist

    def _window(self, user_id=None):
        return self._window_from(self.active_history(user_id))

    def save(self):
        data = {
            "model": self.model,
            "system_prompt": self.system_prompt,
            "think": self.think,
            "temperature": self.temperature,
            "history": self._window(),
            "presets": self.presets,
        }
        # Only add these keys once per-user history has been used, so a
        # default install's state.json stays exactly as it was in 0.2.1.
        if self.per_user_history or self.histories:
            data["per_user_history"] = self.per_user_history
            data["histories"] = {
                user_id: self._window_from(messages)
                for user_id, messages in self.histories.items()
            }
        write_json_atomic(self.path, data, ensure_ascii=False)

    def messages(self, user_id=None):
        msgs = []
        if self.system_prompt:
            msgs.append({"role": "system", "content": self.system_prompt})
        history = self.active_history(user_id)
        window = self._window(user_id)
        if not window and history:
            # A zero (or negative) limit trims all history, but the turn being
            # answered must still reach the model.
            last = history[-1]
            if isinstance(last, dict) and last.get("role") == "user":
                window = [last]
        return msgs + window
