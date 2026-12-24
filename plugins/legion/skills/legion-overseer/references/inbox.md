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

## Telling the owner's topics

A letter goes to a Guardian. News that a topic's text asks for goes with `tell_topics`.

1. Look at the texts in your context at the end of a piece of work and when something breaks, not after each step.
2. For news of one repository use its list and pass `repo` to both calls. Otherwise use the list without `repo`. If context does not show all of that list, read `inbox` with `action: topics`, through every page, before deciding whether anything fits.
3. Send `inbox_write` with `action: tell_topics`, `version`, every ID that fits in `text_ids`, and `text`, `files` or both. Send one message for each subject, in plain text without a provider's formatting.

The answer names the topics that took the message and those left out, with the reason. On `nobody` no topic took it. On `current` the list changed and nothing was sent. For news, judge again and stop if your reason to send is gone. Retry an `answer` unchanged.

`accepted` means queued. `failed` and `unconfirmed` count all messages of this Guardian for about three days, not this send. If a receipt is lost, repeat with the same `message_id`; ask the owner before a new try that may arrive twice.

## Owner Inbox actions

| `inbox_owner` action | What to pass |
| --- | --- |
| `list` | Lists letters that need the owner across Guardians |
| `finished` | Lists finished letters. Filter with `days` (1, 2 or 3), `guardian` or `repo` |
| `open` | `letter_id` |
| `give` | `letter_id`, its `revision`, and the receiving `guardian` |
| `put_back` | `letter_id` and its `revision` |
| `delete` | `letter_id` and its `revision`. This also works for a finished letter |

The lists show up to 100 matches and give their total. Copy the `revision` string as shown. When a change returns `changed: false`, show the owner the reason or the current state before doing anything else with that letter.
