import json
import os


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
            self.model = data.get("model", self.model)
            self.system_prompt = data.get("system_prompt", "")
            self.think = bool(data.get("think", True))
            self.temperature = data.get("temperature")
            history = data.get("history", [])
            self.history = history if isinstance(history, list) else []
            presets = data.get("presets", {})
            self.presets = presets if isinstance(presets, dict) else {}
        except Exception as e:
            print("Could not load state file:", e)

    def save(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        data = {
            "model": self.model,
            "system_prompt": self.system_prompt,
            "think": self.think,
            "temperature": self.temperature,
            "history": self.history[-self.history_limit:],
            "presets": self.presets,
        }
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        if os.name == "posix":  # history can be sensitive: owner-only
            os.chmod(self.path, 0o600)

    def messages(self):
        msgs = []
        if self.system_prompt:
            msgs.append({"role": "system", "content": self.system_prompt})
        return msgs + self.history[-self.history_limit:]
