---
name: legion-telegram
description: Use when the owner wants to connect a Telegram bot in Legion or when a Guardian is writing to a Telegram topic.
---

# Telegram with Legion

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, stop before changing a channel or using Guardian tools. Report through the overseer.

Only the owner enters the bot token and approves the pairing. Keep the token out of chat, files and reports.

## Connect a bot

1. Ask the owner to open **Channels** on Legion's start page, then choose **Connect a channel** and **Telegram**.
2. The owner makes a bot with @BotFather, or chooses one they control. Follow [before pairing](references/connect.md) before the owner enters its token in Legion's hidden prompt. If the official Telegram plugin is enabled in any Claude Code account that can read this bot, disable it there before opening that account.
3. The owner sends the code from a private chat with the displayed bot. They confirm the person and chat on Legion's page. They choose the purpose of each topic, such as **Talk with a Guardian**.
4. Check the connection and use **Send a test message** on the channel page. If pairing fails or another reader uses the bot, have the owner resolve the reason on the page before continuing.

## Write for Telegram

Take new owner letters in Inbox before other work. Answer a letter with `inbox_write` and `action: answer`. Send news with `tell_topics` through the [Guardian's topic flow](../legion-overseer/SKILL.md#take-over-and-advance) in plain text for all destinations. Use the [writing guide](references/formats.md) for formatting, files and reactions, and check the delivery result before repeating a message.
