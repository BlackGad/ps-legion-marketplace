# Installation

## Supported accounts

Run `legion channel list` to see existing bindings and their supported tool IDs. Foundry sessions are console-only. Use the [Claude](tools/claude.md) or [Codex](tools/codex.md) adapter for the active account. Pairing requires the account described by the adapter that declares `pairing`. That tool must also declare the `overseer` role, because pairing runs in the launcher.

Use `legion channel check --kind telegram --account <id> [--account <id>]...` to check account readiness, including before there is a binding. Repeat `--account` for each account. See the adapter for prerequisites and [bot folder](bot-folder.md) for what folder readiness proves. For a new binding, follow [connection](connect.md) to prepare the bot folder during pairing.

Deduplicate setup by kind/account, and installation by normalized config folder. Preview only missing work. One owner yes covers the shown helper and plugin actions. Decline makes no changes. Repeat completed work prints `skip: <what> (already done)`.

Recheck prerequisites after installation, then follow [connection](connect.md). A plain Legion uninstall retains channel plugins and state.
