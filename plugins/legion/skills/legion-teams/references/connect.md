# Connect Teams

Enable the optional Teams dependencies with `legion setup --teams`. Use a Teams-managed bot with Socket Mode enabled and install it in your personal Teams chat.

1. Close the Guardian's session. In the repository terminal, run `legion --pair <id> --kind teams`. Use `--guardian <g>` to select an existing Guardian for an unassigned repository. For a new pairing, use an unused lowercase channel ID and a Guardian with no channel.
2. Enter the bot client ID, tenant ID and client secret at the hidden prompts. Choose a fresh challenge at the hidden console prompt, then send the exact text in a personal Teams message to the bot within two minutes of Legion asking.
3. Check the displayed chat and Entra sender. Type `y` to save the verified binding. Teams pairing runs in the console and needs no coding-client account.

Use the same channel ID and Guardian for repair or secret rotation. Repeat the personal message exchange with the current bot credentials and confirm the intended chat. If an updated interpreter loses vault access, restore access to the OS vault and re-pair while the Guardian is stopped.

Run `legion channel check --kind teams --account <id>` to check the verified binding and vault. Passive status checks the binding and dependencies and leaves the vault unchecked.

For a local Codex launch, text from the verified personal chat arrives in the repository inbox and nudges the thread holding the lease. The terminal and `legion status` distinguish a running receiver from a ready socket. The socket shows starting before it connects and disconnected while Teams reconnects. The receiver stops with the session.

If a launch says Teams is unavailable, follow the reason it gives and retry. An attached launch can continue on the console. A detached wake or conduct attempt records the reason in the wake log and can be retried. If the receiver refuses after launch, check `bridge.err` in `~/.legion/channels/teams/<id>/`. Restore vault access or repair the binding as directed, then reopen the session.
