# Run Claude Code

Follow the [dispatch checklist](../../legion-overseer/references/task-loop.md#dispatch-checklist) for routing, model tiers and Foundry selection. Use the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route) for the Judge, read-only reviews and reviewer follow-ups. Follow [settle and close](../../legion-overseer/references/task-loop.md#settle-and-close) when the run ends. For a build in a folder Legion created, use the earlier dispatch ID and omit the worktree on resume.

Claude members start without MCP servers. Supply strategy evidence as attachments through the dispatch checklist. A resumed member uses the original Claude config directory.

For local runs, the owner's Mode choice on the Options page applies on every start, including a resume. Limited requires Claude Code 2.1.314 or later, restricts file edits and opens the report folder. Windows shell commands keep full access. On macOS and Linux, Limited requires Claude's shell sandbox. With Limited, Legion makes the unsigned build commit. Real Limited runs have been tried on Windows and Linux. macOS has yet to be tried.

For an SSH run, the report fallback holds the collected tail of stdout.

A rejected quota window alone leaves the run active. A terminal quota error fails the run. Other errors use the general failure output. When wait reports a quota hit, follow the [limit procedure](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit).

For interactive launches, use the [launcher guide](../../legion-personalisation/SKILL.md#use-the-owners-settings) and follow [takeover](../../legion-overseer/SKILL.md#take-over-and-advance). Claude reopens the recorded conversation when its exact transcript exists in the account's projects folder. The start hook records the ID Claude reports, including after a clear or compaction. Legion sets the session name to `<guardian-id> · <repository-folder>` on start and resume.

## Keep the session responsive

Claude Code delivers a completion notice for a background shell command. Run `legion wait <id>` in the background for a worker, or start a background command such as `gh run watch <id> --exit-status` for a hosted check. Read the result when the completion notice arrives. Follow [legion-overseer](../../legion-overseer/SKILL.md) for pending results and letters.

Claude Code's AskUserQuestion blocks the session. Use the plain-message question flow in [owner communication](../../legion-personalisation/SKILL.md#owner-communication).
