# Local Antigravity members

Use the [dispatch checklist](../../legion-overseer/references/task-loop.md#dispatch-checklist) and the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route). Choose a [registered account](accounts.md) and omit `resume`. If the owner chose a model, pass its CLI name, for example `gemini-4-neon-low`.

- For Limited tasks, assign command-based checks to another member. Legion commits Limited builds.
- Full access gives the member the owner's rights, unless an organisation's administrator forces the sandbox: then it reaches only the run folder and other actions are refused. Check that the login has no unwanted plugins or MCP servers before dispatch.

Expect silence until the run ends. [Settle and close](../../legion-overseer/references/task-loop.md#settle-and-close) the dispatch. After every run, also a successful one, inspect the changes and report for refusals and check the saved stdout for `denied_actions`. If the run fails for a missing or empty report, check stderr for the permission. Review any saved Git bundle before recovering changes. On exit 1, check connectivity as well as the model name if the CLI blames the model. Tell the owner what could not be done. Follow the [limit procedure](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when capacity runs out.
