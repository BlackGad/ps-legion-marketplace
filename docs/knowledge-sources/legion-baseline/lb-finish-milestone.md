# Review the whole milestone before closing it

**ID** `lb-finish-milestone`

**When it applies:** The milestone's tasks and checks are complete, including the playground when the repository has one.

**Objective** Grow what the system can do without a matching increase in architectural complexity, implementation surface, or the effort it takes people to understand it. Put KISS and human readability first. Preserve correctness, intended behavior, contracts, and approved requirements.

**Four stages**

- **Inquisition.** Should it exist? Use what implementation taught you to question requirements, assumptions, and mechanisms while identifying what must be preserved.
- **Synthesis.** What is the simplest coherent way for it to exist? Reconsider the whole architecture, including responsibilities, state, and how the parts work together.
- **Purification.** What can be removed or simplified without losing value? Remove excess across the project and bring the remaining artifacts into agreement with the approved intent.
- **Judgment.** Is the resulting system worthy of acceptance? Independently check behavior, contracts, regressions, simplicity, and consistency before deciding.

**Three runs**

1. **Rethink.** Use a strong or owner-approved frontier model for one read-only run. Do Inquisition, then Synthesis. Produce one decision list and bring proposed changes to product scope or behavioral contracts to the owner.
2. **Simplify.** Use a working-tier model. Apply the settled decisions, then run Purification in full, including docs, skills, and instructions. Preserve meaningful test coverage.
3. **Judge.** Use fresh context and a different provider from the builder. Run Judgment in full as a read-only acceptance check. Return each finding once to the stage that owns it and repeat only the affected checks unless the fixes invalidate the wider assessment.

Evaluate every stage. Any stage can conclude that no change is needed. Each change needs a purpose beyond showing that a stage ran. Use `git diff --stat` to track changes in production lines, test lines, and modules. Treat the counts as indicators alongside correctness, readability, and meaningful coverage.

**Reason:** Working one task at a time reveals what the system needs. Revisiting the result as a whole lets you use that knowledge to simplify it before acceptance.

This lesson summarises the shipped method. Follow the full method and its run prompts at milestone close.

**Public evidence:** [Finalisation](../../../plugins/legion/skills/legion-overseer/references/finalisation.md), [Milestone flow](../../../plugins/legion/skills/legion-overseer/references/milestone-flow.md), [Rethink](../../../plugins/legion/skills/legion-overseer/references/prompts/rethink.md), [Simplify](../../../plugins/legion/skills/legion-overseer/references/prompts/simplify.md), [Judge](../../../plugins/legion/skills/legion-overseer/references/prompts/judge.md), and [Model tiers](../../../plugins/legion/skills/legion-overseer/references/task-loop.md#model-tiers)
