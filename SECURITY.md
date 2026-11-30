# Security

## Reporting a vulnerability

Please don't open a public issue for security problems. Use GitHub's private
vulnerability reporting instead: go to the **Security** tab of the repository
and click **Report a vulnerability**. That starts a private conversation.

You'll normally get an answer as soon as I can get to it. There's no bug bounty.

## Supported versions

Only the latest release gets fixes. This is a small project; older releases
aren't patched.

| Version | Supported |
| ------- | --------- |
| 0.3.x   | Yes       |
| 0.2.x   | No        |
| 0.1.x   | No        |

## If your bot token leaks

The bot token is equivalent to a password for your bot. If it ends up somewhere
public (a screenshot, a pasted config, a commit), anyone can control your bot.
Treat it as compromised:

1. Open [@BotFather](https://t.me/BotFather) and run `/revoke` for your bot.
   This issues a new token and invalidates the old one immediately.
2. Update the token in your config (`tgllm setup`, or edit `config.json`) and
   restart the bot (`tgllm run`).

Revoking is the only thing that actually stops the old token from working —
deleting the message or commit that leaked it is not enough.

## What the bot stores, and where

- The bot token, allowed user IDs, backend URL and model name are stored in
  the config file (`%LOCALAPPDATA%\tgllm\config.json` on Windows,
  `~/.config/tgllm/config.json` elsewhere). On POSIX systems the file is
  created with owner-only permissions.
- Conversation history, the system prompt and presets are stored in
  `state.json` next to the config file, which gets the same owner-only
  permissions on POSIX systems.
- Nothing is sent anywhere except your configured model backend and the
  Telegram API.

## Access control

Only Telegram user IDs listed in `allowed_users` can use the bot. Everyone
else is ignored. The first ID in the list is the owner: only that account can
add or remove users with `/users`, and it can't remove itself. Removing
someone takes effect immediately for new messages, but they keep seeing
whatever is already in the shared conversation history, so don't leave
sensitive text lying around if you regularly change who has access.