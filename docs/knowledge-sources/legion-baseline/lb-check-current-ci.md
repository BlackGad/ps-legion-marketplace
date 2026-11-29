# Confirm the checks on the current commit

**ID** `lb-check-current-ci`

**When it applies:** The branch head changes, or a pull request action starts a new CI run.

**Action:** Identify the required runs for the current head commit and follow them to completion before reporting the branch green. Investigate a failure and follow the replacement run through its result.

**Reason:** A passing run for an earlier commit or event leaves the current change unchecked.

**Public evidence:** [Pending results](../../../plugins/legion/skills/legion-overseer/references/pending-results.md) and [Pull request readiness](../../../plugins/legion/skills/legion-overseer/references/forge.md#ready)
