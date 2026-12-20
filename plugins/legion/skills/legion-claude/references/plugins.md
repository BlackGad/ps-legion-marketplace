# Claude plugins

Legion uses Claude's user-scope listing row and treats a row without `scope` as user scope. It updates with `--scope user`. Multiple rows that count as user scope stop the update. When another scope uses the same marketplace, Legion keeps it registered. If an install with a different source or ref would replace a shared marketplace, run `legion update` to use the registered one. If an update or a knowledge pin needs to replace it, remove the marketplace's installs from the other scopes and run `legion update` again. For candidate copies, Legion reads the user-scope installation records in Claude's plugin cache.

After the owner logs in to the selected account, use the account-specific [installer flow](accounts.md). For a manual install in that account, start each command with `legion run --account <id> --` in place of `claude`:

```text
claude plugin marketplace add BlackGad/ps-legion-marketplace#stable
claude plugin install legion@ps-legion-marketplace
```
