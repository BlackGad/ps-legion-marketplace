# Takeover and handoff

Reconcile all promised future outcomes under [pending results](pending-results.md), including hosted checks and external jobs as well as worker rows.

Activate only on the owner's request in a repo with `.legion/state`; either member marker (`LEGION_ROLE=member` or `LEGION_TASK`) disables the overseer. Load personalisation and notes, then repo rules, `.legion/configuration/project.json`, `.legion/configuration/workflow.md`, `.legion/scripts/index.md`, and the handoff. Read the relevant spec and plan when present.

Read `.legion/state/handoff.md`, recent history, code status and code commits. In Private mode also read the inner Git status and log. Use the headings in the [handoff template](../../legion-repository/references/handoff-template.md), keeping branch and base together. Follow [roadmap.md](roadmap.md#report-status) for work position and status, and use the current items to find their spec, plan and resume detail.

Read status with the plugin's `legion` MCP `status` tool first, falling back to `legion status --json` if startup fails. For selected-account limits use its `limits` tool first; follow [selection, side effects and CLI fallback](read-tools.md). Members never call these tools.

Commit handoff, history detail and item notes in the Git repository that owns `.legion/state`. Private uses `git -C <repo>/.legion` with paths such as `state/handoff.md`; Shared uses `git -C <repo>` with `.legion/state/...` paths. Keep code commits in the outer repo. Stage only the intended files. The strategy tools commit structured changes themselves.

Only the lease holder edits the handoff. Keep the handoff short and archive finished milestone details in `state/history/`. Ad hoc work records only what must survive the session, such as a running legion task, its review, or a blocked next action.

Open the repository with `legion`, then run `legion lease take` in its Guardian session. Do the same after self-update. Repeating from the current holder skips. A new take checks that the launch receipt names this repository and reports the previous holder when replacing it. If you see `open this repository with legion`, ask the owner to open it with `legion`. Add `--repo <repo>` to name the session's repository from a different directory. Use `legion --home <home> lease take` for an explicit home.

If the repository has no Guardian, ask the owner to run `legion` in a terminal and choose an existing Guardian or create one. An unattended launch uses the saved assignment or an explicit `--guardian <id>` for an existing Guardian. After a self-update, if the relaunch reports a missing assignment, ask the owner to reopen the repository in a terminal.

If two Codex conversations share a launch, explicitly taking the lease moves it to the calling conversation. Release, dismiss and self-update require the conversation that currently owns it. If the previous overseer is still polling the same Telegram bot, the new Codex launch starts receiving Telegram messages after the previous poller stops.

On a fresh wake after a [Guardian transfer](transfer.md), take the lease and read this repository's handoff and the conductor's report before continuing. If the session hook names an owed greeting, greet in that verified chat in the Guardian's voice and acknowledge it only after confirmed delivery. Follow the channel skill's sending reference for that acknowledgement.

## Lease checks

Run `legion lease status` once after taking the lease at takeover and once immediately before launching a member. Continue only if it prints `yours`. Goals and backlog writes check the lease themselves.

If Legion reports an unreadable lease, run `legion lease take` and check the lease again. For any other failed lease check or refusal, stop overseer work and tell the owner in one message on the console and every connected channel. If another session took over, name it and direct the owner there. Keep the lease while waiting for the owner. Run `legion lease release` from the same session when the owner ends overseer work or hands over.

## Reconcile running work

Every overseer start (takeover, relaunch, account switch, compaction) begins with the `dispatches` list from status, which survives the restart because members run detached. For each active dispatch, re-arm one `legion wait <id>` with your tool's wait style and never dispatch it again. Status omits closed dispatches and a dispatch call may have been cut off, so then take every dispatch ID the handoff records that status did not list and run `legion wait <id> --timeout 0` on it. Branch on the real outcome:

| `legion wait` result | Action |
| --- | --- |
| `unknown dispatch <id>` (exit 2) | The call never reserved a row. Repeat `dispatch` with the request saved in the handoff row and the same ID. |
| `pending` or `overdue` (exit 5) | Still running; re-arm its wait. Never dispatch again. |
| `done`, `failed` or `stopped`, open or already closed | Collect by ID: read the report, the fallback `legion wait` names, the log and any task commit, review it as below, record the evidence and next action in the handoff, then call `dispatch_close` with the ID (repeating it is safe). |
| `lost` (exit 4) | Its worktree path is retired and may still change, so its evidence is provisional. Recover in a fresh worktree from a known commit under a new ID, as the table below says. Close the lost dispatch after recording this. |

A dispatch force-stopped by an update keeps its worktree available for resuming work. A handoff row with no dispatch ID and no status entry has only the evidence below to go on: a report file, a task commit, or work left in the worktree.

For each `Legion running` row, check in this order:

| Evidence | Action |
| --- | --- |
| Dispatch active in status | Wait with `legion wait <id>`; do not duplicate the run. |
| Report present (check `<report>`, then the fallback file that `legion wait` names) | Immediately write `State: reviewing reports` and `Next action: review task N report, then indexed gates` before running the gate or another task action. Read `legion-member/references/report-format.md`, review the report, commit, scope, checks, and questions. Record result, then close its dispatch if one exists, and remove the running row. |
| Task commit present, report absent | Review from the commit and plan or scoped ad hoc brief; record the missing report and result. |
| Dispatch `stopped` by an update, or the process gone with no report and no task commit | An update ended the run. With a session id from `legion wait`, dispatch again with `resume` set to its ID on the same account and worktree. Otherwise rerun from the handoff's task file under a new dispatch ID. Record which you did, then close the old dispatch. |
| No report or task commit | Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`. List untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/`, preserving their relative paths. Record the patch and copy paths in the handoff. Dispatch again, on the same account to resume or on another routed account with the patch and a fresh prompt. A `lost` dispatch retires its worktree path, so use a fresh worktree. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves. |

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. At dispatch time, write the new row with account, task, prompt/report/log paths, base commit, start time, the chosen dispatch ID and the full request, and add the session id when `legion wait` reports one; set next action to `wait for task N, then review` before calling `dispatch`. This applies to ad hoc legion runs too. After completion, record commit/check/report evidence, remove its row, and set the next action. Each milestone step and owner question gets a write-ahead handoff update, written to disk at once and committed with its stage. Questions before taking the lease write nothing.
