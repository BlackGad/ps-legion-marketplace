# Claude Code limits

Use the [limits table](../../legion-overseer/references/read-tools.md) before dispatch. It shows live members and the last usage event saved by a [member run](run.md) or explicit ping, with its age. It shows `unknown` until Claude supplies a reading.

If a fresh check is needed, `legion limits --id <id> --ping` consumes quota and may be billable. Foundry shows pay per use and its saved default deployment. An explicit Foundry check checks the Azure token only.
