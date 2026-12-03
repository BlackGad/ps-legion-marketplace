# Bot folder

Legion clears inherited channel state variables and token overrides before starting an account program. For an admitted Telegram channel, it sets `TELEGRAM_STATE_DIR` to `<session home>/.legion/channels/telegram/<channel id>` using `channel.json`. Console-only sessions, direct runs, members, probes and inbox nudges use the empty `<session home>/.legion/channels/telegram/.none` folder. Keep that folder empty.

A Guardian can own one Telegram channel. Before starting Claude or Codex, Legion checks that the selected folder has its `.env` and that neither `bot.pid` nor `bridge.pid` names a live receiver. Self-update resume gives the previous receiver up to 15 seconds to stop. If the token file is missing, follow the setup hint in the refusal. If a receiver is live, close it or remove the named PID file if no receiver runs. Use real folders and files for channel state.

`legion channel check --kind telegram --account <id>...` also prints `<channel>  bot folder: ready` or `bot folder: missing token (run /telegram:configure in that session)`. It checks each Telegram row using the first requested account with a Telegram bot folder in the descriptor. It checks for the token file without opening it.

Foundry sessions are console-only.
