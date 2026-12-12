# Connection

Use a separate bot for each channel. Only the owner enters the token and approves access. Never ask for, read, print, store or forward tokens, pairing codes or credential files.

1. Close the Guardian's running session. From the repository's terminal, run `legion --guardian <g> --pair <id>` with an unbound lowercase channel ID. The Guardian must have no Telegram binding. Use `--account <account>` to choose an eligible Claude account and put `--home <session home>` before the launch options for an alternate home. If fast start offers `Pair a Telegram channel`, choose it, then pick an available ID or `Create a new channel`. Bound channels are marked `(occupied by <Guardian name>)`.
2. Follow the launcher instructions for this channel. The text comes from `pairing.steps`. Repeat the pairing command in the same repository and Legion home, including `--home <session home>` if used on the first run. [Telegram channel descriptor](../channel.json)
3. Read the verified `chat_id` from the owner's message after they approve access. [Telegram access commands](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/skills/access/SKILL.md)
4. In the pairing session, run `legion --home <session home> channel add --id <id> --kind telegram --target <chat_id> --guardian <g>`. Use the session's `LEGION_HOME` for `<session home>`. After saving or allowing a new chat, run `legion --home <session home> telegram menu --channel <channel id>`. Repeats print `skip:`. Close the pairing session, then launch with `--channel <id>` on a supported account.

Confirm readiness with an agreed text and image test. Never send a background test. Keep missing prerequisites or failed connections under Finish later with “Finish my legion setup”. Before removing a binding with `legion --home <session home> channel remove --id <id>`, close the Guardian's session. Keep existing destination data.
