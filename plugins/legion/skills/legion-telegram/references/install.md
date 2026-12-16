# Installation

## Supported accounts

Run `legion status` to see which tools support the binding. Foundry sessions are console-only. Use the adapter for the selected account’s tool: [Claude](tools/claude.md) or [Codex](tools/codex.md). Pairing requires the account described by the adapter that declares `pairing`.

Run `legion channel check --kind telegram --account <id>...` and use the adapter to check prerequisites. See [bot folder](bot-folder.md) for what folder readiness proves. For a new binding, follow [connection](connect.md) to prepare the bot folder during pairing.

Deduplicate setup by kind/account, and installation by normalized config folder. Preview only missing work. One owner yes covers the shown helper and plugin actions. Decline makes no changes. Repeat completed work prints `skip: <what> (already done)`.

Recheck prerequisites after installation, then follow [connection](connect.md). A plain Legion uninstall retains channel plugins and state.
