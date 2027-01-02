# Local Antigravity members

Use the [dispatch checklist](../../legion-overseer/references/task-loop.md#dispatch-checklist) and the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route). Choose a [registered account](accounts.md). To continue a settled task, pass its dispatch ID as `resume` with the same account and worktree. If its conversation is missing, start a fresh dispatch with a new ID and omit `resume`. If the owner chose a model, pass its CLI name, for example `gemini-4-neon-low`.

- For Limited tasks, assign command-based checks to another member. Legion commits Limited builds.
- Full access gives the member the owner's rights where the organisation's rules permit. It declares read access to the packaged skill folders. Check the account folder's plugins and MCP servers before dispatch.

Watch progress, then [settle and close](../../legion-overseer/references/task-loop.md#settle-and-close) the dispatch. Read the result notice and report for refusals. The notice uses the last 8 MB of output, so an earlier event can be missing. If the run fails for a missing or empty report, check stderr for the permission. Review any saved Git bundle before recovering changes. On exit 1, check connectivity as well as the model name if the CLI blames the model. Tell the owner what could not be done. Follow the [limit procedure](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when capacity runs out.
