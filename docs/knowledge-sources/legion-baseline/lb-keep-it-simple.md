# Keep it simple

**ID** `lb-keep-it-simple`

**When it applies:** You are designing, implementing, or simplifying a change.

**Action:** Choose the simplest solution that meets the actual requirements. Write for the next person who has to read the code. Use plain control flow, clear names, and explicit behavior that is easy to follow. Give each responsibility a clear home and remove duplication. Add an abstraction only when it solves a real problem. Prefer deleting or simplifying code to adding mechanisms. Keep the change within the task's scope and preserve correctness and meaningful test coverage.

**Reason:** A solution with fewer concepts and less indirection takes less effort to understand and maintain.

The legion knowledge baseline carries the full [Milestone finalisation method](methods/milestone-finalisation.md). The run prompts in the [milestone flow](../../../plugins/legion/skills/legion-overseer/references/milestone-flow.md) carry what each run needs.

**Public evidence:** [Member task flow](../../../plugins/legion/skills/legion-member/SKILL.md#task-flow)
