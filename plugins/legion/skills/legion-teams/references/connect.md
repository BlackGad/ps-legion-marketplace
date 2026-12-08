# Connect Teams

Complete the [installation steps](install.md) before pairing.

1. Close the Guardian's session. In the repository terminal, run `legion --pair <id> --kind teams`. Use `--guardian <g>` to select an existing Guardian for an unassigned repository. For a new pairing, use an unused lowercase channel ID and a Guardian with no channel.
2. At **bot client ID**, enter the bot registration's **Application (client) ID**. At **tenant ID**, enter its **Directory (tenant) ID**. Both are GUIDs from the registration's Overview page. Never paste the secret into the ID prompts.
3. At the hidden **Teams client secret** prompt, enter the secret **Value** from **Certificates & secrets → Client secrets** in that same registration. Create a secret there if you need one. Microsoft shows the value once. Paste it directly into the hidden terminal prompt and keep it out of chat, commands, environment variables and files. Legion saves it in the OS vault. [Microsoft's credential guide](https://learn.microsoft.com/en-us/entra/identity-platform/how-to-add-credentials)
4. Choose a fresh challenge at the hidden console prompt. When Legion asks, send the exact challenge within two minutes in your personal chat with the bot, signed into Teams as yourself.
5. Check the displayed chat, tenant and Entra sender. Type `y` to save the verified binding. Teams pairing runs in the console without a coding-client account.

Use the same channel ID and Guardian for repair or secret rotation. Repeat the personal message exchange with the current bot credentials and confirm the intended chat. If an updated interpreter loses vault access, restore access to the OS vault and re-pair while the Guardian is stopped.

Run `legion channel check --kind teams --account <account>` to check the verified binding and vault. Start the local Codex Guardian with `legion --channel <id>` from the repository terminal. Passive `legion status` shows the binding, dependencies and socket readiness while leaving the vault unchecked.

For a local Codex launch, text from the verified personal chat arrives in the repository inbox and nudges the thread holding the lease. The terminal shows starting while the receiver claims the channel and connects. The socket shows disconnected during a temporary drop while Teams reconnects. The receiver stops with the session.

If a launch says Teams is unavailable, follow the reason it gives and retry. An attached launch can continue on the console. A detached wake or conduct attempt records the reason in the wake log and can be retried. If the receiver refuses after launch, check `bridge.err` in `~/.legion/channels/teams/<id>/`. If Teams rejected the bot credentials, close the Guardian's session and run `legion --pair <id> --kind teams` to repair the channel before reopening the session. For a vault access failure, restore access before reopening the session.
