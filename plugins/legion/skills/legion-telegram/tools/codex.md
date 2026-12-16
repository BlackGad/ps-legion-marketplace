~~~json
{
  "attach": [],
  "receiverPidFile": "bridge.pid",
  "bridge": true,
  "queue": [
    "queue",
    "--thread",
    "{session}",
    "--message",
    "{pointer}"
  ]
}
~~~

# Telegram with Codex

Legion starts its Telegram bridge beside the Guardian's session. The bridge saves approved messages in the repository inbox. Legion queues a short pointer in the active thread when possible. Read the [inbox](../../legion-overseer/references/inbox.md) even if no pointer arrives.

Before waiting, tell the owner on every connected channel why replies may be slower. Check and answer messages at each [wait cycle](../../legion-codex/references/run.md#keep-the-session-responsive).

Use the [Legion sender](../references/send.md) for the verified binding and check the returned message IDs.

Legion starts the Telegram bridge for a Codex overseer with `legion --home <session home> telegram bridge --channel <id> --repo <path> --launch <launch id>`. The bridge uses the live Guardian registration and its receipt to confirm the channel and repository. It refuses if another receiver holds the selected folder. If the launcher goes away during a poll, the bridge drops the batch and releases its claim. For crash retries and the terminal warning, see the [bot folder guide](../references/bot-folder.md).
