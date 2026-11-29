# Test upgrades from the published version

**ID** `lb-test-upgrades`

**When it applies:** A change affects installation, update, or startup after an update.

**Action:** Start with the latest published version in an isolated setup and exercise its supported update path into the candidate build. Check the first result, the installed versions, and whether the existing settings and registrations still work. Keep manifest versions in agreement when simulating a new release.

**Reason:** The installed version starts the transition. A clean install cannot show whether that older code can complete the update or hand control to the new version.

**Public evidence:** [Installer and update reference](../../reference.md) and [Install and update playground](../../../tests/playground/intents/install-update.md)
