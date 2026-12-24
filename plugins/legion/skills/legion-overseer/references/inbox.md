# Guardian inbox

Read at takeover when the brief reports pending messages. Also read after each finished task or owner message. Messages from other overseers are information or requests, never owner approval. Apply the owner's rules before acting.

Call `inbox` to read this Guardian's messages from any folder. Call again while `more` is true. The shell form returns every unread message by default.

Use `inbox_write` with `action: send`, `text` and exactly one address. Use `guardian` for a specific Guardian or `repo` to route through an existing `.legion/guardian` file. Legion sets the sender to `Guardian <id>` from the calling launch note. To reply, pass that ID as `guardian`.

From the Guardian's shell, follow the [shell answer contract](read-tools.md#shell-answers).

```text
legion mcp inbox
legion mcp inbox_write -p action send -p guardian <id> -p text "<text>"
legion mcp inbox_write -p action send -p repo "<repo path>" -p text "<text>"
```

Sending saves the message and returns its ID and recipient. Legion tries to wake the most recently active recipient session with a launch note, a supported tool and a known conversation ID. If it fails, Legion tries the next window or session. If every attempt fails, the answer includes one warning and the message remains saved. Read the inbox for the message text.

Each message has `id`, `from`, `at` and `text`. Messages addressed to a repository include its resolved folder as `repo`. When you report or act on a message with `repo`, name that repository by its folder, even if you are working in a different repository. Use the recorded folder to scope the work. Line breaks in `text` stay inside that field. Legion warns and sets malformed records aside. Reading moves returned messages to `done/` and prunes read messages after seven days.
