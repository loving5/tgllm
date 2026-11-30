# Changelog

## 0.3.1 - 2026-12-01

- The Stop button no longer disappears after the first streamed token. Telegram
  replaces a message's content *and* reply markup on edit, so editing the reply
  without re-sending the keyboard silently removed it. Every edit of the first
  message now re-sends the Stop button, and clearing an already-empty keyboard
  (`message is not modified`) is no longer logged as an error.

## 0.3.0 - 2026-11-30

- Backend URLs are cleaned up when loaded: a pasted
  `http://host:port/v1/models` (or `/v1/chat/completions`) now becomes
  `http://host:port/v1`, and `tgllm setup`, `run` and `doctor` say when they
  adjusted it.
- `tgllm doctor` sends a real one-word chat request, not just `/models`, so a
  wrong model name or a broken chat endpoint is reported before you message the
  bot. `tgllm run` prints the same check and still starts if it fails.
- Servers that ignore `"stream": true` and return a normal JSON completion now
  work instead of producing an empty reply.
- Backend failures in Telegram now include a next step (start the backend,
  check the API key, check the `/v1` URL, or pick another model) instead of
  only the raw HTTP text.
- Optional `api_key` config value (and `TGLLM_API_KEY`) sends a bearer token.
  Setup only asks for it when the backend answers 401/403.
- Optional `request_timeout`, `max_tokens`, `extra_body` and `extra_headers`
  settings, plus `TGLLM_REQUEST_TIMEOUT` and `TGLLM_MAX_TOKENS`.
- Optional `per_user_history` keeps a separate conversation per allowed user.
  It is off by default, so shared history works exactly as before.
- `/model` accepts a number from the displayed list and `/model default` goes
  back to the model configured in `config.json`.
- A Stop button appears under a streaming reply. It is on by default, works
  only for the person who sent the message, keeps a non-empty partial answer in
  the conversation, and sends the rest of the request away. Set
  `"stop_button": false` to turn it off.
- README troubleshooting section for "backend not reachable" and the
  `/v1` versus `/v1/models` mistake.

## 0.2.1 - 2026-11-30

- The Windows installer now creates a folder named `tgllm` inside the location
  you pick, instead of installing straight into that folder. `-Destination`
  still takes an exact path, so scripts are unaffected. Re-picking an existing
  install folder that isn't named `tgllm` (from before this change) updates it
  instead of nesting a new `tgllm` folder inside.
- Installer hardening: the release wheel is downloaded and its checksum
  verified *before* the Python environment is created, so a failed download
  leaves nothing behind. If GitHub publishes no checksum, the installer now
  says so instead of skipping silently. When the release can't be downloaded,
  installing from git instead asks first, and is refused under `-Yes` (pass
  `-WheelPath` with a local wheel for offline installs).
- The uninstaller refuses to remove the install while tgllm is running from
  it, and under `-Yes` it no longer deletes your config and history unless you
  pass `-RemoveConfig`.
- `install.ps1` and `uninstall.ps1` expand `~` in typed paths, and the
  installer's uninstall hint now works for one-liner (`irm | iex`) users.
- `tgllm doctor` hints when `TGLLM_*` environment variables are set but no
  config file exists; the README now says the file is required.
- `/system`, `/preset` and friends now accept a prompt that starts on the next
  line (`/system` then Shift+Enter). It used to silently drop the first words.
- A history limit of 0 no longer drops the message being answered from the
  request; it only turns off earlier context.
- A hand-edited `state.json` with wrong value types (a string temperature, a
  numeric system prompt, `"false"` for thinking) falls back to defaults instead
  of being sent to the backend.
- `/model <name>` with no installed models no longer prints an empty
  "Installed:" list.
- Only one bot instance can run at a time. A lock file next to the config
  (`tgllm.lock`) makes a second `tgllm run` exit with a clear message instead
  of polling the same token. Two instances made Telegram split updates between
  them, so commands like `/system` looked like they did nothing: one process
  saved the prompt, the other answered with its stale in-memory state.
- If Telegram reports a `Conflict` (the token is already being polled, for
  example on another machine), `tgllm run` now prints a friendly error instead
  of a traceback.

## 0.2.0 - 2026-11-29

- Config and chat history are written atomically, so a crash or power loss
  can't leave a truncated `config.json` or `state.json`.
- `tgllm setup` now confirms the message it used to detect your user ID, so
  the bot no longer replies to that old message on first start.
- Re-running `tgllm setup` can add allowed users without re-detecting the
  owner first.
- `tgllm run --config <path>` (and the other subcommands) accepts `--config`
  after the subcommand as well as before it.
- Replies are split by Telegram's UTF-16 limit, so emoji-heavy output no
  longer fails to send. Thinking text is truncated the same way.
- Backends that report thinking as `reasoning` (not `reasoning_content`) are
  now recognised.
- `tgllm config` shows the model selected with `/model`, and `/settings`
  reports the effective history size.
- `/start` no longer repeats its intro sentence.
- Config validation is stricter: `allowed_users` must be a list, and `token`,
  `base_url` and `model` must be strings. Bad values give a clear error
  instead of a traceback or silently wrong data.
- The history window never starts with an assistant turn, and a history limit
  of 0 now means no history.
- Empty assistant replies are not saved, avoiding backend errors on the next
  message.
- `tgllm setup --owner-id abc` fails with a clear message.
- The uninstaller refuses drive roots and detects portable installs before
  removing the folder.
- Redirected terminal output is UTF-8, so logging user or model text with
  emoji no longer crashes on Windows.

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
  Most settings can also be set with an environment variable (see README).
