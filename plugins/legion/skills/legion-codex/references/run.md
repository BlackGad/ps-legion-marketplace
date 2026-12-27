# Run Codex CLI

Follow the [dispatch checklist](../../legion-overseer/references/task-loop.md#dispatch-checklist) for routing, model tiers and Foundry selection. Use the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route) for the Judge, read-only reviews and reviewer follow-ups. Follow [settle and close](../../legion-overseer/references/task-loop.md#settle-and-close) when the run ends. For a build in a folder Legion created, use the earlier dispatch ID and omit the worktree on resume.

## Local providers and reasoning effort

For the reported local Codex and vLLM setup using the `nemotron` parser, the worker's active Codex configuration needs both `model_reasoning_effort` set to the intended effort supported by the model and `model_supports_reasoning_summaries = true`. Without the pair, Codex sends no reasoning effort in this setup and the parser skips thinking. Both settings belong to the worker's Codex configuration. The launch model name selects the model, and the overseer's configuration applies to its own session.

## Member runs

Legion disables its MCP server for Codex members on fresh and resumed runs.

The owner can choose Limited for local Codex members on the Options page. The next start uses the chosen mode, including on resume. Codex keeps Git metadata read-only. With Limited, Legion makes the unsigned build commit. If the check before the member starts reports that the limits could not start, relay the reason and let the owner choose whether to use Full access. Real Limited runs have been tried on Windows and Linux. macOS has yet to be tried.

Legion saves no quota from a run. At exit, the Codex skill checks the final nonempty stderr line for a terminal quota error or an unavailable-model error. Legion can report a quota hit without a session ID. A clock-only reset uses the next occurrence in the member process's time zone when it can be resolved. If the reported model is unsupported on a ChatGPT account, Legion suggests choosing another. Follow the [limit procedure](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) for quota and any replacement model.

## Interactive launch

Use the [launcher guide](../../legion-personalisation/SKILL.md#use-the-owners-settings) to open a Guardian session and follow [takeover](../../legion-overseer/SKILL.md#take-over-and-advance) from that conversation. Approve the Legion hooks in Codex with `/hooks` so Legion can record the thread. Legion keeps the first ID reported by `startup` because both `/new` and a Codex client started inside the session can report that source. A matching event with a distinct source, such as `clear` or `resume`, can update it. To have Legion track a fresh conversation, start it with `legion --account <id>`.

When the recorded thread still has a transcript in the account, the launcher uses `codex resume <id>`. A session without a recorded thread starts fresh on the next bare launch and has no thread for message pointers.

Legion cannot name a Codex overseer session at launch. Say so and offer to reopen one.

Follow the naming request for current support. [openai/codex#46804](https://github.com/openai/codex/issues/46804)

## Keep the session responsive

Once the session hook records the active thread, a pointer can prompt you to read owner messages with `channel` or letters with `inbox`. Check both when connected to a channel. [Owner communication](../../legion-personalisation/SKILL.md#owner-communication) · [Telegram guidance](../../legion-telegram/SKILL.md)

Codex gets no completion notice. Use `legion wait <id> --timeout <seconds>` for dispatches in the overseer's bounded foreground cycle.
