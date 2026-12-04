# Sending

Before every send, apply [formats.md](formats.md).

For an approved Guardian transfer, the conductor sends the brief's farewell with `legion guardian notify <brief> farewell` and the report's result with `legion guardian notify <brief> report`. Those commands check the approved binding at send time, even if the giver is asleep. Check each delivery result and stop the cutover if any farewell send is unconfirmed. The [transfer reference](../../legion-overseer/references/transfer.md) gives the report and recovery steps.

Keep authorized notices and follow-ups reaching the owner through a receiver outage or an overseer handoff. Before every authorized send, find the connected channel in the owner settings and verify its `guardian` matches the awake Guardian. Send to the configured `target` and check the delivery result for that destination. A polling failure or missing receiver environment variable does not cancel delivery. Use the plugin tool in a Claude session when available for that binding. Use the Legion sender below for Codex or when the authorized binding has no usable plugin send tool. Keep credentials inside the sending tool.

The supported session contract is `reply(chat_id, text, format, reply_to?, files?)`. Inspect the actual tool definition before use. Always supply `chat_id`, `text`, and explicit `format`. `reply_to` is an optional message ID; `files` is an array of absolute paths. Images appear inline; other files are documents. The plugin returns sent message IDs. It supports files up to 50 MB each.

For a receipt sent as a reaction, choose a supported emoji that fits the profile's tone. The Telegram plugin's `react` tool sets a reaction on a message. Telegram accepts only its fixed reaction set (for example 👍 👌 🫡 🔥 👀 ✍️); any other emoji fails.

After agreeing the test text, call the connected tool with these fields (substitute the resolved target and absolute bundled path):

```json
{"chat_id":"123","text":"Connection test\\.","format":"markdownv2","files":["<skill-root>/assets/test.png"]}
```

When the profile selects plain text, use `text` explicitly:

```json
{"chat_id":"456","text":"Connection test.","format":"text","files":["<skill-root>/assets/test.png"]}
```

Check the attachment exists first. Inspect delivery evidence for each resolved target and both text and image. Ask the owner to confirm both arrived. If evidence or confirmation is missing, record incomplete work. Automated fake evidence never establishes live connectivity.

## Audio in and out

- **Receiving in Claude.** Pass the message's `attachment_file_id` to the plugin's `download_attachment` tool as `file_id`. It returns the path to the downloaded local file. [Telegram plugin source](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/server.ts)
- **Receiving in Codex.** The Legion Telegram bridge forwards message text or a caption to `legion inbox read`. The inbox cannot fetch audio or pass on an attachment ID. A voice message without text or a caption does not appear in the inbox.
- **Sending.** Put the absolute audio file path in the Claude plugin reply's `files` array or pass it to the [Legion sender](#legion-sender) with `--file`. Both send audio as a document.

## Legion sender

Use the configured channel ID and its `target`. Use the session's `LEGION_HOME` value for `<session home>`. An incoming inbox message can supply an optional reply or reaction message ID when it belongs to that same target. Pass `--format` on every send using the profile's format. Check stdout, stderr and the exit code.

```text
legion --home <session home> telegram send --channel <id> --chat <chat id> --text <text> --format <text|markdownv2> [--reply-to <message id>] [--file <path>]...
legion --home <session home> telegram react --channel <id> --chat <chat id> --message <message id> --emoji <emoji>
```

`send` prints the sent message IDs and splits text over 4096 characters. Confirm delivery for each destination from those IDs and a successful exit, or from the plugin's returned message IDs. Record any failed or partial delivery using the available result and tell the owner on the console or another authorized channel that works.

When the session hook lists an owed greeting, take the lease and greet the owner in that chat in the Guardian's voice. After confirming delivery, run `legion channel greeted <id>` from the live owning session. If delivery fails, leave the greeting pending.
