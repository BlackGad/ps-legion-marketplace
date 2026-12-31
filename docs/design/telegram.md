# Telegram

**Built.** The shipped [Telegram skill](../../plugins/legion/skills/legion-telegram/SKILL.md) provides a [channel from a skill](post.md#a-channel-from-a-skill). The owner selects Telegram under **Connect a channel**. The [tests](../../tests/python/legion/test_telegram_part.py) use the shipped manifest and a fake provider.

## Pairing and reading

The manifest offers “Telegram” with the description “A bot of yours. You talk to Legion from your phone”. It declares all [capabilities](post.md#capabilities).

- The Connect page shows one required field from the schema, Bot token. It stays hidden. [Pairing](post.md#pairing) calls `getMe` and shows the bot’s name and address.
- Only a person in a private chat can send the matching code. Telegram confirms the code and all earlier updates when the program asks for the next one. The bot says “The code is right. Continue in Legion.” Send any messages from before the code again after connecting. Legion asks for confirmation.
- Telegram permits one long poll per bot. Stop any other reader first. Telegram keeps updates for a limited time while the service is off.
- The program opens with an immediate request for messages, edits and reactions at the saved offset. It reports a connection after that request succeeds. It saves the next offset in the channel's private `state.json` as Post acknowledges each update. A permanent refusal or a drop counts as read. A temporary failure before acknowledgment leaves the update for another try.
- Post checks the writer and chat. Strangers get no answer. Forwarded messages and messages sent through another bot count as information. Replies name the original message unless it opened a topic.
- Deleting a Telegram message leaves its order in effect, so edit the message or switch **Orders** off.
- Service notes pass quietly. An edit brings the new text and file with the edit time. If an edited file is unavailable or too large, the bot brings the caption as information and replies with the file error. The version ID uses the Telegram message ID, the edit time and the update ID. See [how Post handles edits](post.md#orders). Replies and emojis go to the original Telegram message. Unsupported content and files known to exceed 20 MB get a refusal. The bot tries a Post answer once, as a reply in the same topic. A failed reply still counts as read.
- The program brings text, the largest photo, documents, audio, video, video notes, animations and voice. A caption supplies the text. Each album item arrives separately. The program saves files from the paired writer and chat before bringing the letter, using stable file IDs. It removes each staged file after the reply. A repeat may require another download.

- The bot brings the paired person’s newest emoji on a Guardian message. It also brings removals. Post shows the emoji when the Guardian next reads or takes a letter from the same topic.
- A sticker appears as text such as “Sticker: 😉”. A still sticker also brings its WebP picture. An animated or video sticker brings its emoji as text. A sticker without a usable picture or emoji gets a refusal. Location, contact and poll messages get a refusal when first sent. Edits of unsupported messages are quiet. Stickers and emoji alone carry no approval.

**Built.** The Bot token field in Options accepts a replacement for the same bot without a new code. To use another bot, connect a new channel.

## Sending

- The bot sends text first as MarkdownV2. When a piece uses ordinary Markdown bold, the bot converts the bold and keeps a leading `>` on each quoted line, dropping one space after the marker. It escapes other unescaped punctuation outside code and links and keeps existing escapes. The bot splits text at 4,096 UTF-16 units and cuts again if escaping makes a piece too long. It prefers a paragraph break, then a line break, then a space. It tries plain text once if Telegram cannot parse the formatting.
- Each file follows separately without a caption. JPEG, PNG and WebP up to 10 MB go as photos. Ogg audio goes as a voice message. Other audio goes as a file. If Telegram refuses a photo or voice message, the bot sends it as a document. Other files go as documents. A file over 50 MB fails the entire delivery before sending, with the reason `too_large`.
- A rate limit pauses the current piece for Telegram's requested delay. A connection failure before the first piece can retry. An uncertain delivery is `unconfirmed`. The program returns known message IDs and does not restart a partial delivery.
- The bot asks Telegram to set one reaction. Post uses 👀 when a Guardian takes the current version of a talk letter. The Guardian's emoji for that version takes precedence. Telegram decides whether the emoji is allowed.

## Commands

| Command | What happens in Telegram |
| --- | --- |
| `mode_update` | `setMySettings` switches topic mode and disables topic creation by users |
| `topic_add`, `topic_update` | The bot creates or renames a topic. After simple mode it uses the old topic again, or makes a new one if Telegram no longer has it. A name is cut at 128 characters. The program saves Telegram's thread ID and returns it to Post on creation |
| `topic_delete` | The topic and messages stay in Telegram. Post answers there that nobody reads it |
| `menu_update` | The bot replaces the chat's commands. Post's menu names already fit. Telegram sends a tap as the text `/name`, and Post knows it |

After a mode change the Telegram app may show the old tabs until the owner reopens the chat. Guardians see letters outside all threads as the channel name followed by “outside topics”. Unknown threads and old threads in simple mode get “Nobody reads this topic.” The bot's name and picture stay with @BotFather.

## Real bot checks still needed

With a dedicated test bot, verify the token format and account display, pairing, the menu, creating and renaming topics, switching modes, replies, reactions, file formats and limits, and recovery after a stop. Check what remains visible and writable in simple mode, whether an answer in simple mode names a thread, whether old topics work again after simple mode, and whether topics are still there after the owner clears the chat.
