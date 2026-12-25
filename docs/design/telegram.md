# Telegram

**Not built.** This page says what the skill `legion-telegram` brings to [Post](post.md) as [a channel from a skill](post.md#a-channel-from-a-skill). The general code of Legion contains nothing about Telegram. Today's Telegram channel is described in [Channels](channels.md).

## What the skill brings

| Point | For Telegram |
| --- | --- |
| Name and description | "Telegram", "A bot of yours. You talk to Legion from your phone" |
| [Pairing](post.md#pairing) | Asks for the token of a bot, with the help text "Make a bot with @BotFather in Telegram and paste its token here." `getMe` gives the name, and the address such as `@my_test_bot`. Then it shows a code, and the owner sends it to the bot |
| [Capabilities](post.md#capabilities) | All of them |
| Reading | Asks Telegram for new messages. Only one reader per bot is possible |
| Sending | Text, pictures, voice and files, up to 50 MB from a bot |
| How to write | The formatting that Telegram understands, how pictures, voice and files look there, and the limits below |
| Emojis | Only those that Telegram allows as a reaction. A bot can put one on each message |
| Commands | All of them |

## Rules

- Only a private chat between the owner and the bot can be paired. In a group, others could read what Legion sends. The part of the chat outside all topics counts as one topic.
- A corrected message changes nothing in Legion. The part returns a refusal. Only the paired owner gets "Send it as a new message".
- Connecting or changing the key confirms everything written to the bot before the code. The bot asks the owner to send earlier messages again.
- A message that Post drops or refuses for good counts as read, so it does not block the next one. After a temporary fault it is read again.
- A bot that another program already reads must be released there first. This includes a bot of the current [channels](channels.md).
- Telegram gives a bot files up to 20 MB and takes files up to 50 MB. The part knows these limits. It brings a refusal for an oversized incoming file. For an oversized outgoing file it returns `failed` with `max_bytes` for the Guardian.
- A text over 4,096 characters is split into several messages. The part records every message ID and does not repeat a partially sent text.
- Telegram keeps messages only for a limited time while the service is off. Post's care for a message starts when it accepts it.

## Commands

| Command | What happens in Telegram |
| --- | --- |
| `mode_update` | `setMySettings` with `has_topics_enabled`. The owner does not open Telegram's own settings |
| `topic_add`, `topic_update` | The topic is created or renamed. Telegram's own ID of the topic goes back to Post |
| `topic_delete` | The topic and its messages stay in Telegram. Someone who writes there is told that nobody reads it |
| `menu_update` | The list of commands of the bot changes |

The name and picture of the bot belong to @BotFather. Legion does not change them.

## To try first

Try topic creation, renaming, switching the mode, emojis, file limits and recovery after a stop with a test bot before relying on them. Telegram does not say what a person sees of the old topics in simple mode.
