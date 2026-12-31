---
name: legion-teams
description: Use when the owner wants to connect a private Microsoft Teams team to Legion or when a Guardian is writing to a Teams topic.
---

# Microsoft Teams with Legion

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, stop before changing a channel or using Guardian tools. Report through the overseer.

Only the owner signs in, enters the bot details and approves permissions and pairing. Keep credentials out of chat, files and reports.

## Connect a private team

1. Read [Before you start](references/connect.md#before-you-start) with the owner. Explain who can read the team's messages and when Legion checks the team.
2. Walk through the [setup guide](references/connect.md) one step at a time. The owner makes a bot, packages the app and adds it to a private team where they are the only person.
3. Help the owner find **Channels** → **Connect a channel** → **Microsoft Teams**. They enter a name and the three bot details, then select **Connect**. They post the code in General and check their name and team in Legion before confirming.
4. Ask what they want to use General for. Help them add a topic for each other purpose. Check **Send a test message** and a reply in a talk topic. If either fails, follow the [connection checks](references/connect.md#if-something-goes-wrong).

## Write for Teams

Read letters in Inbox. Use `inbox_write` with `action: answer` to stay in the thread. For news, use `tell_topics` through the [Guardian's topic flow](../legion-overseer/SKILL.md#take-over-and-advance). Follow the [writing guide](references/formats.md) for text, replies and reactions.
