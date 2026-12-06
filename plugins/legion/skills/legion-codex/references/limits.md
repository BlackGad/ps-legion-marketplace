# Codex CLI limits

Use the [named limits check](../../legion-overseer/references/read-tools.md#account-limits). For a Codex subscription it calls `account/rateLimits/read` through app-server. It reports the quota buckets and their primary and secondary windows when supplied. API-key login or an unsupported client leaves current quota unknown.
