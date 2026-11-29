# Consult the knowledge hub

For tool operations, read `skills/legion-<agent.tool>/SKILL.md` using the selected account's `agent.tool`. Stop if missing. Read the repository workflow for its neutral label. Use the hub in `~/.config/llm-wiki/config.json` (`hub_path`, then legacy `resolved_path`), or `~/.legion/knowledge` when no pointer is saved.

1. Read the owner's notes at `~/.legion/configuration/notes.md`, then pick matching titles from the owner's topics in the session-start list. Open the hub's `_index.md` when the list says "more in" or nothing matches. Search within the relevant topics for the symptom and related terms, using `rg` when available.
2. For gaps, search `<hub>/topics/legion-baseline/` if it has a completed import marker (see [baseline.md](baseline.md)). Skip `topics/.archive/`. If an owner's lesson conflicts with the baseline, follow the owner's lesson within its scope. Cite both exact paths and tell the owner in one line which lesson applies.
3. Open the source and verify its context and date if present. Cite its exact path and explain how it applies. If evidence is weak or no source matches, say so and continue ordinary investigation.

Scope any installed wiki query to the topic being consulted so results follow the same order. Direct Markdown reading works in every supported CLI. In Codex or Copilot without the wiki plugin, follow [no-plugin.md](no-plugin.md).

When planning, the overseer reads only the Method index in the imported `project-knowledge.md` to choose methods. Open a full method only when the task falls within its scope. Turn what applies into concrete instructions in the member's prompt. Members never open methods. The baked skill rules apply even without knowledge.
