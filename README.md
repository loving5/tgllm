# tgllm

Chat with your local LLM from Telegram. The model keeps running on your
machine; the bot is just a way to reach it.

It speaks the OpenAI chat API, so it works with Ollama, LM Studio, llama.cpp,
or anything else with a compatible endpoint.

## Setup

You need Python 3.10+ and a model server already running.

### Windows

The installer keeps everything in a folder you pick. No global install, no
files scattered around the system.

```powershell
irm https://raw.githubusercontent.com/loving5/tgllm/main/scripts/install.ps1 | iex
```

The installer asks where to put it: you can take the suggested folder, pick
"Browse for a folder" to open the Windows folder dialog, or type a path. It
creates a `tgllm` folder inside the location you pick, offers to add that
folder to your PATH so `tgllm` works in any terminal, and to run `tgllm setup`
at the end. If a tgllm install is already there, it asks whether to update it,
do a fresh reinstall, or choose somewhere else. If you'd rather read the
script before running it, clone the repo and run `scripts\install.ps1` from
there.

To remove it later, run `scripts\uninstall.ps1` and point it at the same
folder, or use
`irm https://raw.githubusercontent.com/loving5/tgllm/main/scripts/uninstall.ps1 | iex`.
It removes the folder and the PATH entry, and only deletes your config if you
ask.

### Any platform, with pip

```
pip install git+https://github.com/loving5/tgllm.git
tgllm setup
tgllm run
```

Note that pip puts the `tgllm` command in Python's Scripts folder, which on
Windows is often not on your PATH. If your shell can't find it, run
`python -m tgllm setup` instead, or use the installer above.

Either way, `setup` asks for a bot token from @BotFather, has you send your bot
a message so it can pick up your Telegram user ID, then lets you choose your
backend and a model from whatever's installed. It all goes into a config file,
so you only do this once.

Running `tgllm` with no arguments opens a small menu instead, which is handy if
you double-click the exe. To work from source, clone the repo and run
`pip install -e .`.

## Terminal commands

| Command | |
|---|---|
| `tgllm setup` | The setup wizard. Also takes `--token`, `--owner-id`, `--url` and `--model` if you want to script it |
| `tgllm run` | Starts the bot |
| `tgllm doctor` | Checks your config, token and backend, and says what's wrong |
| `tgllm config` | Shows the current config, with the token masked |

## Commands in Telegram

Type `/` in the chat to see the full list.

| Command | |
|---|---|
| `/start`, `/help` | Short intro and the command list |
| `/system <text>` | Set the system prompt. `/system` on its own shows it, `/system clear` removes it |
| `/preset` | Save and reuse prompts: `/preset save coder <text>`, `/preset coder` to apply, plus `/preset list` and `/preset del coder` |
| `/model` | List installed models. `/model <name>` switches |
| `/think on\|off` | Turn the model's thinking on or off |
| `/temp <0.0-2.0>` | Set temperature. `/temp default` goes back to the model's default |
| `/reset`, `/retry`, `/undo` | Clear the conversation, regenerate the last reply, or drop the last exchange |
| `/users` | List approved users. The first ID on the list can add or remove others with `/users add <id>` and `/users remove <id>` |
| `/settings`, `/ping` | Show current settings, or check the bot and backend are alive |

## Config

Config lives in your user folder rather than the repo:

- Windows: `%LOCALAPPDATA%\tgllm\config.json`
- Linux and macOS: `~/.config/tgllm/config.json`

`--config <path>` or `TGLLM_CONFIG` moves it elsewhere. The config file's
values can be overridden with environment variables: `TGLLM_TOKEN`,
`TGLLM_ALLOWED_USERS` (comma separated), `TGLLM_BASE_URL`, `TGLLM_MODEL`. The
file itself is still required — `tgllm setup` creates it.

```json
{
  "token": "SI_SECRET_TOKEN_82WX5CQ3",
  "allowed_users": [123456789],
  "base_url": "http://localhost:11434/v1",
  "model": "qwen3:14b",
  "history_limit": 20
}
```

## Backends

Anything with a `/v1/chat/completions` endpoint should work. Tested with:

- Ollama: `http://localhost:11434/v1` (the default)
- LM Studio: `http://localhost:1234/v1`
- llama.cpp server: `http://localhost:8080/v1`

## Privacy and security

- The bot token, allowed user IDs and settings live in the config file above.
  On Linux and macOS it's created readable only by you (mode 600); on Windows
  it inherits your user profile's permissions.
- Conversation history, the system prompt and presets live in `state.json`
  next to it. That file gets the same permissions on Linux and macOS.
- The bot only connects to `api.telegram.org` and the backend URL you
  configure. There's no telemetry, no analytics and no update checking.
- Only IDs in `allowed_users` can use it. Messages from anyone else are
  ignored.
- Only the first ID in the list can add or remove users.
- Chat messages and the model's thinking are printed to the terminal running
  the bot. Handy while debugging, but worth knowing if you pipe output to a
  log file.
- If a token leaks, revoke it in @BotFather with `/revoke` and put the new one
  in your config. `SECURITY.md` has the details.

## Development

```
pip install -e .[dev]
pytest
```

The tests use local fake servers, so they don't need network access or a model.

## License

MIT
