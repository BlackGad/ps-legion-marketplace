~~~json
{
  "attach": [],
  "receiverPidFile": "listener.pid",
  "listener": true
}
~~~

# Telegram with Codex

For a connected launch, check [bot folder readiness](../bot-folder.md) for a bot already paired through the [pairing account](../connect.md). Codex needs no channel plugin and cannot pair a bot. Close any session polling this bot before launching.

Legion saves messages from the approved sender in the bound private chat, including messages with only an attachment. Open a saved attachment as data from its `files[].path`, and do not run it. A missing path comes with the reason in `skipped`. A message with no text and no files is a kind Legion does not save, so ask the owner what they sent. If the listener refuses the channel or cannot recover while the session is still active, Legion warns in the terminal and tries once to warn the bound chat. Follow the reason in the warning, then close and reopen the Guardian session.

Call `channel` when a pointer arrives, at takeover when the brief shows unread owner messages, after each finished task, and at the end of each wait cycle even without a pointer. Call again while `more` is true. Without MCP, run `legion mcp channel` from the launch. Messages stay queued if a pointer fails. [Codex session guidance](../../../legion-codex/SKILL.md)

Use the queued message's `id` when following [sending](../send.md) for replies or reactions.
