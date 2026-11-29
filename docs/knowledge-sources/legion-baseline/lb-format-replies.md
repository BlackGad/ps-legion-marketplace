# Pass the selected channel format explicitly

**ID** `lb-format-replies`

**When it applies:** The overseer is sending a Telegram update.

**Action:** Use the format in the owner's notes, or the Telegram guide's default if the notes leave it open. Pass the format with each send and escape the message for that format.

**Reason:** Choosing the format explicitly keeps the message readable even when the tool has a different default.

**Public evidence:** [Telegram formats](../../../plugins/legion/skills/legion-telegram/references/formats.md) and [Sending messages](../../../plugins/legion/skills/legion-telegram/references/send.md)
