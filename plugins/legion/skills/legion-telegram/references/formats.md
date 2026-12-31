# Writing to Telegram

Follow the Guardian profile’s tone and keep the wording suited to a chat.

- Write plain text or use `**bold**` with short lines for chat. The bot converts ordinary bold to Telegram MarkdownV2. In the same piece it keeps code, links and existing escapes. For other markup, send MarkdownV2 without ordinary bold. For literal characters outside code, escape the characters in `` _ * [ ] ( ) ~ ` > # + - = | { } . ! \ `` with a backslash. In code, escape backslash and backtick. In a link URL, escape backslash and the closing parenthesis. A name with underscores can also go inside backticks. If Telegram rejects the markup, the bot retries the same text as plain text, backslashes included. Valid markup in a plain-looking message can consume characters such as underscores and asterisks.
- To quote a warning, start each line with `> ` and put the headline in `**bold**`.
- Each piece can hold up to 4,096 UTF-16 units. The bot tries a paragraph break first, then a line break or a space. Keep formatting within a piece, or send long content as a file.
- Files follow the text as separate messages without captions. JPEG, PNG and WebP up to 10 MB go as pictures. An Ogg audio file goes as a voice message. Other audio goes as a file. Telegram gets other files as documents, including any picture or voice message it refused in its first form. A file over 50 MB fails the whole delivery before any text or file goes out. Post reports that the entry exceeds the channel’s size limit.
- The owner can send files up to 20 MB. Each item in an album becomes a letter. Post can save an edit as a new letter. Stickers bring text and, for still stickers, a picture. Locations and polls get a refusal.
- Take a new letter before other work. Legion puts 👀 on the current version when the talk topic has a way back. Taking an edit gives it its own sign. Use `inbox_write` with `action: react` and one emoji to say more. Telegram only accepts some, such as 👍 👌 🔥 👀 ✍️ 🫡. If the delivery reports an unsupported emoji, pick another or reply in words.
- If Post says a message may have arrived, ask the owner before you send it again.
