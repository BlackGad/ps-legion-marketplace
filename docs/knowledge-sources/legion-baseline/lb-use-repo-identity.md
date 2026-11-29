# Use the repository's Git identity

**ID** `lb-use-repo-identity`

**When it applies:** A member is committing a task, or the overseer is preparing to push member commits.

**Action:** Commit with the repository's effective Git identity and omit agent attribution. Before pushing, check the commits against the expected base and the repository's push rules.

**Reason:** Agent accounts can have different defaults. The check catches an unexpected author or attribution before the commits leave the machine.

**Public evidence:** [Member commit safeguards](../../../plugins/legion/skills/legion-member/references/task.md#machine-and-folder-safeguards) and [Reference guide](../../reference.md)
