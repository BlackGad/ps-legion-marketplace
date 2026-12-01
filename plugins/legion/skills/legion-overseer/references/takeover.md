# Takeover and handoff

Reconcile all promised future outcomes under [pending results](pending-results.md), including hosted checks and external jobs as well as worker rows.

Activate only on the owner's request in a repo with `.legion/state`; either member marker (`LEGION_ROLE=member` or `LEGION_TASK`) disables the overseer. Load personalisation and notes, then repo rules, `.legion/configuration/project.json`, `.legion/configuration/workflow.md`, `.legion/scripts/index.md`, and the handoff. Read the relevant spec and plan when present.

Read `.legion/state/handoff.md`, recent history, code status and code commits. In Private mode also read the inner Git status and log. Use the headings in the [handoff template](../../legion-repository/references/handoff-template.md), keeping branch and base together. Follow [roadmap.md](roadmap.md#report-status) for work position and status, and use the current items to find their spec, plan and resume detail.

Read status with the plugin's `legion` MCP `status` tool first, falling back to `legion status --json` if startup fails. For selected-account limits use its `limits` tool first; follow [selection, side effects and CLI fallback](read-tools.md). Members never call these tools.

Commit handoff, history detail and item notes in the Git repository that owns `.legion/state`. Private uses `git -C <repo>/.legion` with paths such as `state/handoff.md`; Shared uses `git -C <repo>` with `.legion/state/...` paths. Keep code commits in the outer repo. Stage only the intended files. The strategy tools commit structured changes themselves.

Only the lease holder edits the handoff. Keep the handoff short and archive finished milestone details in `state/history/`. Ad hoc work records only what must survive the session, such as a running legion task, its review, or a blocked next action.

The lease is `.legion/temp/overseer.lock`. After a self-update, first take it with `legion lease take --tool <tool> --account <id>`, using the tool and account that held it before the restart. Use the same explicit form outside Legion or whenever launcher identity is unavailable. In other Legion-launched sessions, `legion lease take` reads identity from the launcher, and either explicit option can override its value. To look up the launcher in a specific home, use `legion --home <home> lease take`. Check it by reading `repository.lease` in a current status result (the `status` tool or `legion status --json`), refreshed after a take or release when the current state is needed. When `repository.lease` is null or MCP is unavailable, use `legion lease status`. Release it with `legion lease release`. Add `--repo <repo>` to any `legion lease` command when working from a different directory. Never write or delete the lock directly.

`take` creates the lock exclusively and writes `tool`, `account`, `pid`, `processStartedAt`, `host` and `startedAt`, plus `session` for a Codex thread. The PID and start time always come from the same process. For a Codex overseer started by the Legion launcher, the owner is its interactive client. For other sessions, the default owner is the nearest non-shell ancestor. If only shell ancestors survive, pass the agent session's process ID with `--process-id` to take and release the lease.

The Codex launcher identifies the interactive client even when another client started the app server that runs the commands. The daemon is ineligible. If Legion asks for the PID, follow these steps.

1. Run the process-list command from the refusal. On Windows, use `Get-CimInstance Win32_Process -Filter "Name LIKE 'codex%'" | Select-Object ProcessId,ParentProcessId,CreationDate,CommandLine`. On Linux or macOS, use `ps -eo pid,ppid,lstart,args | grep '[c]odex'`.
2. Find the interactive Codex process by its exact resume thread ID or by matching its parent process and start time to the terminal the owner used. If you cannot identify it uniquely, ask the owner to identify the originating terminal. Leave the lease free if this thread has no separate interactive process.
3. Retry with `legion lease take --tool codex --account <id> --process-id <pid>`. From the same Codex thread, run `legion lease release` to release its live lease. When releasing by PID, use the same ID with `legion lease release --process-id <pid>`.

A lock without `processStartedAt` is invalid and stale. For a valid lock, a local PID with the recorded process start time is held, a dead or reused PID is stale, and a different host is foreign. On held or foreign, tell the owner and wait. On stale, the owner's request to continue already authorizes taking over. Host names compare without case (`HOST-A` and `host-a` are the same machine). Keep the lease while waiting for the owner, because nudges and channel messages go to the lease holder. Release it only when the owner ends overseer work or hands over. Do not infer member mode from a lease.

A clean release also cleans up the temporary `.legion/temp/overseer.lock.takeover` guard when permissions allow.

For each `Legion running` row, check in this order:

| Evidence | Action |
| --- | --- |
| Process alive | Wait for completion; do not duplicate the run. |
| Report present (check `<report>`, then the fallback its run recipe names: `<report>.stdout.md`, or `<report>.last.md` for Codex) | Immediately write `State: reviewing reports` and `Next action: review task N report, then indexed gates` before running the gate or another task action. Read `legion-member/references/report-format.md`, review the report, commit, scope, checks, and questions. Record result and remove the running row. |
| Task commit present, report absent | Review from the commit and plan or scoped ad hoc brief; record the missing report and result. |
| Process gone, no report, no task commit, and the log shows `stopped for an update` | An update ended the run. Resume a Codex member with a recorded session id on the same account and worktree using the Codex resume recipe. Rerun Claude and Copilot members, and Codex members without a recorded id, from the handoff's task file. Record which one you did. |
| No report or task commit | Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`. List untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/`, preserving their relative paths. Record the patch and copy paths in the handoff. Relaunch through the matching tool skill, same account for resume or another routed account with patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves. |

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. At launch time, write the new row with account, task, prompt/report/log paths, base commit, and start time, and add its session id when `legion run` reports one; set next action to `wait for task N, then review` before starting the tool. This applies to ad hoc legion runs too. After completion, record commit/check/report evidence, remove its row, and set the next action. Each milestone step and owner question gets a write-ahead handoff update, written to disk at once and committed with its stage. Questions before taking the lease write nothing.
