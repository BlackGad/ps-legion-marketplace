# Run Claude Code

Pass `model` to `dispatch` only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`dispatch` starts members with the plan script below; the overseer builds no command and sets no member environment. The overseer supplies the brief, report and repository inside the `dispatch` tool's `request` object, plus the worktree for a build or resume, and the member runs unsandboxed with the owner's installed tools. Follow [legion-overseer](../../legion-overseer/SKILL.md) for dispatch and collection. Legion keeps the member's host boundary: follow the [member host boundary](../../legion-member/SKILL.md#host-safety), keep credentials out of briefs and logs, and stop if the unsandboxed profile cannot be applied; never fall back to a sandbox or provision tools.

`--strict-mcp-config` with no MCP config makes the Claude member load no MCP servers. Keep this isolation for every Claude member. Follow `legion-overseer` to supply strategy evidence for the task. The member writes `<report>`. When it is missing, `legion wait` names the fallback file holding the member's last response. To continue after a question on a supplied worktree, dispatch again with `request.resume` set to that dispatch's ID, on the same account and worktree. Never resume a Claude session with another account.

For SSH runs, the fallback holds the collected tail of the member's stdout.

The Claude skill reads usage errors from bounded stream lines in its `stream.py` reader. A rejected window event alone leaves the run active. A terminal quota error fails that run. Follow the [limit hit guidance](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when wait reports the hit.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and use [legion-overseer](../../legion-overseer/SKILL.md) for the frozen review.

For interactive overseer launches with explicit account/model/argument choices, use the [launcher guide](../../legion-personalisation/references/launcher.md), then follow [legion-overseer](../../legion-overseer/SKILL.md) for takeover. Install and account login steps stay in [accounts.md](accounts.md).

## Keep the session responsive

Claude Code delivers a completion notice for a background shell command. Run `legion wait <id>` in the background for a worker, or start a background command such as `gh run watch <id> --exit-status` for a hosted check. Read the result when the completion notice arrives. Follow [legion-overseer](../../legion-overseer/SKILL.md) for pending results and inbox handling.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Claude member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, run, model, resume}` on stdin (absolute paths) and the supplied worktree or repository as working folder. It reads `{args, stdin, fallback}` and, on resume, `session` with the recorded UUID. For a local overseer reopen, the plan checks for the exact saved conversation's transcript in the account's projects folder. It uses the standard library only, never starts the tool and never sees credentials. Bad input exits nonzero with one stderr line.
