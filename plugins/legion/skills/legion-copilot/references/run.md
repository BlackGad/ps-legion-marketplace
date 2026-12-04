# Run Copilot CLI

Pass a model (`--model <named-model>`) only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`<command>` is the [run command](../../legion-overseer/references/task-loop.md#run-command). Read the task prompt from the overseer's file. The prompt, report and logs stay inside the assigned repository or worktree, under `.legion/temp/` for scratch files; never invent a path directly under the system temp folder. If no report path was supplied, keep the `<report>` placeholder and ask the overseer for it. Start there and inherit the owner's environment, including user PATH and installed tools. Use the worker profile below. In the task repo, legion prompt mode is:

```sh
<command> -p "Read and follow the task in <prompt path>." -s --allow-all-tools --deny-tool='shell(git push)' > "<report>.stdout.md"
```

PowerShell 7: set `$dotLegionParent` to the overseer's [`<home>`](../../legion-overseer/references/task-loop.md#run-command). Set `$account`, `$promptPath`, `$repoPath` and `$report` from the assigned task. Keep the same process environment and capture stdout in `<report>.stdout.md`.

```powershell
$promptText = "Read and follow the task in $promptPath."
& legion --home $dotLegionParent run --account $account -- -p $promptText -s --allow-all-tools '--deny-tool=shell(git push)' > "${report}.stdout.md"
```

For legion member work, set `LEGION_ROLE=member` and `LEGION_TASK=<prompt path>` on this process only. `-p` is non-interactive and `--allow-all-tools` permits tools to run automatically without confirmation, including editing, checks, and local commits. Legion uses this profile without a CLI sandbox to see the real machine setup; stop if it cannot be applied and do not provision tools. `--deny-tool='shell(git push)'` takes precedence and blocks that push command, using the exact quoted syntax in help; the legion contract forbids all pushing. `-s` keeps stdout to the final response. The member writes `<report>`; the overseer reads `<report>.stdout.md` only when `<report>` is missing. Pass a one-line prompt naming the prompt file, with the whole argument quoted so paths with spaces stay intact; a `.cmd` command such as `legion.cmd` cuts a multi-line argument at the first line break. The agent reads every line from the named file. From a script, close stdin; a process left waiting on stdin may hang. For long work, launch in the background, capture stdout/stderr separately, and wait for completion.

Member runs appear in the [limits table](limits.md) while they are live. Copilot reports no usage window.

For the Judge, read-only reviews and reviewer follow-ups, use the normal member recipe above from the frozen detached worktree with the read-only brief. The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct. The overseer verifies the checkout after the run using the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route).

For a legion follow-up after a question, use `--resume=<session-id> -p "<follow-up>" -s --allow-all-tools --deny-tool='shell(git push)'` on the same account and folder. Use the latest-session shortcut only when certain it is the task session. Keep the task environment for legion resumes. Reviewer follow-ups keep the read-only denials above.

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md), then follow [takeover](../../legion-overseer/references/takeover.md) to take the lease. Install and account login steps stay in [accounts.md](accounts.md).

## Guardian conductor

Legion starts `copilot -C "<brief folder>" -p "<task pointer>" -s --disable-builtin-mcps --no-custom-instructions` and supplies one `--allow-tool` shell rule for each approved command. The prompt directs Copilot to `task.md`. Prompt mode denies actions that need approval unless a permission rule or assisted approval covers them. The MCP flag disables the built-ins, and the instructions flag suppresses custom instruction files.

Legion uses `--allow-tool 'write(<absolute report path>)'` for Copilot's file-edit tools. The unscoped `write` rule covers all file writes. The inspected help does not establish global isolation from configured MCP servers and installed plugins, exact full-operand matching, rejection of chains of approved commands, brief-only reads, or a shell write restriction. The task supplies the exact operands and limits writes to the report. Guardian commands apply their launch, stopped-state and wake checks.

## Keep the session responsive

When this tool gives no completion notice, follow the [Codex recipe](../../legion-codex/references/run.md#keep-the-session-responsive). Why and the blocking notice: [Keep the main session responsive](../../legion-overseer/SKILL.md#identity-and-hard-rules).

## Dispatch plan

`plan.py` in this skill folder holds the words of a Copilot member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, model, resume}` on stdin (absolute paths) and the worktree as working folder, and reads `{args, stdin, fallback}` from stdout. It uses the standard library only, never starts the tool and never sees credentials; bad input exits nonzero with one stderr line. Change the run's arguments there and in `tests/python/legion/test_dispatch_plans.py`.
