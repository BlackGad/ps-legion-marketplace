# Run Copilot CLI

Follow the [dispatch checklist](../../legion-overseer/references/task-loop.md#dispatch-checklist) for routing, model tiers and Foundry selection. Use the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route) for the Judge, read-only reviews and reviewer follow-ups. Follow [settle and close](../../legion-overseer/references/task-loop.md#settle-and-close) when the run ends. For a build in a folder Legion created, use the earlier dispatch ID and omit the worktree on resume.

Dispatch Copilot members through local or container accounts and through SSH accounts on Windows, Linux or macOS, with Copilot CLI 1.0.125 or later. If Legion refuses the version, follow the [installation guidance](install.md).

The Copilot skill recognizes monthly quota exhaustion and unavailable-model errors from stderr. Legion reports `resets unknown` for the quota diagnostic and suggests choosing another model for a recognized model error. Use the [named limits check](limits.md) for a live reading and the [limit procedure](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) for quota and any replacement model.

Resume only when `legion wait` reports a session ID. Legion retains the ID after successful settlement, including a completed build import. A failure, quota hit, stop or late collection calls for a fresh dispatch. If the session folder is missing, Legion refuses the resume before starting the member and asks for a fresh dispatch.

The launch prompt asks the member to read the complete staged brief and announces the new task and brief on resume. Copilot gets access to the run folder through `--add-dir`. Container members also get access to the two skill folders named by the member pack. Legion disables its MCP server for member runs. If Copilot still refuses to read a file, follow the [member's run-folder rule](../../legion-member/references/task.md#task-inputs-and-checks). The overseer reads the refusal in the member's report as evidence. Legion leaves the verdict to the overseer.

For local runs, the owner's Mode choice on the Options page applies on every start, including a resume. Limited enables the sandbox without approval prompts, opens the writable places, and grants access to the run folder and any uv-managed Python folder for reads. These grants also allow writes. If the limits cannot start, the run still exits successfully without running shell commands. Check the report for this before accepting the result.

For interactive launches, use the [launcher guide](../../legion-personalisation/SKILL.md#use-the-owners-settings) and follow [takeover](../../legion-overseer/SKILL.md#take-over-and-advance). Legion gives a fresh Copilot conversation a UUID. The start hook records Copilot's `sessionId` on startup, resume and new conversation events. The launcher checks the exact saved session folder before reopening. If the folder is missing, it starts a fresh conversation. Legion names every fresh chat `<guardian-id> · <repository-folder>`. A reopened chat keeps its existing name. Reread the base and current place after Copilot shortens the conversation. Its start hook has no compaction event.

## Keep the session responsive

Legion opens Copilot Guardian sessions with experimental mode so the letter extension can wake them. If Copilot asks to launch the extension, ask the owner to approve it. If it is unavailable, check Inbox on the next turn. Close and reopen the window after a Legion update to load the current extension.

When Copilot gives no completion notice for the result, follow [legion-overseer](../../legion-overseer/SKILL.md) for the bounded foreground wait.
