---
name: legion-telegram
description: Use when the owner wants to talk using Telegram, add a Telegram destination, or the session hook announces channel pairing.
---

# Telegram

Read the [owner's notes](../legion-personalisation/references/fields.md) first. Reuse known answers.

Follow [sending](references/send.md) for every owner-facing Telegram update, including receipts, progress, decisions, completions, handoffs and spontaneous updates.

For Telegram audio files, follow [audio in and out](references/send.md#audio-in-and-out). For transcription or spoken replies, use [legion-voice](../legion-voice/SKILL.md).

Choose supported accounts. Check what is already ready. Preview missing work and wait for yes. Follow [installation](references/install.md).

Guide the owner through [connection](references/connect.md). The owner enters the token and approves access privately. Never request or inspect credentials.

Each Guardian can own one Telegram channel. Before the owner closes the Guardian's session, explain the sequence in plain words using the launcher steps in the channel descriptor and the pairing command in the connection reference. In the pairing session, save the verified destination from the owner's incoming message and set the menu. Ask the owner to close the pairing session and launch again with the verified channel connected. [Telegram channel descriptor](channel.json)

Launch details are in [bot folder](references/bot-folder.md). Foundry sessions are console-only.

Once a destination is connected, when the owner asks, and when a new chat is allowed, set the bot's command menu and tell the owner the one result line. The plugin answers `/start`, `/help` and `/status` itself.

Check the tool’s readiness and verify the destination before saving it for the Guardian. Keep unfinished work in the notes. Do not claim a failed connection is ready.

Agree on a short test. Send the text and bundled image using [sending](references/send.md). Ask the owner to confirm both arrived.

Offer to continue oversight as the Guardian on a supported account. Name it before a relaunch. A session can oversee without a channel.
