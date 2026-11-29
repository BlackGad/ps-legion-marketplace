# Test tool integrations from the owner's side

**ID** `lb-test-tool-boundaries`

**When it applies:** A change affects a command, tool configuration, or install and uninstall behavior.

**Action:** In automated boundary tests, replace external tools with fakes and point configuration variables at temporary homes. Assert the visible output and file changes. Where the repository has an integration check, also exercise the real tool from an isolated home. Turn reproducible faults into focused tests.

**Reason:** Fakes make failures repeatable and protect real settings. An isolated real-tool check can reveal startup and configuration behavior the fakes miss.

**Public evidence:** [Member test safeguards](../../../plugins/legion/skills/legion-member/references/task.md#machine-and-folder-safeguards), [Review brief](../../../plugins/legion/skills/legion-overseer/references/prompts/review.md), and [Playground guide](../../../tests/playground/README.md)
