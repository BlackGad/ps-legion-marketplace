# Run Codex CLI

Follow the [dispatch checklist](../../legion-overseer/references/task-loop.md#dispatch-checklist) for routing, model tiers and Foundry selection. Use the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route) for the Judge, read-only reviews and reviewer follow-ups. Follow [settle and close](../../legion-overseer/references/task-loop.md#settle-and-close) when the run ends.

## Local providers and reasoning effort

For the reported local Codex and vLLM setup using the `nemotron` parser, the worker's active Codex configuration needs both `model_reasoning_effort` set to the intended effort supported by the model and `model_supports_reasoning_summaries = true`. Without the pair, Codex sends no reasoning effort in this setup and the parser skips thinking. Both settings belong to the worker's Codex configuration. The launch model name selects the model, and the overseer's configuration applies to its own session.

## Member runs

Legion disables its MCP server for Codex members on fresh and resumed runs.

Legion saves no quota from a run. At exit, the Codex skill checks the final nonempty stderr line for a terminal quota error or an unavailable-model error. Legion can report a quota hit without a session ID. A clock-only reset uses the next occurrence in the member process's time zone when it can be resolved. If the reported model is unsupported on a ChatGPT account, Legion suggests choosing another. Follow the [limit procedure](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) for quota and any replacement model.

## Interactive launch

Use the [launcher guide](../../legion-personalisation/SKILL.md#use-the-owners-settings) to open a Guardian session and follow [takeover](../../legion-overseer/SKILL.md#take-over-and-advance) from that conversation. Once the owner approves the Legion hooks in Codex with `/hooks`, the first `SessionStart` event with a `session_id` records the thread for that launch. At exit Legion saves it for that repository and Guardian if the history still points to the launch. With a valid saved ID, the launcher uses `codex resume <id>`. Otherwise it starts a fresh conversation. Without hook approval, the launch leaves no thread ID for the next bare launch or for message pointers.

The Codex skill's `plan.py` declares interactive launch modes and carries the launch ID and Legion home to shell commands and the Legion MCP server, including shells that run through a shared app server. Conversations sharing a launch read the same launch context.

Legion cannot name a Codex overseer session at launch. Say so and offer to reopen one.

For Legion maintainers: follow [openai/codex#46804](https://github.com/openai/codex/issues/46804) for the request. Once Codex ships `--name` and accepts the name as a separate argument on launch, add this line to the skill's `tool.json` in the repository. Leave an installed copy as it is:

```json
  "overseerNameArgs": {"arguments": ["--name", "{name}"]},
```

## Keep the session responsive

Once the session hook records the active thread, a pointer can prompt you to read owner messages with `channel` or Guardian messages with `inbox`. Check both when connected to a channel. [Owner communication](../../legion-personalisation/SKILL.md#owner-communication) · [Telegram guidance](../../legion-telegram/SKILL.md)

Codex gets no completion notice. Use `legion wait <id> --timeout <seconds>` for dispatches in the overseer's bounded foreground cycle.
