# Run Codex CLI

Use [legion-overseer](../../legion-overseer/SKILL.md) for model tiers and Foundry deployment selection before passing `model` to `dispatch`.

## Local providers and reasoning effort

For the reported local Codex and vLLM setup using the `nemotron` parser, the worker's active Codex configuration needs both `model_reasoning_effort` set to the intended effort supported by the model and `model_supports_reasoning_summaries = true`. Without the pair, Codex sends no reasoning effort in this setup and the parser skips thinking. Both settings belong to the worker's Codex configuration. The launch model name selects the model, and the overseer's configuration applies to its own session.

## Member runs

Legion applies the plan and member environment to the dispatched process. Use [legion-overseer](../../legion-overseer/SKILL.md) for the dispatch request and collection, and [legion-member](../../legion-member/SKILL.md#host-safety) for host rights by placement. Stop if the selected placement cannot apply the required unsandboxed CLI profile. Do not substitute a sandbox or provision tools. Set `request.resume` to the settled dispatch ID on the same account and worktree. If the report is missing, `legion wait <id>` names the fallback.

Legion saves no quota from a run. At exit, the Codex skill checks the final nonempty stderr line for a terminal quota error or an unavailable-model error. Legion can report a quota hit without a session ID. A clock-only reset uses the next occurrence in the member process's time zone when it can be resolved. If the reported model is unsupported on a ChatGPT account, Legion suggests choosing another. Use [legion-overseer](../../legion-overseer/SKILL.md) for account limit handling and any replacement model.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and use [legion-overseer](../../legion-overseer/SKILL.md) for the frozen review.

## Interactive launch

Use [legion-personalisation](../../legion-personalisation/SKILL.md) for the launcher. At exit Legion records the exact thread ID if the lease still belongs to that launch. A saved launch can reopen that thread when the recorded ID is valid. With no valid saved thread ID, the launcher starts a fresh conversation.

The Codex skill's `plan.py` declares interactive launch modes and the settings that carry the launch ID and Legion home to both shell commands and the Legion MCP server.

The lease checks `CODEX_THREAD_ID` for shell commands, `_meta.threadId` for MCP dispatch, close, takeover and memory calls, and `session_id` for hook events. Strategy writes use `_meta.threadId` when supplied, then the server's `CODEX_THREAD_ID`. With neither, the launch ID is sufficient for a strategy write.

Codex CLI has no launch option to name an overseer session. Follow the [Codex feature request](https://github.com/openai/codex/issues/46804).
When Codex ships the option, add this entry to [tool.json](../tool.json) and adjust the arguments and resume setting to match the CLI.
`"overseerNameArgs": {"arguments": ["--name", "{name}"], "onResume": true},`

## Keep the session responsive

A queued inbox pointer can arrive in the active thread. Follow [legion-overseer](../../legion-overseer/SKILL.md) for inbox handling.

Codex gets no completion notice. Use `legion wait <id> --timeout <seconds>` for dispatches in the overseer's bounded foreground cycle.

## Taking the overseer lease

Open the repository with `legion`, then follow [legion-overseer](../../legion-overseer/SKILL.md) for takeover. Legion checks the launch and conversation together, including when shell commands run through a shared app server. If two Codex conversations share a launch, explicitly taking the lease moves it to the calling conversation. Release and dismiss require the conversation that currently owns it.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Codex member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, run, model, resume}` on stdin (absolute paths) and the supplied worktree or repository as working folder. It reads `{args, stdin, fallback}` and, on resume, `session` with the recorded UUID. It uses the standard library only, never starts the tool and never sees credentials. Bad input exits nonzero with one stderr line.
