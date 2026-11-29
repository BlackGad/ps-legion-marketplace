# Reuse proven ways to handle platform details

**ID** `lb-reuse-platform-code`

**When it applies:** A task needs code for paths, process handling, argument parsing, or retries.

**Action:** Check the standard library and the repository's existing helpers first. If neither covers the needed behavior, explain the gap and test the platform behavior that callers depend on.

**Reason:** Proven code already handles many edge cases, and a boundary test makes any new platform code easier to trust.

**Public evidence:** [Review brief](../../../plugins/legion/skills/legion-overseer/references/prompts/review.md)
