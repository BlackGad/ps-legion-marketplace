# Test the supported update path

**ID** `lb-test-upgrades`

**When it applies:** A change affects installation, update, or startup after an update.

**Action:** Install legion in an isolated setup, then run the supported update path with `legion update`. Check the update result, installed versions, and whether existing settings and registrations still work.

**Reason:** Updating an existing installation shows what happens to the installed tools and the setup already in use.

**Public evidence:** [Installer and update reference](../../reference.md) and [Install and update playground](../../../tests/playground/intents/install-update.md)
