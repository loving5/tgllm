# tgllm

Use your local LLMs from Telegram. It talks to anything with an
OpenAI-compatible chat API (Ollama, LM Studio, llama.cpp) and gives you a chat
window on your phone, while the model keeps running on your own machine.

I built it because I wanted to use the models at home from my phone without
opening ports to the internet or messing around with a web UI.

## What it does

- Streams replies as they're generated, which matters a lot on slower models
- Shows the model's reasoning in a collapsed message, if the model supports thinking
- Lets you set the system prompt, save prompt presets, and switch model, temperature, and thinking mode from the chat itself
- Keeps your conversation history and settings between restarts
- Only responds to Telegram user IDs you've approved

## Quickstart

Needs Python 3.10+ and a model server running locally.

```
pip install git+https://github.com/loving5/tgllm.git
tgllm setup
tgllm run
```

The wizard asks for a bot token (make one with @BotFather), then has you send a
message to your new bot so it can pick up your Telegram user ID automatically,
checks your backend, and lets you pick a model. It saves everything to a config
file so you only have to do it once.

If you'd rather clone it:

```
git clone https://github.com/loving5/tgllm.git
cd tgllm
pip install -e .
tgllm setup
```

## Terminal commands

| Command | |
|---|---|
| `tgllm setup` | The setup wizard. Also takes `--token --owner-id --url --model` if you want to script it |
| `tgllm run` | Starts the bot |
| `tgllm doctor` | Checks the config, token, and backend, and tells you what's broken |
| `tgllm config` | Prints the current config with the token masked |

Running `tgllm` with no arguments opens a small menu. That's what you get if you
double-click the exe instead of running it from a terminal.

## Commands in Telegram

The bot registers these with Telegram, so typing `/` shows the list.

| Command | |
|---|---|
| `/system <text>` | Set the system prompt. `/system` shows it, `/system clear` removes it |
| `/preset` | Save and switch prompt presets: `/preset save coder <text>`, `/preset coder`, `/preset list`, `/preset del coder` |
| `/model` | List installed models. `/model <name>` switches |
| `/think on\|off` | Turn the model's thinking on or off |
| `/temp <0.0-2.0>` | Set temperature. `/temp default` goes back to the model's default |
| `/reset` | Clear the conversation. The system prompt stays |
| `/retry` | Regenerate the last reply |
| `/undo` | Remove the last exchange |
| `/users` | List approved users. `/users add <id>` and `/users remove <id>` to change it |
| `/settings` | Show the current model, prompts, temperature, and so on |
| `/ping` | Check the bot and backend are still alive |

## Config

Settings go in your user config folder, not the project directory:

- Windows: `%APPDATA%\tgllm\config.json`
- Linux and macOS: `~/.config/tgllm/config.json`

Pass `--config <path>` or set `TGLLM_CONFIG` to use a different location. Each
setting also has an environment variable: `TGLLM_TOKEN`, `TGLLM_ALLOWED_USERS`
(comma separated), `TGLLM_BASE_URL`, `TGLLM_MODEL`.

The file looks like this:

```json
{
  "token": "123456789:PASTE-YOUR-BOT-TOKEN-HERE",
  "allowed_users": [123456789],
  "base_url": "http://localhost:11434/v1",
  "model": "qwen3:14b",
  "history_limit": 20
}
```

## Backends

Anything with a `/v1/chat/completions` endpoint should work. These are the ones
I've used:

- Ollama: `http://localhost:11434/v1` (the default)
- LM Studio: `http://localhost:1234/v1`
- llama.cpp server: `http://localhost:8080/v1`

## Things worth knowing

- Everyone in `allowed_users` shares one conversation history. Only add people
  you don't mind sharing that with.
- Messages from anyone not on the list are ignored silently.
- If the backend errors out, the error text is shown in the chat, so you can
  usually tell what went wrong instead of just getting no reply.

## Development

```
pip install -e .[dev]
pytest
```

The tests use fake HTTP servers, so they don't need network access or a running
model.

## License

MIT