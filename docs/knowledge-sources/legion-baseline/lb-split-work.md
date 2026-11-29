# Split independent work into lanes

**ID** `lb-split-work`

**When it applies:** Several tasks could run at the same time.

**Action:** Give each independent task its own worktree and list the files or behavior it owns. Run tasks in order when they change the same files or depend on each other's results. Share the test worker budget across lanes that run large suites.

**Reason:** Clear ownership limits conflicts, and a shared test budget keeps parallel work from overwhelming the machine.

**Public evidence:** [Parallel lanes](../../../plugins/legion/skills/legion-overseer/references/lanes.md)
