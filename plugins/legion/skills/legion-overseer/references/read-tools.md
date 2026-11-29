# Status and account limits

Use the `status` and `limits` tools on the plugin's `legion` MCP server for structured results. If discovery or startup fails, use `legion status --json` or `legion limits --id <id> --json`. Report that fallback. Members never call these tools.

Status shows `accounts` and `outlanders` separately. Outlanders are the default folders of stock CLIs on PATH. Use IDs from `accounts` when choosing who runs a task or checking limits.

Read `legion limits` before dispatch. It shows live members per account, how much of each window was left at the last reading, and the age of that reading. JSON and MCP return `running`, `observed_at`, and each window's `used` and `left`. Pass an explicit, nonempty account list for JSON and MCP. Choose accounts using the owner's notes. Unknown readings stay unknown.

Use `legion limits --id <id> --ping` when a fresh check is needed. Its default timeout is 120 seconds. The ping sends a real prompt in a disposable folder, consumes quota and may be billable. Codex leaves a session record. Foundry's explicit check runs `az account get-access-token` and tests authentication only. The MCP tool reads local data within a 25-second call budget.
