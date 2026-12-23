---
name: legion-teams
description: Use when setting up, pairing, repairing or checking a Teams channel, or when a local Claude or Codex Guardian replies in Teams.
---

# Teams

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, follow the [member contract](../legion-member/SKILL.md) and stop before using Teams.

When the hook names a **connected Teams channel**, follow [owner communication](../legion-personalisation/SKILL.md#owner-communication) and the [Claude](references/tools/claude.md) or [Codex](references/tools/codex.md) guide. Acknowledge messages promptly and [reply in the verified chat](references/send.md). Report unconfirmed delivery in the console.

For **first setup**, show the owner the [optional installation](references/install.md) and get their yes before applying it. Help them prepare their Teams app and coding account. Only the owner signs in, obtains consent and handles the bot secret.

For **pairing**, ask the owner to stop the Guardian, pair in their terminal and confirm the chat. Check readiness before reopening the Guardian. Follow the [connection guide](references/connect.md) for pairing, repairs, secret rotation or removal.
