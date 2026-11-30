# Connection

The owner creates a bot with BotFather and configures it outside agent-visible input/output. The owner alone uses `/telegram:configure` and `/telegram:access` for configuration and pairing. Never ask for, read, print, store or forward tokens, pairing codes or credential files. Do not invoke configuration or pairing tools on the owner's behalf.

Start a channel-enabled session on the chosen account when needed. For a second bot, start it with the legion overseer launcher for that channel (`legion --account <id> --tool claude --channel <id> --repo <repo>`), which sets the bot folder. The session uses `--channels plugin:telegram@claude-plugins-official`. Verify nonsecret connection evidence in that session. Obtain the destination from an incoming message's `chat_id`, never from credentials. Check each selected account independently. Several targets can reuse one account's integration. Different account folders retain separate integration state.

Save only a verified binding with `legion channel add --id <id> --kind telegram --target <chat_id> --account <id>...` (one `--account` per account; IDs are lowercase hyphenated; the target is the verified chat ID). A repeat prints `skip:`; `legion channel remove --id <id>` removes it. Keep existing destination data. A missing skill, unsupported tool or failed connection stays under Finish later in notes, with “Finish my legion setup”. Set the command menu with `legion telegram menu --account <id>`. It reads the token itself, and a repeat prints `skip:`. Run it after saving a binding and after a new chat is allowed.

Do not claim readiness before the text/image test and owner confirmation. Never send a background test. Repeated setup skips completed actions.
