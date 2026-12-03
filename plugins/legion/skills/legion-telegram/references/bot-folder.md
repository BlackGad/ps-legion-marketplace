# Bot folder

The overseer launcher starts a session with a Telegram channel with `TELEGRAM_STATE_DIR` set to `~/.legion/channels/telegram/<channel id>` (the `state` entry in `channel.json`) and any inherited `TELEGRAM_BOT_TOKEN` removed. The variable is part of the launched command line, so a new Windows Terminal tab gets it too.

A Guardian can own one Telegram channel. The plugin reads the token only at start: after /telegram:configure, run /reload-plugins or restart. If the bot still does not answer, open /mcp, choose plugin:telegram:telegram and Reconnect.

`legion channel check --kind telegram --account <id>...` also prints `<channel>  bot folder: ready` or `bot folder: missing token (run /telegram:configure in that session)`. It checks each Telegram row using the first requested account with a Telegram bot folder in the descriptor. It checks for the token file without opening it.

Foundry sessions are console-only.
