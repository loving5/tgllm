# Changelog

## 0.1.0 - 2026-11-29

First public release.

- Chat with any OpenAI-compatible model backend (Ollama, LM Studio, llama.cpp)
  from Telegram.
- Replies stream in as they're generated, with the model's thinking shown in a
  separate collapsed message when supported.
- Set the system prompt, save prompt presets, and change model, temperature and
  thinking mode from inside the chat.
- Conversation history and settings persist across restarts.
- Whitelist multiple Telegram users; everyone else is ignored.
- Terminal commands: `tgllm setup` (guided wizard with token validation and
  user-ID auto-detection), `tgllm run`, `tgllm doctor`, `tgllm config`, plus an
  interactive menu when launched without arguments.
- Config lives in the per-user config directory, not the project folder.
  Every setting can also be set with an environment variable.