# Changelog

## 0.1.1 - 2026-11-29

- Windows installer (`scripts/install.ps1`) now asks where to install with a
  proper picker: suggested folder, native Windows folder dialog, or a typed
  path. It detects existing installs and offers update, fresh reinstall or a
  different folder, verifies the downloaded wheel's SHA-256, and handles
  invalid destinations cleanly. New `-WheelPath` option installs from a local
  wheel. With `-Yes` it no longer launches the interactive setup wizard.
- `scripts/uninstall.ps1` warns about portable installs and normalises PATH
  entries.
- Fixed the Windows config location: it was being created at the doubled
  `%LOCALAPPDATA%\tgllm\tgllm\config.json`. It's now
  `%LOCALAPPDATA%\tgllm\config.json`, and existing config/state files are
  migrated automatically.
- Wheel and sdist are attached to releases so the installer can download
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