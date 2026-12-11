# Remember a durable choice

Only the overseer that holds the repository lease saves. A member reports the owner's words and the scope it proposes, and does not write.

Save with the plugin's `remember` MCP tool: `remember(text, scope, repo?)`. When the tool is unavailable, run the same writer from the repository:

```text
legion remember "<owner's words>" --scope repo|global|knowledge [--repo <repo>] --json
```

| Scope | Lands in | Use for |
| --- | --- | --- |
| `repo` (default) | `.legion/configuration/workflow.md`, "Repository choices" | Routing, models and workflow choices for this repository |
| `global` | the owner's `notes.md`, "Working preferences and lessons" | Personal choices that apply in every repository |
| `knowledge` | the lesson-candidates list the takeover brief shows | A lesson that might help any project; the next Reflect proposes it |

- Besides the owner's words, the overseer may save a machine fact it verified (a probe or a failed run) in `repo` scope, as a dated observation with its source, for example `Observed 2026-12-11 (probe): worker <x> has no GPU`. Keep it apart from owner rules; it never overrides one.
- One line in the owner's words, saved as `- YYYY-MM-DD — <text>`. The same text twice returns `skipped`; the first date stays.
- The result says `saved` or `skipped`, the scope and the file. Report that to the owner in plain words.
- A refusal (not the lease holder, a member session, a stale lease) stops the save. Fix the lease as [takeover.md](../../legion-overseer/references/takeover.md#lease-checks) says, then repeat. Use `remember` to save entries and follow [Reflect](../../legion-overseer/references/milestone-flow.md#reflect) to remove handled candidates.
- Nothing reaches the knowledge hub from `knowledge` without the owner's yes at Reflect.
- Tone, persona and message format stay in the Guardian's `profile.md`, not here. Handoff state stays in the handoff.
