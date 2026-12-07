# Claude Code limits

For a Claude subscription, Legion asks Anthropic for the selected login's five-hour, seven-day and scoped windows. A worker checks using its own selected login. The check connects directly over HTTPS without a proxy. Missing values stay unknown, including when all windows are empty. An expired sign-in continues to read as expired until Claude Code renews it. [Named limits check](../../legion-overseer/references/read-tools.md#account-limits)
