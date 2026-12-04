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

Start with the `dispatches` list from status. For each active dispatch, resume waiting with `legion wait <id>` without launching it again. For finished dispatches that are still open, check the handoff and use the journal ID to collect any outstanding result. Once the result is collected, call `dispatch_close` with its ID. A dispatch force-stopped by an update keeps its worktree available for resuming work.

For each `Legion running` row, check in this order:

| Evidence | Action |
| --- | --- |
| Process alive | Wait for completion; do not duplicate the run. |
| Report present (check `<report>`, then the fallback its run recipe names: `<report>.stdout.md`, or `<report>.last.md` for Codex) | Immediately write `State: reviewing reports` and `Next action: review task N report, then indexed gates` before running the gate or another task action. Read `legion-member/references/report-format.md`, review the report, commit, scope, checks, and questions. Record result and remove the running row. |
| Task commit present, report absent | Review from the commit and plan or scoped ad hoc brief; record the missing report and result. |
| Process gone, no report, no task commit, and the log shows `stopped for an update` | An update ended the run. Resume a Codex member with a recorded session id on the same account and worktree using the Codex resume recipe. Rerun Claude and Copilot members, and Codex members without a recorded id, from the handoff's task file. Record which one you did. |
| No report or task commit | Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`. List untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/`, preserving their relative paths. Record the patch and copy paths in the handoff. Relaunch through the matching tool skill, same account for resume or another routed account with patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves. |

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. At launch time, write the new row with account, task, prompt/report/log paths, base commit, and start time, and add its session id when `legion run` reports one; set next action to `wait for task N, then review` before starting the tool. This applies to ad hoc legion runs too. After completion, record commit/check/report evidence, remove its row, and set the next action. Each milestone step and owner question gets a write-ahead handoff update, written to disk at once and committed with its stage. Questions before taking the lease write nothing.
