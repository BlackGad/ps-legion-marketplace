# Independent reviews

The Judge in [milestone-flow.md](milestone-flow.md) is the milestone end review. Use the same frozen review route for the Judge and every read-only review.

Start each review as a fresh dispatch with the [dispatch checklist](task-loop.md#dispatch-checklist), which leads to [default routing](task-loop.md#default-routing) for reviewer selection. Use an installed review skill for the review method when present. Legion owns dispatch and synthesis.

## Frozen review route

Use [artifact reads](artifacts.md#before-deciding) before writing a review brief about a work item.

1. Give the reviewer a fixed snapshot so its evidence applies to the reviewed commit and the working branch stays untouched. For a fresh review, put the brief and report under the repository's `.legion/temp/` and let Legion create the checkout. When you prepare a worktree for local checks or a later resume, create it with `git worktree add --detach <review-path> <review-commit>` under `.legion/temp/`. Before dispatch, prepare its configuration and scripts using [lanes.md](lanes.md), including the Private copies (for the overseer's own gate runs, not for the reviewer), and verify it is clean.
2. Follow the [dispatch checklist](task-loop.md#dispatch-checklist) and the [write-ahead handoff](takeover.md#record-a-dispatch-before-calling). Include the reviewed `commit`, `kind` (for example `check`), the plain `task` title and the checklist's `intent` in the `dispatch` tool's `request` object. Use the intent to describe what the review will verify. Before staging, fill `{REVIEW_CHECKS}` with the actual targeted, read-only tracked commands the reviewer may run, or “Report only” when no checks are allowed. An explicit report-only instruction takes precedence. Name `{FULL_SUITE_OWNER}` using [Check ownership](task-loop.md#check-ownership). Give the reviewer a frozen checkout and the staged report destination. Every reviewer gets a private checkout containing only the reviewed commit. When comparison is required, supply the scoped base-to-reviewed diff and any needed base evidence through [dispatch attachments](task-loop.md#dispatch-attachments). Name the attachments under **Review inputs**. A base hash alone does not supply history. A review on a named container account uses the host checkout's approved base. Follow [custom image qualification](./contained.md#qualify-a-custom-image) after the owner approves a source change. Wait and collect the report and any fallback as [task-loop](task-loop.md#dispatch) says.
3. After each run, apply the [frozen checkout checks](#frozen-checkout-checks) and reject a result from a changed checkout. Then follow [settle and close](task-loop.md#settle-and-close). Legion removes its own checkout if it is still clean and unchanged, and gives its path if inspection is needed.

### Frozen checkout checks

Reject the result at once if `legion wait` records `checkout: changed`, report and fallback included, even when the checkout looks restored. For a supplied worktree, also verify that `git status --porcelain` is empty and `git rev-parse HEAD` still returns the reviewed commit. Discard the result if either check fails.

For a required check the reviewer was unable or unauthorized to run, record the gap and have the designated gate owner run it on a verified checkout of the same commit. Record a missing or unindexed required gate as blocked.

## Ad hoc and task reviews

Send the same [prompts/review.md](prompts/review.md) brief to each reviewer, with repo rules, base, review commit and any available spec, plan and rulings. Use [dispatch attachments](task-loop.md#dispatch-attachments) for inputs the reviewer needs from `LEGION_INBOX`, and a [host-facts dump](task-loop.md#host-facts-dump) for any host record the review checks. Mark those inputs as attached in the brief. The staged brief lists their basenames and gives the inbox location. Keep reports separate so each reviewer works independently. Use one independent verifier per report with [prompts/verify.md](prompts/verify.md). Attach that reviewer’s report and give its basename separately from the evidence needed to check it. Confirm or refute each finding against file:line evidence. Record refutations and reasons in milestone history.

Keep review volume low, in this order: batched reviews at stop points first (one review over a group's combined diff); a second round only if the first finds many issues; never re-review an approved diff. Verify a member's claim about existing tests on the base commit, not on the member's branch.

**Repository layout**

- Check that new files live with their peers so people can find them, the root holds only repository-wide files so they stand out, and the tree has no backups or superseded copies so there is one authoritative copy (Repository Topology).
- Check that the author traced and updated callers of moved or deleted files so working paths survive, and limited restructuring to what the task needs so the change stays easy to review (Repository Topology).

**Documentation**

- So readers can trust a change, check that each doc describing the changed behavior was updated in the same change (Documentation Stratification).
- So the diff stays small and every doc stays exact, read the word-level doc diff against the base when accepting the result. Send back repeated facts, unrelated rewording and unrequested changes of meaning with the other findings (Documentation Stratification).

**Skill changes**

- For a change to skills: can each job be done from its path, with each rule in one home?

Merge confirmed findings by underlying rule and owner type. Rank agreement between independent reviewers first, then severity. Report at most one screen to the owner. Ask for the fix round before dispatching [prompts/fix.md](prompts/fix.md). Put the approved findings in that brief or name their attachment.
