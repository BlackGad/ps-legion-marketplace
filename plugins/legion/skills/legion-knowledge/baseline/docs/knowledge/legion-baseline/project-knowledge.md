# Legion baseline

## Purpose, audience, and current state

These public lessons are for owners and overseers who use legion to plan, assign, and review work. Read them when deciding how to run a task or check its result. Follow the owner's instructions within their stated scope.

## How the work fits together

The overseer assigns work and checks results. A member works in its assigned worktree, commits locally, and reports what happened. Assign independent tasks to separate lanes with clear file ownership. Sequence tasks that share files or depend on earlier results. Share the test worker budget when lanes run large suites. [lb-split-work]

Judge scheduling choices by whether they save the owner's time. Wait in the background and prepare the next task while members work. Batch reviews of combined changes, prepare questions ahead, and group small fixes. Run quick checks on each task and save expensive checks for planned stop points on a ready group of changes. Reuse approved reviews. [lb-save-owner-time]

## Decisions and alternatives

Use the owner's notes and current account capacity to choose an eligible account. Check when capacity was last observed. Pick a model tier for the capability the work needs and record the task, tier, account, model choice, and owner preference in the routing line. [lb-route-work]

Start with the standard library or an existing helper for platform details. When new code is needed, explain the missing behavior and test it at the boundary. [lb-reuse-platform-code]

Choose the simplest solution that meets the requirements. Make the code easy to follow with clear names, plain control flow, explicit behavior, and clear ownership. Remove duplication, simplify or delete code where possible, and justify any new abstraction. Keep the change in scope and preserve correctness and meaningful coverage. [lb-keep-it-simple]

## Facts and evidence

In Codex CLI, an enabled plugin can still have an untrusted hook. A change to a hook or its script can require trust again. Include any action the owner needs to take in the result, point them to `/hooks` in the affected account, and check the next startup if it depends on the hook. [lb-check-hook-trust]

## Requirements and limits

A member commits with the repository's effective Git identity and omits agent attribution. The overseer checks the commits and their expected base before pushing. [lb-use-repo-identity]

Use the tool's member run guide. Start in the assigned worktree and keep the task files there. Claude Code's strict MCP configuration keeps the overseer's channels out of the member run. Copilot CLI's member prompt points to a file inside the checkout. [lb-set-up-member-runs]

When writing or shortening a rule or brief, keep why the work matters, the question it answers, what must be kept, and what done looks like. Keep hard boundaries explicit. [lb-keep-task-intent]

## Workflows

Run required task checks as changes land. Batch independent review and broader checks on the combined work at the planned decision point. Investigate intermittent failures and rerun the checks affected by the fix. [lb-size-checks]

Review a fixed commit. Ask one independent reviewer to show what fails, when it fails, and what could fix it. Check the changed lines, fixes, and open acceptance issues on follow-up. Follow required CI for the current head commit through to completion. Investigate failures and watch the replacement run. [lb-review-changes] [lb-check-current-ci]

Test visible output and files with fakes at the tool boundary, using temporary configuration homes. Use isolated real-tool checks where supported and turn reproducible faults into focused tests. For upgrades, install legion in an isolated setup, run the supported update path with `legion update`, and check the result, installed versions, and existing settings and registrations. [lb-test-tool-boundaries] [lb-test-upgrades]

At milestone close, grow what the system can do without a matching increase in architectural complexity, implementation surface, or the effort to understand it. Put KISS and human readability first while preserving correctness, intended behavior, contracts, and approved requirements. Follow the shipped finalisation method and prompts in full.

1. **Rethink** is read-only and uses a strong or owner-approved frontier model. Start with Inquisition, “Should it exist?” Then run Synthesis, “What is the simplest coherent way for it to exist?” Produce one decision list and bring scope or contract changes to the owner.
2. **Simplify** uses a working-tier model. Apply the settled decisions, then run Purification, “What can be removed or simplified without losing value?” Include docs, skills, and instructions.
3. **Judge** uses fresh context and a different provider from the builder. Run Judgment in full as a read-only acceptance check, “Is the resulting system worthy of acceptance?” Return each finding once to the stage that owns it and repeat only the affected checks unless the fixes invalidate the wider assessment.

Each stage may find that no change is needed. Each change needs a purpose beyond showing that a stage ran. Use `git diff --stat` to track production lines, test lines, and modules alongside correctness, readability, and meaningful coverage. [lb-finish-milestone]

## Risks and recovery

Keep completed steps intact when an operation is interrupted. Test how an incomplete operation recovers and how a completed one behaves when repeated. [lb-retry-safely]

If a watch ends early or a member may need help, check whether the process is live and read its output before intervening. Resume by the recorded session ID in the original account and worktree when supported. If an account limit requires a switch, hand an allowed account the task, saved changes, and remaining checks in a fresh run. [lb-recover-member] [lb-resume-member]

Use responsive waits when channels are connected. Blocking terminal dialogs leave incoming channel messages unanswered. Send one question at a time in the console and on connected channels, accept the answer where it arrives, and confirm it on the other channels. Escape Telegram messages for the selected format and pass it explicitly on every send. [lb-keep-owner-reachable] [lb-format-replies]

## Terms

A **lane** is an independent stream of work in its own worktree. A **gate** is a check the repository requires at a given stage. The **Judge** is the independent reviewer at milestone close.

## Gaps

Exact checks, capacity limits, and supported update paths depend on the repository and current tool versions. Use the repository's current guidance for those details.

## Next actions

Where a lesson applies, follow its public evidence link for the current procedure. If work changes the lesson, update the public source and its evidence before refreshing this checkpoint.

## Scope, trust, and refresh

The source ledger links every lesson to its public source in the legion repository. The checkpoint is shared guidance. Use the evidence revision and source hashes to check provenance. Refresh from reviewed public lesson files, preserve their IDs, and seal and verify the new bundle.
