# Sending

Before every send, apply [formats.md](formats.md).

Keep authorized notices and follow-ups reaching the owner through a receiver outage or an overseer handoff. Before every authorized send, find the connected channel in the owner settings and verify its `guardian` matches the awake Guardian. Send to the configured `target` and check the delivery result for that destination. A polling failure or missing receiver environment variable does not cancel delivery. Follow the reply instructions in `tools/<cli>.md`. Keep credentials inside the sending tool.

For a receipt sent as a reaction, choose a supported emoji that fits the profile's tone. Telegram accepts only its fixed reaction set (for example 👍 👌 🫡 🔥 👀 ✍️); any other emoji fails.

After agreeing the test text, use these example values with the active sender. Substitute the verified target and absolute bundled path.

```json
{"chat_id":"123","text":"Connection test\\.","format":"markdownv2","files":["<skill-root>/assets/test.png"]}
```

When the profile selects plain text, use `text` explicitly:

```json
{"chat_id":"456","text":"Connection test.","format":"text","files":["<skill-root>/assets/test.png"]}
```

Check the attachment exists first. Inspect delivery evidence for each resolved target and both text and image. Ask the owner to confirm both arrived. If evidence or confirmation is missing, record incomplete work. Automated fake evidence never establishes live connectivity.

## Legion sender

Use the configured channel ID and its `target`. Use the session's `LEGION_HOME` value for `<session home>`. An incoming inbox message can supply an optional reply or reaction message ID when it belongs to that same target. Pass `--format` on every send using the profile's format. Check stdout, stderr and the exit code.

```text
legion --home <session home> telegram send --channel <id> --chat <chat id> --text <text> --format <text|markdownv2> [--reply-to <message id>] [--file <path>]...
legion --home <session home> telegram react --channel <id> --chat <chat id> --message <message id> --emoji <emoji>
```

`send` prints the sent message IDs and splits text over 4096 characters. Confirm delivery for each destination from those IDs and a successful exit, or from the connected tool's returned message IDs. Record any failed or partial delivery using the available result and tell the owner on the console or another authorized channel that works.
