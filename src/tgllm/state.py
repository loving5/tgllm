import json
import os

from .jsonio import write_json_atomic


class ChatState:
    """Runtime settings + history, persisted to a JSON file on every change."""

    def __init__(self, path, history_limit=20):
        self.path = path
        self.history_limit = history_limit
        self.model = ""
        self.system_prompt = ""
        self.think = True
        self.temperature = None  # None = model default
        self.history = []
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
            presets = data.get("presets", {})
            self.presets = presets if isinstance(presets, dict) else {}
        except Exception as e:
            print("Could not load state file:", e)

    def _window(self):
        """History slice used for requests and persistence.

        Never begins with a non-user turn (some backends reject that), and a
        limit of zero or less means no history at all.
        """
        try:
            limit = int(self.history_limit)
        except (TypeError, ValueError):
            limit = 20
        if limit <= 0:
            return []
        hist = self.history[-limit:]
        while hist and (not isinstance(hist[0], dict)
                        or hist[0].get("role") != "user"):
            hist = hist[1:]
        return hist

    def save(self):
        write_json_atomic(self.path, {
            "model": self.model,
            "system_prompt": self.system_prompt,
            "think": self.think,
            "temperature": self.temperature,
            "history": self._window(),
            "presets": self.presets,
        }, ensure_ascii=False)

    def messages(self):
        msgs = []
        if self.system_prompt:
            msgs.append({"role": "system", "content": self.system_prompt})
        window = self._window()
        if not window and self.history:
            # A zero (or negative) limit trims all history, but the turn being
            # answered must still reach the model.
            last = self.history[-1]
            if isinstance(last, dict) and last.get("role") == "user":
                window = [last]
        return msgs + window
