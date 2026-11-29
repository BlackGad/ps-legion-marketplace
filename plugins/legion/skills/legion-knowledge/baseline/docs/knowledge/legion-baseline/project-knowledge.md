# Legion baseline

## Purpose, audience, and current state

These public lessons are for owners and overseers who use legion to plan, assign, and review work. Read them when deciding how to run a task or check its result. Follow the owner's instructions within their stated scope.

## How the work fits together

The overseer assigns work and checks results. A member works in its assigned worktree, commits locally, and reports what happened. Assign independent tasks to separate lanes with clear file ownership. Sequence tasks that share files or depend on earlier results. Share the test worker budget when lanes run large suites. [lb-split-work]

## Decisions and alternatives

Use the owner's notes and current account capacity to choose an eligible account. Check when capacity was last observed. Pick a model tier for the capability the work needs and record the choice and its reason in the routing line. [lb-route-work]

Start with the standard library or an existing helper for platform details. When new code is needed, explain the missing behavior and test it at the boundary. [lb-reuse-platform-code]

## Facts and evidence

In Codex CLI, an enabled plugin can still have an untrusted hook. A change to a hook or its script can require trust again. Include any action the owner needs to take in the result, point them to `/hooks` in the affected account, and check the next startup if it depends on the hook. [lb-check-hook-trust]

## Requirements and limits

A member commits with the repository's effective Git identity and omits agent attribution. The overseer checks the commits and their expected base before pushing. [lb-use-repo-identity]

Use the tool's member run guide. Start in the assigned worktree and keep the task files there. Claude Code's strict MCP configuration keeps the overseer's channels out of the member run. Copilot CLI's member prompt points to a file inside the checkout. [lb-set-up-member-runs]

## Workflows

Run required task checks as changes land. Batch independent review and broader checks on the combined work at the planned decision point. Investigate intermittent failures and rerun the checks affected by the fix. [lb-size-checks]

Review a fixed commit. Ask one independent reviewer to show what fails, when it fails, and what could fix it. Check the changed lines, fixes, and open acceptance issues on follow-up. Follow required CI for the current head commit through to completion. Investigate failures and watch the replacement run. [lb-review-changes] [lb-check-current-ci]

Test visible output and files with fakes at the tool boundary, using temporary configuration homes. Use isolated real-tool checks where supported and turn reproducible faults into focused tests. For upgrades, start with the latest published version, exercise the supported update path into the candidate, and check the first result, version agreement, settings, and registrations. [lb-test-tool-boundaries] [lb-test-upgrades]

At milestone close, use Rethink to decide what the whole system needs, Simplify to apply approved decisions and remove excess, and an independent Judge to check the result. Bring changes to scope or contracts to the owner. [lb-finish-milestone]

## Risks and recovery

Keep completed steps intact when an operation is interrupted. Test how an incomplete operation recovers and how a completed one behaves when repeated. [lb-retry-safely]

If a watch ends early or a member may need help, check whether the process is live and read its output before intervening. Resume by the recorded session ID in the original account and worktree when supported. If an account limit requires a switch, hand an allowed account the task, saved changes, and remaining checks in a fresh run. [lb-recover-member] [lb-resume-member]

Use responsive waits when channels are connected. Send one question at a time in the console and on connected channels, accept the answer where it arrives, and confirm it on the other channels. Escape Telegram messages for the selected format and pass it explicitly on every send. [lb-keep-owner-reachable] [lb-format-replies]

## Terms

A **lane** is an independent stream of work in its own worktree. A **gate** is a check the repository requires at a given stage. The **Judge** is the independent reviewer at milestone close.

## Gaps

Exact checks, capacity limits, and supported update paths depend on the repository and current tool versions. Use the repository's current guidance for those details.

## Next actions

Where a lesson applies, follow its public evidence link for the current procedure. If work changes the lesson, update the public source and its evidence before refreshing this checkpoint.

## Scope, trust, and refresh

The source ledger links every lesson to its public source in the legion repository. The checkpoint is shared guidance. Use the evidence revision and source hashes to check provenance. Refresh from reviewed public lesson files, preserve their IDs, and seal and verify the new bundle.
