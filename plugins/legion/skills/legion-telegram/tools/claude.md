~~~json
{
  "attach": [
    "--channels",
    "plugin:telegram@claude-plugins-official"
  ],
  "receiverPidFile": "bot.pid",
  "pairing": {
    "label": "Pair a Telegram channel",
    "steps": [
      "Create a bot with BotFather using /newbot if you do not already have one for this channel.",
      "Save the token privately in {token_path} as TELEGRAM_BOT_TOKEN=<token from BotFather> (unquoted).",
      "In the same repository and Legion home, run {command} to open Claude for pairing.",
      "Message the bot privately and approve access in Claude with /telegram:access. Legion finishes pairing at the end of that turn."
    ]
  },
  "promptSeparator": "--",
  "pluginFolder": "plugins/cache/claude-plugins-official/telegram"
}
~~~

# Telegram with Claude

Legion attaches the Telegram plugin to the Guardian's session. The plugin pushes approved messages directly into the session. Only the overseer may run the receiver. A second poller can take the owner's messages.

For [pairing](../references/connect.md), the owner approves access in Claude. Legion checks approval at turn end.

Follow [sending](../references/send.md). Reply through the plugin for the verified binding when available. Otherwise use the Legion sender and check the returned message IDs.
