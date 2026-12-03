# Installation

Pair a bot once on an eligible interactive Claude account, then use it on Claude or Codex. Read the Claude tool skill. Run `legion channel check --kind telegram --account <id>...` to check Bun and the Telegram plugin folder for each account. Never inspect credential files.

Deduplicate setup by kind/account, and installation by normalized config folder. Preview only missing work. One owner yes covers the shown helper and plugin actions. Decline makes no changes. Repeat completed work prints `skip: <what> (already done)`.

Approved missing Bun uses the existing helper:

```text
legion tool install --tool bun --yes
```

Windows offers winget or the official vendor-verified installer. Never install a package manager implicitly. If `legion` says uv is missing, ask the owner, then run the root bootstrap from the README Quick start section; it installs uv after the owner's yes and leaves nothing else to do.

Inside the chosen Claude account, after approval:

```text
/plugin install telegram@claude-plugins-official
```

The CLI owns plugin updates. Follow the [two-step pairing flow](connect.md) after installation. A plain Legion uninstall retains channel plugins and state.

## Codex

Codex uses the same bot folder, already paired on Claude with `/telegram:access`; Codex does no pairing. Only one program may poll a bot: stop the Claude overseer that uses the same channel first.

Sources: [official plugin](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/README.md), [Bun installation](https://bun.com/docs/installation). Inspect the connected session's actual tool definitions before using them. Source review does not prove a live connection.
