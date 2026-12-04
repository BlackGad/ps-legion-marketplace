# Run Claude Code

Pass a model (`--model <named-model>`) only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`<command>` is the [run command](../../legion-overseer/references/task-loop.md#run-command). The overseer supplies `<repo>`, `<prompt file>`, and `<report>`, all within the assigned repository or worktree. Start there and inherit the owner's environment, including user PATH and installed tools. Use a fresh process for each task; set `LEGION_ROLE=member` and `LEGION_TASK=<prompt file>` for that process only. Use the worker profile below. From `<repo>`:

```sh
LEGION_ROLE=member LEGION_TASK="<prompt file>" <command> -p --permission-mode bypassPermissions --strict-mcp-config --output-format stream-json --verbose < "<prompt file>" > "<report>.stdout.md"
```

PowerShell 7: set `$dotLegionParent` to the overseer's [`<home>`](../../legion-overseer/references/task-loop.md#run-command). Set `$account`, `$promptText`, `$repoPath` and `$report` from the assigned task. Keep the same process environment and capture stdout in `<report>.stdout.md`.

```powershell
$promptText | & legion --home $dotLegionParent run --account $account -- -p --permission-mode bypassPermissions --strict-mcp-config --output-format stream-json --verbose > "${report}.stdout.md"
```

`--strict-mcp-config` (with no `--mcp-config`) makes the run load no MCP servers: only the overseer connects channels, and a legion run must never start a channel plugin or any other MCP server, or two programs poll one bot and the run swallows the owner's messages.

Legion uses this unsandboxed profile so the member can edit, run checks and commit with the installed tools. Follow the [member host boundary](../../legion-member/SKILL.md#host-safety). Host restrictions are in the skill. Keep the account's config folder in use so Claude can load its plugin skills. Stop if the profile cannot be applied. Do not fall back to a sandbox or provision tools.

The member writes `<report>`. Legion saves the usage reading from the event stream and writes the final response text to stdout. The overseer reads `<report>.stdout.md` when `<report>` is missing. For a background launch, redirect stdin from the prompt file, stdout to the fallback file and stderr to a separate task log. Close unused stdin and wait for completion. Keep credentials out of the prompt and logs.

To continue a legion task after a question, use the same account and folder and add `--resume <session-id>` to the worker arguments above. Use `--continue` only when the latest session is certainly the task session. Keep the task environment and output flags, and append stdout to `<report>.stdout.md`. Never resume a Claude session with another account.

For the Judge, read-only reviews and reviewer follow-ups, use the normal member recipe above from the frozen detached worktree with the read-only brief. The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct. The overseer verifies the checkout after the run using the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route).

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md), then follow [takeover](../../legion-overseer/references/takeover.md) to take the lease. Install and account login steps stay in [accounts.md](accounts.md).

## Guardian conductor

Legion starts a fresh `-p` run in the brief folder and directs Claude to `task.md`. It passes `--restricted --safe-mode --strict-mcp-config`, supplies no MCP config, and selects `--tools Bash,Read,Write`. The `dontAsk` permission mode and `--permission-prompts none` deny requests that would prompt. The allow rules name each approved Bash command in full, plus `Read(./**)` and `Write(./report.md)`.

The inspected Claude Code 2.1.336 help does not establish full-operand matching, rejection of chains made entirely of allowed commands, or confinement of Bash writes to the report. File-tool directory restrictions apply to file tools. Admin-managed settings and managed plugin hooks are exceptions to the startup isolation. The task lists the exact operands and requires one command at a time. Guardian commands still apply their own launch, stopped-state and wake checks.

## Keep the session responsive

Claude Code offers background shell commands: start long steps in the background and read the output when the completion notice arrives. Why and the blocking notice: [Keep the main session responsive](../../legion-overseer/SKILL.md#identity-and-hard-rules).

The overseer never ends a turn on a promised result unless a background command is running that will notify on completion for that result. If the result has no process (hosted CI), start a background command that waits for its terminal state, for example `gh run watch <id> --exit-status`, and read the result when notified.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Claude member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, model, resume}` on stdin (absolute paths) and the worktree as working folder, and reads `{args, stdin, fallback}` from stdout. It uses the standard library only, never starts the tool and never sees credentials; bad input exits nonzero with one stderr line. Change the run's arguments there and in `tests/python/legion/test_dispatch_plans.py`.
