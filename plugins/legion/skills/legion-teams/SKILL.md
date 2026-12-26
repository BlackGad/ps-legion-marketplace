---
name: legion-teams
description: Use when the owner wants to send Legion messages to a private Microsoft Teams team.
---

# Microsoft Teams with Legion

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, stop before changing a channel or using Guardian tools. Report through the overseer.

Only the owner enters the bot details and approves pairing. Use a private team with the owner as its only member. Each topic has a channel. Sending is available, but incoming messages do not yet reach Legion.
