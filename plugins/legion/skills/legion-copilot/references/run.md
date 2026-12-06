# Run Copilot CLI

Pass `model` to `dispatch` only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`dispatch` starts members with the plan script below; the overseer builds no command and sets no member environment. The overseer supplies the brief, report, repository and worktree, all inside the assigned repository or worktree, and the member runs unsandboxed with the owner's installed tools. Collect the result with `legion wait <id>` and close it with `dispatch_close` as [the dispatch guide](../../legion-overseer/references/task-loop.md#dispatch) says. Follow the [member host boundary](../../legion-member/SKILL.md#host-safety), keep credentials out of briefs and logs, and stop if the unsandboxed profile cannot be applied; never fall back to a sandbox or provision tools. The member writes `<report>`. When it is missing, `legion wait` names the fallback file holding the member's final response. To continue after a question, dispatch again with `resume` set to that dispatch's ID, on the same account and worktree. Member runs appear in the [limits table](limits.md) while they are live. Copilot reports no usage window.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `mode` `review` from the frozen detached worktree with the read-only brief. The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct. The overseer verifies the checkout after the run using the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route).

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md), then follow [takeover](../../legion-overseer/references/takeover.md) to take the lease. Install and account login steps stay in [accounts.md](accounts.md).

## Guardian conductor

Legion starts `copilot -C "<brief folder>" -p "<task pointer>" -s --disable-builtin-mcps --no-custom-instructions` and supplies one `--allow-tool` shell rule for each approved command. The prompt directs Copilot to `task.md`. Prompt mode denies actions that need approval unless a permission rule or assisted approval covers them. The MCP flag disables the built-ins, and the instructions flag suppresses custom instruction files.

Legion uses `--allow-tool 'write(<absolute report path>)'` for Copilot's file-edit tools. The unscoped `write` rule covers all file writes. The inspected help does not establish global isolation from configured MCP servers and installed plugins, exact full-operand matching, rejection of chains of approved commands, brief-only reads, or a shell write restriction. The task supplies the exact operands and limits writes to the report. Guardian commands apply their launch, stopped-state and wake checks.

## Keep the session responsive

When this tool gives no completion notice, follow the [Codex recipe](../../legion-codex/references/run.md#keep-the-session-responsive): the same bounded cycle, `--timeout 60` on the oldest pending dispatch and `--timeout 0` on the others, with the CI watch and inbox check each cycle. If the turn-end hook holds the turn with "Wait on run <id>" or "Collect run <id>", continue with that cycle. Why and the blocking notice: [Keep the main session responsive](../../legion-overseer/SKILL.md#identity-and-hard-rules).

## Dispatch plan

`plan.py` in this skill folder holds the words of a Copilot member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, model, resume}` on stdin (absolute paths) and the worktree as working folder, and reads `{args, stdin, fallback}` from stdout. It uses the standard library only, never starts the tool and never sees credentials; bad input exits nonzero with one stderr line. Change the run's arguments there and in `tests/python/legion/test_dispatch_plans.py`.
