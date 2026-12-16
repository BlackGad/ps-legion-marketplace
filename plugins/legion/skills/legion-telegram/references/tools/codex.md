~~~json
{
  "attach": [],
  "receiverPidFile": "bridge.pid",
  "bridge": true
}
~~~

# Telegram with Codex

Use the bot folder already paired through the [pairing account](../connect.md). Codex needs no channel plugin and cannot pair a bot. Close any session polling this bot before launching.

Legion starts the Telegram bridge to save approved messages in the [repository inbox](../../../legion-overseer/references/inbox.md). If the terminal reports that the bridge stopped, close and reopen the session.

Read the inbox on the [Codex wait cycle](../../../legion-codex/references/run.md#keep-the-session-responsive). Before waiting, tell the owner on every connected channel why replies may be slower. Answer messages at each cycle.

The inbox receives text or captions only. It cannot fetch audio or pass on an attachment ID. A voice message without text or a caption does not appear in the inbox.

Use the [Legion sender](../send.md#legion-sender) for the verified binding and check the returned message IDs. Send audio as a document with `--file` and the absolute audio file path.
