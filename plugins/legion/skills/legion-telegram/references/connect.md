# Connection

Use a separate bot for each channel. Only the owner enters the token and approves access. Never ask for, read, print, store or forward tokens, pairing codes or credential files.

1. Close the Guardian's running session. From the repository's terminal, run `legion --guardian <g> --pair <id>` with an unbound lowercase channel ID. The Guardian must have no Telegram binding. Use `--account <account>` to choose an eligible pairing account and put `--home <session home>` before the launch options for an alternate home. If fast start offers `Pair a Telegram channel`, choose it, then pick an available ID or `Create a new channel`. Bound channels are marked `(occupied by <Guardian name>)`.
2. Read the file under `tools/` that declares `pairing`. Follow its setup and approval instructions. Repeat the pairing command in the same repository and Legion home, including `--home <session home>` if used on the first run.
3. When Legion confirms pairing, close the session and launch with `--channel <id>` on a supported account. Legion checks the command menu on connected launches and starts the session even if the menu check reports a warning.

Confirm readiness with an agreed text and image test. Never send a background test. Keep missing prerequisites or failed connections under Finish later with “Finish my legion setup”. To bind an already verified Telegram chat, use `legion channel add --id <id> --kind telegram --target <chat> --guardian <guardian>`. Before removing a binding with `legion --home <session home> channel remove --id <id>`, close the Guardian's session. Keep existing destination data.
