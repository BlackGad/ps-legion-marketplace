# Match checks to the stage of work

**ID** `lb-size-checks`

**When it applies:** Several task changes will be combined before the next merge, release, or milestone decision.

**Action:** Run the repository's required task checks as each change lands. Group independent changes for review and run the broader checks on the combined version at the planned decision point. Investigate intermittent failures and rerun the checks affected by the fix.

**Reason:** Early checks catch errors before later work relies on them. Broader checks see the interactions that matter for acceptance.

**Public evidence:** [Milestone flow](../../../plugins/legion/skills/legion-overseer/references/milestone-flow.md) and [Independent reviews](../../../plugins/legion/skills/legion-overseer/references/reviews.md)
