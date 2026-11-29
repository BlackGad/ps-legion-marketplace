# Check a member's state before restarting it

**ID** `lb-recover-member`

**When it applies:** A member's watch ends without a result, or a running member may need new guidance.

**Action:** Check whether the recorded member process is still live. Read its report or recent task output before intervening. Keep watching a live member that is making progress. For an ended run, use the report and checkout state to decide what remains.

**Reason:** Losing a watch can leave the worker active. A duplicate run could edit the same files, and an interruption can discard work that is nearly finished.

**Public evidence:** [Pending results](../../../plugins/legion/skills/legion-overseer/references/pending-results.md) and [Codex run guide](../../../plugins/legion/skills/legion-codex/references/run.md#keep-the-session-responsive)
