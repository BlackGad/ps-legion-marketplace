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

Every overseer start (takeover, relaunch, account switch, compaction) makes one pass over the union of the dispatch IDs in the `dispatches` list from status and the dispatch IDs the handoff records. Members run detached, so both survive the restart. Status omits closed dispatches and a dispatch call may have been cut off, which is why the handoff IDs are included. Poll each ID once with `legion wait <id> --timeout 0` and never dispatch a known ID again. Record the result in one table row per ID, then act on it:

| `legion wait` result | Action |
| --- | --- |
| `unknown dispatch <id>` (exit 2) | The call never reserved a row. Repeat `dispatch` with the request saved in the handoff row and the same ID. |
| `pending` or `overdue` (exit 5) | Still running. Re-arm one `legion wait <id>` with your tool's wait style. |
| `done` | Collect by ID: read the report or the fallback `legion wait` names, the log and any task commit, and review it. Reports are reviewed with `legion-member/references/report-format.md`: commit, scope, checks and questions. |
| `failed` | Collect the evidence first (report, fallback, log, commit, worktree changes), then decide the next action from it. |
| `stopped` by `legion update` (the reason says it was force-stopped) | The update retired its worktree, because a process outside Legion's view may still write there. Collect what exists as evidence, then dispatch afresh in a new worktree from the task file under a new ID. Never resume across worktrees. |
| `stopped` otherwise | Collect the evidence first, as for `failed`. |
| `lost` (exit 4) | Its worktree path is retired and may still change, so its evidence is provisional. Recover in a fresh worktree from a known commit under a new ID. |

For every terminal result (`done`, `failed`, `stopped`, `lost`, open or already closed): write `State: reviewing reports` and `Next action: review task N report, then indexed gates` before running a gate or another task action; save the evidence (state, report or fallback path, commit, checks) and the next action to the handoff; then call `dispatch_close` with the ID and remove its running row. `dispatch_close` needs the lease of the row's repository, and repeating it is safe. The retired worktree of a `lost` or force-stopped dispatch stays retired after the close.

Only work with no dispatch ID, such as an ad hoc run from before dispatch existed, falls back to evidence. For such a `Legion running` row, check in this order: a report file (review it as above); a task commit with no report (review from the commit and the plan or scoped brief, and record the missing report); otherwise work left in the worktree. Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`, list untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/` preserving their relative paths, and record the paths in the handoff. Then dispatch afresh under a new ID with the patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves.

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. At dispatch time, write the new row with account, task, prompt/report/log paths, base commit, start time, the chosen dispatch ID and the full request, and add the session id when `legion wait` reports one; set next action to `wait for task N, then review` before calling `dispatch`. This applies to ad hoc legion runs too. After completion, record commit/check/report evidence, remove its row, and set the next action. Each milestone step and owner question gets a write-ahead handoff update, written to disk at once and committed with its stage. Questions before taking the lease write nothing.
