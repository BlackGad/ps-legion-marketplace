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

Each repository's overseer has its own bot. For a second bot, tell the owner in plain words:

1. Ask BotFather for a new bot (`/newbot`) and copy its token.
2. Legion starts that repository's overseer with its own bot folder.
3. In that session, the owner runs `/telegram:configure`, pastes the token, then pairs with `/telegram:access`.
4. From then on that overseer starts its own bot.

Launch details are in [bot folder](references/bot-folder.md). One session uses one Telegram channel, and accounts on third-party providers (Foundry) cannot use channels.

Once a destination is connected, when the owner asks, and when a new chat is allowed, set the bot's command menu and tell the owner the one result line. The plugin answers `/start`, `/help` and `/status` itself.

Check each account and destination. Record only verified bindings. Keep unfinished work in the notes. Do not claim a failed connection is ready.

Agree on a short test. Send the text and bundled image using [sending](references/send.md). Ask the owner to confirm both arrived.

Offer to continue oversight in the chosen account. Name it before a relaunch. A session can oversee without a channel.
