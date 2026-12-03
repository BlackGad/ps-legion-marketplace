---
name: legion-telegram
description: Use when the owner wants to talk using Telegram or add a Telegram destination.
---

# Telegram

Read the [owner's notes](../legion-personalisation/references/fields.md) first. Reuse known answers.

Follow [sending](references/send.md) for every owner-facing Telegram update, including receipts, progress, decisions, completions, handoffs and spontaneous updates.

For Telegram audio files, follow [audio in and out](references/send.md#audio-in-and-out). For transcription or spoken replies, use [legion-voice](../legion-voice/SKILL.md).

Choose supported accounts. Check what is already ready. Preview missing work and wait for yes. Follow [installation](references/install.md).

Guide the owner through [connection](references/connect.md). The owner handles secrets and pairing alone. Never request or inspect credentials.

Each Guardian can own one Telegram channel. To set up its bot, tell the owner in plain words:

1. Ask BotFather for a new bot (`/newbot`) and copy its token.
2. Set up the bot in the folder for that channel.
3. In that session, the owner runs `/telegram:configure`, pastes the token, then pairs with `/telegram:access`.
4. Save the verified destination for the Guardian. Its overseer session can then connect the bot.

Launch details are in [bot folder](references/bot-folder.md). Foundry sessions are console-only.

Once a destination is connected, when the owner asks, and when a new chat is allowed, set the bot's command menu and tell the owner the one result line. The plugin answers `/start`, `/help` and `/status` itself.

Check the tool’s readiness and verify the destination before saving it for the Guardian. Keep unfinished work in the notes. Do not claim a failed connection is ready.

Agree on a short test. Send the text and bundled image using [sending](references/send.md). Ask the owner to confirm both arrived.

Offer to continue oversight as the Guardian on a supported account. Name it before a relaunch. A session can oversee without a channel.
