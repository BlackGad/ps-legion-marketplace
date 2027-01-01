# Codex plugins

Install and update run `codex plugin marketplace upgrade` without a name, which refreshes the configured Git marketplaces in that account and skips marketplaces added from a local folder. Codex refuses to upgrade a local marketplace by name.

If the wiki plugin is absent, use [legion-knowledge](../../legion-knowledge/SKILL.md) for the Markdown fallback.

After the owner logs in to the selected account, use the account-specific [installer flow](accounts.md). For a manual install in that account, start each command with `legion run --account <id> --` in place of `codex`:

```text
codex plugin marketplace add BlackGad/ps-legion-marketplace --ref stable
codex plugin add legion@ps-legion-marketplace
```

Plugin hooks run only after trust. Start `legion run --account <id> --` and run `/hooks`. After an update, use `/hooks` if Codex asks you to review the Legion hooks again. In the Codex app, hooks are approved under **Settings → Hooks**. The app skips hooks that wait for review and shows no message in the chat, so check there after an update.

Codex loads `hooks/codex-hooks.json` from its plugin manifest.
