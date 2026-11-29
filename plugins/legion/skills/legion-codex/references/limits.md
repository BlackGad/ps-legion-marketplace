# Codex CLI limits

Use the [limits table](../../legion-overseer/references/read-tools.md) before dispatch. It shows live members and the last reading saved from a [member run](run.md) or explicit ping, with its age. Legion reads the run's own session file. It shows `unknown` until Codex supplies a reading.

If a fresh check is needed, `legion limits --id <id> --ping` consumes quota, may be billable and leaves a session record. Foundry shows pay per use and its saved default deployment. An explicit Foundry check checks the Azure token only. Codex is **not yet proven against Foundry**.
