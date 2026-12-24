# Connection

Only the owner enters the token and approves access. Use a separate bot for each channel. Check [pairing eligibility and prerequisites](install.md#supported-accounts) before closing the session and explain the sequence to the owner in plain words.

1. Close the Guardian's running session. From a terminal, run `legion --guardian <g> --pair <id>` with an unbound lowercase channel ID. The Guardian must have no Telegram binding. Use `--account <account>` to choose an eligible pairing account and put `--home <session home>` before the launch options for an alternate home. If fast start offers `Pair a Telegram channel`, choose it, then pick an available ID or `Create a new channel`. Bound channels are marked `(occupied by <Guardian name>)`.
2. If Legion asks for the token, have the owner save it privately in the file Legion names, then repeat the pairing command in the same Legion home, including `--home <session home>` if used on the first run. In the pairing session, ask the owner to message the bot privately and approve access using the pairing adapter's instructions. Legion finishes pairing at turn end and tells the owner when to relaunch.
3. When Legion confirms pairing, close the session and launch with `--channel <id>` on a supported account. Legion checks the command menu on connected launches, both the bot's default menu and the approved-chat menus. A warning about the menu does not stop the launch.

To bind an already verified Telegram chat, use `legion channel add --id <id> --kind telegram --target <chat> --guardian <guardian>`.

To remove a binding on the owner's request, use `legion channel remove --id <id>`, with `--home <session home>` before `channel` if needed. The command removes the binding immediately. Its result names affected sessions from launch notes with their last activity. Continue on the console and tell the owner if the result says their tool's own receiver can keep reading until it closes. Legion's listener stops after it checks the removed binding. If the result mentions unread messages, add the same channel for the same Guardian to read them again. A re-added channel is available as soon as its receiver stops.
