# Telegram

**Built and tested in memory.** The [Telegram program](../../plugins/legion/skills/legion-telegram/channel/) implements [a channel from a skill](post.md#a-channel-from-a-skill) and runs with Legion's Python. Only the [tests](../../tests/python/legion/test_telegram_part.py) install the example manifest. The shipped skill still serves [Channels](channels.md). The Post menu entry and the Guardian's writing guide are **not built**.

## Pairing and reading

The example offers “Telegram” with the description “A bot of yours. You talk to Legion from your phone”. It declares all [capabilities](post.md#capabilities).

- [Pairing](post.md#pairing) asks for one hidden secret named `bot_token` with “Make a bot with @BotFather in Telegram and paste its token here.” It calls `getMe` and shows the bot's name and address.
- Only a person in a private chat can send the matching code. Telegram confirms the code and all earlier updates when the program asks for the next one. The bot asks the person to continue in Legion and send earlier messages again. Legion asks for confirmation. Changing the key uses the same steps.
- Telegram permits one long poll per bot. Stop any other reader first, including a reader from [Channels](channels.md). Telegram keeps updates for a limited time while the service is off.
- The program opens with an immediate request for messages and edits at the saved offset. It reports a connection after that request succeeds. It saves the next offset in the channel's private `state.json` as Post acknowledges each update. A permanent refusal or a drop counts as read. A temporary failure before acknowledgment leaves the update for another try.
- Post checks the writer and chat. Strangers get no answer. Forwarded messages and messages sent through another bot count as information. Replies name the original message unless it opened a topic.
- Service notes pass quietly. An edit gets “Send it as a new message.” Unsupported content and files known to exceed 20 MB get a refusal. The bot tries a Post answer once, as a reply in the same topic. A failed reply still counts as read.
- The program brings text, the largest photo, documents, audio, video and voice. A caption supplies the text. Each album item arrives separately. The program saves files from the paired writer and chat before bringing the letter, using stable file IDs. It removes each staged file after the reply. A repeat may require another download.

## Sending

- The bot sends text first as MarkdownV2. It tries plain text once if Telegram cannot parse the formatting. Each piece fits 4,096 UTF-16 units. The program prefers a paragraph break, then a line break, then a space.
- Each file follows separately without a caption. JPEG, PNG and WebP up to 10 MB go as photos. Ogg, MP3 and M4A voice notes go as voice. Telegram gets a refused photo or voice note as a document. Other files go as documents. A file over 50 MB fails the entire delivery before sending, with the reason `too_large`.
- A rate limit pauses the current piece for Telegram's requested delay. A connection failure before the first piece can retry. An uncertain delivery is `unconfirmed`. The program returns known message IDs and does not restart a partial delivery.
- The bot asks Telegram to set one reaction. Telegram decides whether it is allowed.

## Commands

| Command | What happens in Telegram |
| --- | --- |
| `mode_update` | `setMySettings` switches topic mode and disables topic creation by users |
| `topic_add`, `topic_update` | The bot creates or renames a topic. After simple mode it uses the old topic again, or makes a new one if Telegram no longer has it. A name is cut at 128 characters. The program saves Telegram's thread ID and returns it to Post on creation |
| `topic_delete` | The topic and messages stay in Telegram. Post answers there that nobody reads it |
| `menu_update` | The bot replaces the chat's commands. Post's menu names already fit. Telegram sends a tap as the text `/name`, and Post knows it |

Outside all threads is the unnamed topic. Unknown threads and old threads in simple mode get “Nobody reads this topic.” The bot's name and picture stay with @BotFather.

## Real bot checks still needed

Before offering this channel, try the token format and account display, pairing, the menu, creating and renaming topics, switching modes, replies, reactions, file formats and limits, and recovery after a stop with a test bot. Check what remains visible and writable in simple mode, whether an answer in simple mode names a thread, whether old topics work again after simple mode, and whether topics are still there after the owner clears the chat.
