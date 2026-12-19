~~~json
{
  "attach": [],
  "receiverPidFile": "bridge.pid",
  "bridge": true
}
~~~

# Telegram with Codex

For a connected launch, check [bot folder readiness](../bot-folder.md) for a bot already paired through the [pairing account](../connect.md). Codex needs no channel plugin and cannot pair a bot. Close any session polling this bot before launching.

Legion saves text and captions from the approved sender in the bound private chat. One receiver can poll the bot. If the terminal says the receiver has stopped or the bot is busy, close the other poller if one is running, then close and reopen the Guardian session.

Call `channel` when a pointer arrives, at takeover when the brief shows unread owner messages, and after each finished task. Call again while `more` is true. Without MCP, run `legion mcp channel` from the launch. Use the returned message `id` to reply or react through `channel_write`. Messages stay queued if a pointer fails. [Codex session guidance](../../../legion-codex/SKILL.md)

For audio and attachments, ask the owner to send the relevant text or a caption.

Send with [`channel_write`](../send.md#channel_write) and check the returned message IDs. Send audio as a document with its absolute path in `files`.
