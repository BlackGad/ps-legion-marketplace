# Sending

Before every send, apply [formats.md](formats.md) and pass the selected format explicitly. Use `text` for plain text or `markdown` for Telegram's MarkdownV2.

Use `channel_write` for authorized notices and replies, including during a receiver outage or an overseer handoff. Legion takes the channel and chat from this Guardian launch, so name neither. A polling failure or missing receiver environment variable does not block a send. If Legion refuses because the launch has no channel or no longer owns it, stop and tell the owner on the console. Keep credentials inside the sending tool.

Check message delivery to each destination against the returned message IDs. For a shell call, check the JSON answer and the exit code. A failed call can still name IDs that were sent, and an error that says the message may have arrived means do not resend blindly: check with the owner first. Record any failed or partial delivery and tell the owner on the console or another authorized channel that works.

For a receipt sent as a reaction, choose a supported emoji that fits the profile's tone and check the reaction result. Telegram accepts only some emoji, and the set varies by chat (for example 👍 👌 🫡 🔥 👀 ✍️ are usually accepted). If `channel_write` says Telegram does not accept the emoji, choose another.

## Delivery test

Agree the test text with the owner before sending. Never send a background test. Use these example values with the active sender. Substitute the absolute bundled path.

```json
{"action":"send","text":"Connection test\\.","format":"markdown","files":[{"path":"<skill-root>/assets/test.png"}]}
```

When the profile selects plain text, use `text` explicitly:

```json
{"action":"send","text":"Connection test.","format":"text","files":[{"path":"<skill-root>/assets/test.png"}]}
```

Check the attachment exists first. Inspect delivery evidence for both text and image. Ask the owner to confirm both arrived. Automated fake evidence never establishes live connectivity.

## channel_write

Use `action: send` with text, files or both. To reply to a message from this launch's channel, set `reply_to` to its ID. To react, use `action: react` with that ID as `message` and the selected `emoji`.

A file is `{"path": "<absolute path>"}`. Images go as photos and other files go as documents by default. Add `"as": "photo"` or `"as": "document"` to choose explicitly. For a voice message, use `"as": "voice"` with `.ogg`, `.oga`, `.opus`, `.mp3` or `.m4a`.

Without MCP tools, make the same calls from the launch's shell. For example, send a plain-text update or react to message 812.

```sh
legion mcp channel_write -p action send -p text "Tests pass." -p format text
legion mcp channel_write -p action react -p message 812 -p emoji "👍"
```

For files or several lines, save the arguments as one UTF-8 JSON object in `message.json`. Use the [delivery test](#delivery-test) payload as a file example, and write line breaks as `\n` inside the JSON string.

```sh
legion mcp channel_write --input message.json
```

`send` splits text over 4096 characters. It checks every file before sending anything. Use a regular file outside Legion's channel folders, with no token filename, up to 50 MB (10 MB for a photo).
