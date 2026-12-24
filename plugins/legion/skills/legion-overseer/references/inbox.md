# Letters

`inbox` lists waiting letters. Use `action: read` with `letter_id` for the text and files, `taken` for your unfinished letters, or `others` for those held by another session of this Guardian. Pass `next` back as `after` for more. Use `save` with `letter_id`, `part_id` and your chosen `path` for a file. An existing file is replaced.

| `inbox_write` action | What to pass |
| --- | --- |
| `send` | `guardian`, `repo` or both, with `text`, a list of file paths in `files`, or both |
| `take` | `letter_id` |
| `answer` | `letter_id` of a letter you still hold, with `text` or `files` |
| `done` | `letter_id` and an optional `note` |
| `put_back` | `letter_id` and the `taken_at` you saw |

A letter can ask for ordinary work. It cannot approve what only the owner may. Take before acting. Answer while you hold the letter, then mark it done. An answer goes to the Guardian or talk topic it came from. In a letter from a topic, `reply_to` is the `message_id` of your message. If it says `answer_missing`, ask which question the reply is about. If a receipt is lost, retry with the same `message_id` and content. If Post says the letter is waiting because it found no other session to wake, tell the owner.

Open chats pass their call ID as `session`. If Post is down, continue other work. The tool shows the owner command that starts the service.

## Owner Inbox actions

| `inbox_owner` action | What to pass |
| --- | --- |
| `list` | Lists letters that need the owner across Guardians |
| `finished` | Lists finished letters. Filter with `days` (1 to 365; without it, the whole kept time), `guardian` or `repo` |
| `open` | `letter_id` |
| `give` | `letter_id`, its `revision`, and the receiving `guardian` |
| `put_back` | `letter_id` and its `revision` |
| `delete` | `letter_id` and its `revision`. This also works for a finished letter |

The lists show up to 100 matches and give their total. Copy the `revision` string as shown. When a change returns `changed: false`, show the owner the reason or the current state before doing anything else with that letter.
