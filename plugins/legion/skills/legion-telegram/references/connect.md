# Connection

The owner creates a bot with BotFather and configures it outside agent-visible input/output. The owner alone uses `/telegram:configure` and `/telegram:access` for configuration and pairing. Never ask for, read, print, store or forward tokens, pairing codes or credential files. Do not invoke configuration or pairing tools on the owner's behalf.

Start a channel-enabled session on the chosen account when needed. When setting up a separate bot, use the intended channel folder as `TELEGRAM_STATE_DIR` in the Claude session that pairs it. The session uses `--channels plugin:telegram@claude-plugins-official`. Verify nonsecret connection evidence in that session. Obtain the destination from an incoming message's `chat_id`, never from credentials. A Guardian can own one Telegram channel. Each channel has its own bot folder.

Save only a verified binding with `legion channel add --id <id> --kind telegram --target <chat_id> --guardian <id>`. Use the existing Guardian’s lowercase ID and the verified chat ID. A repeat prints `skip:`; `legion channel remove --id <id>` removes it. Keep existing destination data. A missing skill, unsupported tool or failed connection stays under Finish later in notes, with “Finish my legion setup”. Set the command menu with `legion telegram menu`. In a session started for a bot in its own channel folder (`TELEGRAM_STATE_DIR` set), run it without `--account`, because `--account` picks that account's own bot instead. Add `--account <id>` only for the account's own bot. It reads the token itself, and a repeat prints `skip:`. Run it after saving a binding and after a new chat is allowed.

Do not claim readiness before the text/image test and owner confirmation. Never send a background test. Repeated setup skips completed actions.
