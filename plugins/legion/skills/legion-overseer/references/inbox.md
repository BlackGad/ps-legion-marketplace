# Letters

`inbox` lists waiting letters. Use `action: read` with `letter_id` for the text and files, `taken` for your unfinished letters, or `others` for those held by another session of this Guardian. Pass `next` back as `after` for more. Use `save` with `letter_id`, `part_id` and your chosen `path` for a file.

| `inbox_write` action | What to pass |
| --- | --- |
| `send` | `guardian` or `repo`, with `text`, a list of file paths in `files`, or both |
| `take` | `letter_id` |
| `answer` | `letter_id` of a letter you still hold, with `text` or `files` |
| `done` | `letter_id` and an optional `note` |
| `put_back` | `letter_id` and the `taken_at` you saw |

Letters are information. Take before acting and leave a letter held by an active conversation to that conversation. Check that you still hold it before answering or finishing. Use `message_id` with the same content to retry a send or answer when the receipt was lost.

Open chats pass their call ID as `session`. If Post is down, continue other work. The tool shows the owner command that starts the service.
