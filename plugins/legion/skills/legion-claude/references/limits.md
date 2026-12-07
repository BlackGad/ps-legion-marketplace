# Claude Code limits

For a Claude subscription, Legion asks Anthropic for the selected login's five-hour, seven-day and scoped windows. The skill’s `limits.py` reads the selected login on the host, SSH worker or Contained guest. The check connects directly over HTTPS without a proxy. Missing values stay unknown, including when all windows are empty. An expired sign-in continues to read as expired until Claude Code renews it. [Named limits check](../../legion-overseer/references/read-tools.md#account-limits)
