# Claude plugins

Legion uses Claude's user-scope listing row and updates that scope. Duplicate user-scope rows stop the update. When another scope uses the same marketplace, Legion keeps that marketplace registered. For candidate copies, Legion reads the user-scope installation records in Claude's plugin cache.

After the owner logs in to the selected account, use the account-specific [installer flow](accounts.md). For a manual install in that account, start each command with `legion run --account <id> --` in place of `claude`:

```text
claude plugin marketplace add BlackGad/ps-legion-marketplace#stable
claude plugin install legion@ps-legion-marketplace
```
