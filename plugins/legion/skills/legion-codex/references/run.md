# Run Codex CLI

Pass a model (`-m <named-model>`) only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`<command>` is the [run command](../../legion-overseer/references/task-loop.md#run-command). The overseer supplies `<repo>`, `<prompt>`, and `<report>`, all within the assigned repository or worktree. Start there and inherit the owner's environment, including user PATH and installed tools. For a legion run, set `LEGION_ROLE=member` and `LEGION_TASK=<prompt>` on that process only. Use the worker profile below.

```sh
LEGION_ROLE=member LEGION_TASK="<prompt>" <command> exec --dangerously-bypass-approvals-and-sandbox -C "<repo>" -o "<report>.last.md" - < "<prompt>"
```

PowerShell 7: set `$dotLegionParent` to the overseer's [`<home>`](../../legion-overseer/references/task-loop.md#run-command). Set `$account`, `$promptText`, `$repoPath` and `$report` from the assigned task. Keep the same process environment.

```powershell
$promptText | & legion --home $dotLegionParent run --account $account -- exec --dangerously-bypass-approvals-and-sandbox -C $repoPath -o "${report}.last.md" -
```

Legion always uses this unsandboxed profile so it can edit, run checks, and commit using the real machine setup. Stop if it cannot be applied; do not fall back to a sandbox or provision tools. The legion writes `<report>`; the overseer reads `<report>` and falls back to `<report>.last.md` (the last response saved by `-o`) only when `<report>` is missing. For a background process, redirect stdin from the prompt file and close it after sending, keep stderr in a task log, and wait for process completion, not log polls.

Legion uses the session ID printed by the worker to save the [limits reading](limits.md) from that session's file after the run.

Resume a stopped legion task from the **same account and folder** with `<command> exec --dangerously-bypass-approvals-and-sandbox resume --last <follow-up>` when the most recent session is known to be the task. Use its session ID instead of `--last` if another session may have run. `exec resume` has no `-C` option: start it with the repository folder as the working directory. Keep the task environment and unsandboxed profile for a legion resume. Never move a session between `CODEX_HOME` folders.

For the Judge, read-only reviews and reviewer follow-ups, use the normal member recipe above from the frozen detached worktree with the read-only brief. The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct. The overseer verifies the checkout after the run using the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route).

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md). Install and account login steps stay in [accounts.md](accounts.md).

## Guardian conductor

Legion starts `codex exec --dangerously-bypass-approvals-and-sandbox --cd "<brief folder>" --skip-git-repo-check` and directs Codex to `task.md`. The launch runs unsandboxed with approval prompts disabled. Subscription launches add `--ignore-user-config` while retaining the authentication home. Foundry launches need the account config for provider routing and authentication. Project and managed settings may still apply.

Codex enforces no conductor controls. The conductor relies on the task contract for tool use, exact commands, and file access. Guardian commands independently apply their launch, stopped-state and wake checks.

## Keep the session responsive

Codex gets no completion notice, so ending the turn ends the watch. Before waiting, tell the owner in the console and every connected channel that replies will be slower, and why. Then wait in the foreground, each wait returning within about 60 seconds. Prefer waiting on the same execution session with a timeout. To recover from a process id alone, use a timed wait (`Wait-Process -Id <pid> -Timeout 60` on Windows) or a bounded liveness check (`kill -0 <pid>`, then a short sleep, on POSIX). For CI, read it the way the repository is configured, with a timeout; on GitHub Actions, for example, `gh run watch <id> --exit-status` under a 60-second timeout. A timeout means still pending: read the repository inbox, answer the owner on the console and connected channels, then resume waiting until the result is terminal; then collect and act. These bounded waits are the allowed exception to "never poll in a loop". Never end the turn while a promised result is pending, except at a real owner decision or blocker, recorded in the handoff first (if the lease was lost, follow the takeover rule instead). Why and the blocking notice: [Keep the main session responsive](../../legion-overseer/SKILL.md#identity-and-hard-rules).

## Taking the overseer lease

Open the repository with `legion`, then follow [takeover](../../legion-overseer/references/takeover.md). Legion checks the launch and conversation together, including when shell commands run through a shared app server.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Codex member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, model, resume}` on stdin (absolute paths) and the worktree as working folder, and reads `{args, stdin, fallback}` from stdout. It uses the standard library only, never starts the tool and never sees credentials; bad input exits nonzero with one stderr line. Change the run's arguments there and in `tests/python/legion/test_dispatch_plans.py`.
