# Consult the knowledge hub

For tool operations, read `skills/legion-<agent.tool>/SKILL.md` using the selected account's `agent.tool`. Stop if missing. Read the repository workflow for its neutral label. Use the hub in `~/.config/llm-wiki/config.json` (`hub_path`, then legacy `resolved_path`), or `~/.legion/knowledge` when no pointer is saved.

1. Read the owner's notes at `~/.legion/configuration/notes.md`, then pick matching titles from the owner's topics in the session-start list. Open the hub's `_index.md` when the list says "more in" or nothing matches. Search within the relevant topics for the symptom and related terms, using `rg` when available.
2. For gaps, search `<hub>/topics/legion-baseline/` if it has a completed import marker (see [baseline.md](baseline.md)). Skip `topics/.archive/`. An owner lesson takes precedence wherever its stated scope applies.
3. Open the source and verify its context and date if present. Cite its exact path and explain how it applies. If evidence is weak or no source matches, say so and continue ordinary investigation.

Scope any installed wiki query to the topic being consulted so results follow the same order. Direct Markdown reading works in every supported CLI. In Codex or Copilot without the wiki plugin, follow [no-plugin.md](no-plugin.md).
