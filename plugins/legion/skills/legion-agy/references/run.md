# Local Antigravity members

Use the [dispatch checklist](../../legion-overseer/references/task-loop.md#dispatch-checklist) and the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route). Choose a [registered account](accounts.md) and a fresh dispatch. Omit `resume`. If the owner chose a model, pass its CLI name, for example `gemini-4-neon-low`.

Legion starts `agy -p` in the private checkout with closed input, `--add-dir` for the run, `--output-format json` and `--no-server`. The prompt names the staged brief and the two packaged skill files. The member reads repository rules and writes `../out/report.md`. There is no fallback from the JSON response.

- **Full access** uses `--dangerously-skip-permissions`. Nobody is present to approve prompts.
- **Limited** grants reads of the run, packaged skills and extra readable folders and file writes in the supplied writable folders. It denies commands, MCP and URL tools. Ask another member to run checks. Legion commits Limited build changes.
- Both modes set `useG1Credits` to false in `--settings` and request no self-update with `AGY_CLI_DISABLE_AUTO_UPDATE=true`. Keep Legion MCP and plugins out of the fixed login. The launch has no verified switch to disable independently configured integrations.

[Settle and close](../../legion-overseer/references/task-loop.md#settle-and-close) the dispatch. Inspect the written report and changes. A denied action can still produce exit 0, `SUCCESS` and empty stderr. Tell the owner what could not be done. Follow the [limit procedure](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when capacity runs out.
