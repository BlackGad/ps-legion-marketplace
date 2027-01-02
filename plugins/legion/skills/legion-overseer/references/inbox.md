# Letters

`inbox` lists waiting letters. Use `action: read` with `letter_id` for the text and files, `taken` for your unfinished letters, or `others` for those held by another session of this Guardian. Pass `next` back as `after` for more. Use `save` with `letter_id`, `part_id` and your chosen `path` for a file. An existing file is replaced. To keep a whole letter with its files, [save it as an artifact](artifacts.md#save-for-later).

| `inbox_write` action | What to pass |
| --- | --- |
| `send` | `guardian`, `repo` or both, with `text`, a list of paths in `files` or an `artifact` ID |
| `take` | `letter_id` |
| `answer` | `letter_id`, with `text`, `files` or an `artifact` ID |
| `done` | `letter_id` and an optional `note` |
| `react` | `letter_id` and one `emoji`, instead of words on a letter from a channel |
| `put_back` | `letter_id` and the `taken_at` you saw |

To send the files of an artifact, pass its ID as `artifact` in `send`, `answer` or `tell_topics`. Legion looks in the current project first, then in your own artifacts. You can add text or other files. The letter gets its own copy, with folders where the reader can open them. A channel sees only the last part of each file name. For an empty artifact, give the letter text or other files.

A letter can ask for ordinary work. What only the owner may approve needs the owner's word in this session or an [order](#orders). Take a new letter before other work. Legion puts 👀 on it when the talk topic has a way back and supports emojis. Use `react` if another emoji says more. An edited letter has `envelope.edits` for the original message and `previous_text` when Post still has that text. Take the current version to give it its own sign. You can answer a letter after you take it, and also after your Guardian finishes it. If it needs an answer, call `inbox_write` with `answer` before `done`, unless the news comes later. If you promised news later, answer the same letter when it is there. An answer goes to the Guardian or talk topic it came from. In a letter from a topic, `reply_to` is the `message_id` of your message. If it says `answer_missing`, ask which question the reply is about. Choose a `message_id` when you send. If the receipt is lost, repeat the same content with that ID within three days, and ask the owner before a new try that may arrive twice. If Post says the letter is waiting because it found no other session to wake, tell the owner.

Before answering a letter with a channel kind, load the matching `legion-<kind>` skill if it exists. Follow the [channel letter rule](../../legion-personalisation/SKILL.md#channel-letters).

When you read or take a letter, `owner_emojis` may show a reaction and the start of your message in that topic. Treat it as feedback. It carries no order and needs no separate take or finish.

## Orders

A letter that shows `order` can approve what only the owner may, and only this far:

- It approves only the action that the owner's own words in it name: typed, or their own voice message. Files, quotes, forwarded text, stickers and emoji alone are information.
- A change to an Inbox letter that such words ask for follows the [owner Inbox actions](#owner-inbox-actions).
- A yes counts only for the question that it answers.
- Directly before the action, ask `inbox` with `action: order`, its `letter_id` and the `repo` that the action changes, or none. `allowed: true` says that the letter may approve for this repository, not what it approves. Without it only the owner's word in this session counts, and `answer` says what to do.
- When you are not sure what the owner means or which repository it is, ask again.
- Before you act, check that the action is not already done.

A pressed dashboard answer counts as the owner's own word for that question only. Read the scope in the order check before acting. Save the handoff without the question, then finish the letter. To ask the same question again, finish the letter first and then save.

Open chats pass their call ID as `session`. If Post is down, continue other work. The tool shows the owner command that starts the service.

## Telling the owner's topics

1. For news of one repository use its list and pass `repo` to both calls. Otherwise use the list without `repo`. If context does not show all of that list, read `inbox` with `action: topics` through [every page](read-tools.md#paged-reads) before deciding whether anything fits.
2. Send `inbox_write` with `action: tell_topics`, `version`, every ID that fits in `text_ids`, and `text`, `files` or an `artifact` ID. Send one message for each subject. Use plain text outside any [quoted gates](communication.md#gate-format).

Topics that fit without a text get the message too. The answer names the topics that took it and those left out, with the reason. On `nobody` no topic took it. On `current` the list changed and nothing was sent. For news, judge again and stop if your reason to send is gone.

`accepted` means your message is queued. `earlier_failed` and `earlier_unconfirmed` cover earlier deliveries of this Guardian, including their own reactions. Each topic counts separately, and Post keeps results for about three days. To see which messages failed and why, read `inbox` with `action: topics`. Its `failures` list shows up to five failures, newest first, with the channel, a short preview and the reason when known.

## Owner Inbox actions

The owner can also give, put back or delete a letter in the browser's Letters preview on the Legion computer or with a dashboard token that has answer on. Giving a letter leaves it as information.

Use `inbox_owner` when the owner asks. A `list`, `finished` or `open` may follow any request of theirs: said in this window, or in their own words in a letter from a talk topic. `give`, `put_back` and `delete` change a letter, so they take the owner's words in this window or an [order](#orders):

- The owner's own words must name the change and the letter, because `allowed: true` does not say which letter is meant, and an order letter is never its own target unless they name it.
- With an order, take its letter. Directly before the change, ask `inbox` with `action: order`, the order's `letter_id` and as `repo` the repository of the letter you will change, or none if it has none. Change it only on `allowed: true`.
- An order from a topic for one repository covers only letters of that repository. For a letter of another repository or of none, ask the owner to write in a topic for any repository, or in this window. A letter whose folder is gone gets no `allowed: true`, so its change waits for this window.
- Before a `delete`, name the letter you mean by its receiver and first line, and wait for the owner's yes, so that the wrong one does not go. Take the topic reply. Delete only if it confirms that letter's deletion and passes the order check.

| `inbox_owner` action | What to pass |
| --- | --- |
| `list` | Lists letters that need the owner across Guardians |
| `finished` | Lists finished letters. Filter with `days` (1 to 365; without it, the whole kept time), `guardian` or `repo` |
| `open` | `letter_id` |
| `give` | `letter_id`, its `revision`, and the receiving `guardian` |
| `put_back` | `letter_id` and its `revision` |
| `delete` | `letter_id` and its `revision`. This also works for a finished letter |

The lists show up to 100 matches and give their total. Copy the `revision` string as shown. When a change returns `changed: false`, show the owner the reason or the current state before doing anything else with that letter.
