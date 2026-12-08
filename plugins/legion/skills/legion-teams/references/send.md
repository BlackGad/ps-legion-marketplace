# Send through a Teams binding

Replies, conduct notices and self-update failure notices use the verified personal chat. Teams confirms delivery by returning an activity ID. A vault read that exceeds 10 seconds fails the notice. For a self-update failure notice, Legion records the vault error in the worker error log.

The internal command `legion teams send --channel <id> --target <binding-key>` takes plain UTF-8 message text on standard input. Use the saved channel ID and binding key. Conduct gives the command 15 seconds. If the service cannot confirm a farewell, check the bound chat before sending it again.
