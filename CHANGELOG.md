# Changelog

## Unreleased

- Added a Windows installer (`scripts/install.ps1`) that puts tgllm in a folder
  you choose, with its own Python environment, optional PATH entry, and an
  uninstaller (`scripts/uninstall.ps1`).
- Wheel and sdist are now attached to releases so the installer can download
  them.

## 0.1.0 - 2026-11-29

First public release.

- Chat with any OpenAI-compatible model backend (Ollama, LM Studio, llama.cpp)
  from Telegram.
- Replies stream in as they're generated, with the model's thinking shown in a
  separate collapsed message when supported.
- Set the system prompt, save prompt presets, and change model, temperature and
  thinking mode from inside the chat.
- Conversation history and settings persist across restarts.
- Whitelist multiple Telegram users; only the first ID on the list can add or
  remove them, and messages from anyone else are ignored.
- `/start` and `/help` respond with an intro and the command list.
- Terminal commands: `tgllm setup` (guided wizard with token validation and
  user-ID auto-detection; re-running it keeps existing settings), `tgllm run`,
  `tgllm doctor` (non-zero exit code when checks fail), `tgllm config`, plus an
  interactive menu when launched without arguments.
- Config lives in the per-user config directory, not the project folder.
  Every setting can also be set with an environment variable.