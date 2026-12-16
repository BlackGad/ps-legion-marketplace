# Run Codex CLI

Pass `model` to `dispatch` only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`dispatch` starts members with the plan script below; the overseer builds no command and sets no member environment. The overseer supplies the brief, report and repository inside the `dispatch` tool's `request` object, plus the worktree for a build or resume, and the member runs unsandboxed with the owner's installed tools. Follow [legion-overseer](../../legion-overseer/SKILL.md) for dispatch and collection. Follow the [member host boundary](../../legion-member/SKILL.md#host-safety), keep credentials out of briefs and logs, and stop if the unsandboxed profile cannot be applied; never fall back to a sandbox or provision tools. The member writes `<report>`. When it is missing, `legion wait` names the fallback file holding the member's last response. To continue after a question on a supplied worktree, dispatch again with `request.resume` set to that dispatch's ID, on the same account and worktree.

Legion saves no quota from a run. At exit, the Codex skill checks the final nonempty stderr line for a terminal quota error or an unavailable-model error. Legion can report a quota hit without a session ID. A clock-only reset uses the next occurrence in the member process's time zone when it can be resolved. Follow the [limit hit guidance](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when wait reports the hit.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and use [legion-overseer](../../legion-overseer/SKILL.md) for the frozen review.

For interactive overseer launches with explicit account/model/argument choices, use the [launcher guide](../../legion-personalisation/references/launcher.md). Install and account login steps stay in [accounts.md](accounts.md).

The Codex skill's `plan.py` declares interactive launch modes and the settings that carry the launch ID and Legion home to both shell commands and the Legion MCP server.

The lease checks `CODEX_THREAD_ID` for shell commands, `_meta.threadId` for MCP dispatch, close, takeover and memory calls, and `session_id` for hook events. Strategy writes use `_meta.threadId` when supplied, then the server's `CODEX_THREAD_ID`. With neither, the launch ID is sufficient for a strategy write.

Codex CLI has no launch option to name an overseer session. Follow the [Codex feature request](https://github.com/openai/codex/issues/46804).
When Codex ships the option, add this entry to [tool.json](../tool.json) and adjust the arguments and resume setting to match the CLI.
`"overseerNameArgs": {"arguments": ["--name", "{name}"], "onResume": true},`

## Keep the session responsive

A queued inbox pointer can arrive in the active thread. Follow [legion-overseer](../../legion-overseer/SKILL.md) for inbox handling.

Codex gets no completion notice. Use `legion wait <id> --timeout <seconds>` for dispatches in the overseer's bounded foreground cycle.

## Taking the overseer lease

Open the repository with `legion`, then follow [legion-overseer](../../legion-overseer/SKILL.md) for takeover. Legion checks the launch and conversation together, including when shell commands run through a shared app server. If two Codex conversations share a launch, explicitly taking the lease moves it to the calling conversation. Release and dismiss require the conversation that currently owns it.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Codex member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, run, model, resume}` on stdin (absolute paths) and the supplied worktree or repository as working folder. It reads `{args, stdin, fallback}` and, on resume, `session` with the recorded UUID. For a local overseer reopen, the plan uses the thread ID saved from the matching lease. It uses the standard library only, never starts the tool and never sees credentials. Bad input exits nonzero with one stderr line.
