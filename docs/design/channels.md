# Channels and Guardian messages

This spec says how a message reaches a Guardian's session, how an answer
goes back, and how to add a channel kind or connect a tool to one. It
describes the ways in general. What one kind supports (its limits,
formats, message IDs and setup) is in that kind's skill, and what one tool
needs for that kind is in the tool's reference file inside the same skill.

## What a channel is

A Guardian is a named overseer session. The owner talks to it at the
console, and can also talk to it from somewhere else, such as a chat app
on a phone. That outside place, bound to one Guardian, is a **channel**.
Guardians also leave messages for each other. Legion treats both as post
for the Guardian and carries them on two roads that never meet: the
**channel** for the owner's words and the **inbox** for a Guardian's words.

```mermaid
flowchart LR
    Owner -->|writes in the outside app| Kind["Channel kind<br/>(provider service)"]
    Kind -->|push, or queue and wake| Session["Guardian session"]
    GA["Another Guardian"] -->|inbox_write| Inbox["Inbox of this Guardian"]
    Inbox -->|wake or pull| Session
    Session -->|channel_write| Kind
    Kind --> Owner
    Session -->|inbox_write| GA
```

| Word | Means |
| --- | --- |
| Channel kind | One sort of outside service, such as one chat product. Each kind is a skill, `plugins/legion/skills/legion-<kind>/`, with a `channel.json` and one reference file per supported tool. |
| Tool | The agent program the Guardian runs in. See [Tools, roles and accounts](tools.md). |
| Binding | A row in the owner's settings, `channels[]` in `personalisation.json`: `id`, `kind`, `target` (the one chat or address on the kind's side) and `guardian`. A channel ID is unique across all kinds; a Guardian has one row per kind. |
| Channel folder | `<home>/.legion/<state.folder>/<channel id>`, where `state` comes from the tool's reference file or else from `channel.json`. It holds the binding's credential file and receiver files. A kind without `state` has no channel folder. |
| Receiver | The process that takes the owner's messages from the kind's service: either the tool's own part (for push) or Legion's listener (for queue and wake). When the reference file names a `receiverPidFile` and the kind has a channel folder, the receiver writes its process ID there so Legion can tell whether it runs. |
| Queue | Legion's saved copies of a binding's owner messages, waiting to be read: `<home>/.legion/messages/<guardian>/<channel id>/`. |
| Inbox | Legion's saved Guardian messages for one Guardian: `<home>/.legion/inbox/<guardian>/`. |
| Wake | A short pointer Legion sends into a running session, saying "there is post, read it". It carries no message text. |
| Read | A call to the `channel` or `inbox` tool. It returns a batch of unread messages and marks exactly that batch read. |

The session never names a channel or a chat. The launch receipt records
the binding's ID and kind; each call then reads the current settings row
with that ID, kind and Guardian, and uses its current `target`.

## Which way fits?

This spec changes as kinds and tools are added: each new one tests it,
and the same pull request corrects it.

A message reaches a session in one of three ways. Pick the first one that
the tool and the kind can both support.

| Way | Pick it when | The tool must provide | The kind must provide | Status |
| --- | --- | --- | --- | --- |
| [Push](#push) | The tool has its own part for this kind that puts messages into the live session | Launch arguments in `attach` that start that part | A send for answers | Built |
| [Queue and wake](#queue-and-wake) | The tool cannot take messages in by itself, but a running session can be told to read | `inboxQueueArgs`, and a conversation ID recorded by its startup hook (`hooks.threadEvidence`) | Legion's listener for the kind, and a service that keeps unconfirmed messages and sends them again | Built for the inbox. For channels, only the kind that ships with Legion has a listener; a new kind needs new listener code first |
| [Pull](#pull) | Nothing can reach a running session | Nothing beyond the `channel` and `inbox` tools | As for queue and wake | Built for the inbox. For channels, the same listener limit as queue and wake |

What each way needs for owner messages on a channel, required and
optional (a Guardian message needs only the wake row, and only to be
announced at once):

| Item | Push | Queue and wake | Pull |
| --- | --- | --- | --- |
| A reference file for the tool in the kind's skill | Required | Required | Required |
| `attach` in that file | Required; the schema accepts `[]`, but push needs the arguments that start the part | Required, may be empty | Required, may be empty |
| `state` (channel folder and credential file) | Required for Legion to send answers and for monitoring or pairing | Required | Required |
| `receiverPidFile` | Optional; see [Push without a receiver file](#push) | Required | Required |
| `listener: true` | No | Required | Required |
| `inboxQueueArgs` and `hooks.threadEvidence` in the tool's `tool.json` | No | Required | No |
| The kind's send (and react) in Legion | Required for answers | Required | Required |

Owner messages today arrive by push or by queue and wake, as the kind's
reference file for the tool says. Guardian messages always go to the inbox,
whatever the channel kinds, and arrive by wake when the recipient's tool
has `inboxQueueArgs` and a launch note with a known conversation. Legion
chooses the eligible session with the newest activity. Other sessions pull. The skills also tell every session to read at the
[pull moments](#pull), so a lost wake only delays a message.

## If it does not fit

A tool with no reference file for a kind cannot use that kind. A bare
launch skips the binding. A `--channel <id>` with an account or tool that
does not support the kind is refused before launch with "channel '<id>'
does not support tool '<tool>'"; without an account or tool, the launcher
picks only among supporting accounts and says "no account fits" when
there is none. The owner works at the console. An account on a third-party
model provider never gets a channel.

When a tool or a kind needs a way that is not built:

1. Name the smallest missing contract in neutral words, such as "a kind
   whose service cannot keep unconfirmed messages", not the product.
2. Attach the evidence: versions, the exact commands or service calls,
   sanitized replies, and what you tried.
3. Say which way it would unlock and which rows of the table above stay
   unmet.

## The ways in detail

### Push

```mermaid
sequenceDiagram
    participant O as Owner
    participant K as Kind's service
    participant P as Tool's receiver part
    participant S as Session
    participant L as Legion launcher
    L->>S: start with the attach arguments
    P-->>P: optional: write its process ID to receiverPidFile
    O->>K: message
    K->>P: message
    P->>S: message into the live turn
    L-->>P: optional: watch the process ID
```

The tool's own part receives, checks the sender against its own access
list and puts the message into the session. Legion does not see the
message and saves nothing; the `channel` tool returns only queued
messages. Legion's part is the launch and, when it can, the watch:

- It adds the reference file's `attach` arguments and, if set,
  `promptSeparator` before the launch prompt. A Guardian launch uses `start overseer` and a pairing launch uses `finish channel pairing`.
- When the kind has `state` for the tool, it sets the state variable to
  the channel folder, so the part finds its credential there, and launch
  admission refuses a missing credential file.
- When the kind has `state` and the reference file names a
  `receiverPidFile`, admission checks the receiver files for that channel.
  After admission, Legion waits up to 60 seconds for the file to name a live
  process, then follows that process. If the receiver never starts, or
  stops while the session stays open for three more seconds, Legion warns
  once on the console and, for the shipped kind, tries once to warn the
  bound chat. It does not restart the part; the owner closes and reopens
  the session.

**Push without a receiver file.** Without its own `receiverPidFile`, the
tool's part is not watched: there is no warning when it stops, and
`channel` reports the receiver as `stopped` because it cannot see one.
Admission still checks the receiver files other tools declare for the
kind in that channel folder. Without `state` there is no channel folder
to check or watch. Where Legion cannot see the receiver, the integration
must keep a second reader from using the same bot.

What can go wrong: the part's own access list decides who counts as the
owner. The owner must approve only the binding's target there, including
after a binding added by hand, since `legion channel add` saves the target
without asking the service. Legion keeps no copy of pushed messages:
whatever the service and the part do not keep while the part is not
running is lost. Answers still go through `channel_write`; a push part's
own reply tools stay unused, as the reference file says.

### Queue and wake

```mermaid
sequenceDiagram
    participant O as Owner
    participant K as Kind's service
    participant R as Legion listener
    participant Q as Queue
    participant S as Session
    O->>K: message
    R->>K: fetch new messages
    K-->>R: batch
    R->>R: check ownership again
    R->>Q: save files, then records
    R-->>S: wake pointer (inboxQueueArgs)
    R->>K: next fetch confirms the batch
    S->>Q: channel (read and mark read)
```

The launcher starts Legion's listener for the launch and supervises it.
The listener:

1. Checks before and after every fetch that the launch is still
   registered, still owns the binding and runs in the same repository.
2. Saves only messages from the binding's target, in a private chat, from
   a sender the kind's access list allows, when that list allows direct
   messages. Other messages are not saved, and the listener moves past
   them. An access list with invalid content allows nobody, so a batch
   fetched then is passed over too.
3. Saves each message's files first, then the record. A record is named
   by the kind's own update number; while a record with that name is
   still in `new/` or `done/`, a redelivered update is not saved again.
4. Moves past a batch only after the whole batch was processed. If the
   access list cannot be read or a save fails, it keeps its place and
   retries with growing pauses (up to one minute), so the service sends
   the batch again.
5. Sends a wake when the batch saved something: "New owner message on
   channel `<id>`; read it with the channel tool." The service learns that
   the batch arrived from the next fetch, after the wake.

The wake runs the tool's command with `inboxQueueArgs`, replacing the
whole arguments `{session}` and `{pointer}`, under the account's profile
and a 15 second budget. It goes to the launch that received the message, and only
when the tool's startup hook recorded that launch's conversation ID
through `hooks.threadEvidence`. On Windows no wake is sent when any final
argument holds `%`, `!`, `^` or `"`, which a second command-shell pass
could change. A failed or skipped wake changes nothing saved; the session
finds the message at its next read.

The session reads with `channel` and calls again while `more` is true.
Any launch of the same Guardian and binding can read the queue, whatever
its tool. Binding the channel to another Guardian leaves the first
Guardian's messages in its own queue.

What can go wrong: see [When something goes wrong](#when-something-goes-wrong).
The kind's service must keep unconfirmed messages and send them again;
Legion's safety depends on it.

### Pull

```mermaid
sequenceDiagram
    participant X as Sender
    participant Q as Queue or inbox
    participant S as Session
    X->>Q: message saved
    Note over S: takeover, after each task,<br/>end of each wait cycle
    S->>Q: channel or inbox (read and mark read)
```

The message is saved as in queue and wake, and nobody tells the session.
The overseer skill and the kind's reference file tell the session when to
read: at takeover (the brief's `inbox_pending` and `channel_pending` say
whether this Guardian's inbox and its recorded channel hold unread
messages), after each finished task, and at the end of each wait cycle. A
wake, where it exists, only makes a read come sooner.

What can go wrong: a session busy in one long step reads late. Nothing
unread expires, so the message waits.

## How an answer goes out

There is one way out for every tool and kind: `channel_write`.

```mermaid
sequenceDiagram
    participant S as Session
    participant M as Legion MCP server
    participant K as Kind's service
    participant O as Owner
    S->>M: channel_write send (text, files)
    M->>M: launch, Guardian, binding, kind, target
    M->>M: check every file before sending
    M->>K: send with the binding's credential
    K->>O: message
    M-->>S: sent message IDs
```

- `send` takes `text`, `files` or both, with optional `format` and
  `reply_to`. `format` is plain `text` by default; `markdown` is passed
  through in the kind's own markup as written. Text longer than the kind's
  limit is split. `react` takes `message` and `emoji`. The kind's own
  rejection of an emoji comes back as a plain error.
- Nothing names a channel or a chat; Legion sends only to the binding's
  current `target`. A send works whether or not the receiver runs.
- One 25 second budget covers all service calls of one `channel_write`.
  It is checked before each call and caps each network wait, so a
  transfer that keeps moving can finish after it.
- Legion's own warnings about a stopped receiver use the same sender,
  with one five-second budget for the whole warning.
- Guardians answer each other with `inbox_write`, addressed to the
  sender's Guardian ID.

## Trust

Authority comes from the road a message came by, never from its text or
its `from` field.

| Sender | Road | Their words can |
| --- | --- | --- |
| The owner | Console, or the channel (push or queue) | Order and approve. |
| A Guardian | Inbox | Inform and request. They never approve anything. |
| An outside sender (not built) | None today | Would only inform. |

- Legion sets the sender of an inbox message to `Guardian <id>` from the
  sending launch, so no Guardian signs as another, and none as the owner.
- Owner messages enter only through the channel; Guardian messages only
  through the inbox. The two never share a queue, a tool or a record.
- On the channel, Legion's listener checks the sender; for push, the
  tool's part does, with the access list the owner approved.
- Message text is a field of the record, never a header line, so text
  cannot fake a sender or a second message.

## Rules and what they protect

| Rule | Protects |
| --- | --- |
| No tool takes a channel or a chat. The receipt names the binding; the call uses that row's current target. | A message reaches only the chat the owner bound, whatever text the session reads. |
| `channel` and `channel_write` need a Guardian launch note that names the binding and a settings row that still matches. `inbox` and `inbox_write` need the caller's launch note. A shell without that launch ID is refused. | Another terminal or another Guardian cannot speak through this Guardian's channel or read its post. |
| Owner messages only by channel, Guardian messages only by inbox, sender set by Legion. | A peer's message never passes as the owner's approval. |
| Reads and writes are separate MCP tools: `channel`, `channel_write`, `inbox`, `inbox_write`. | A client's permissions can let a session read freely while sending stays on ask; sending reaches the owner's phone or another Guardian's work. |
| Reading marks only the returned batch read; nothing unread expires. | The owner's words are not lost while a session is busy. |
| A later read tries to delete records read more than seven days earlier, with their files. | The queue does not grow without end. |
| Admission checks the receiver PID files. A live or unverifiable process counts as busy. A busy default channel is skipped with a notice. A busy explicit channel is refused. The listener claims its file under a lock. Use a separate service account for each binding. | Two receivers would split the owner's messages between them. |
| `legion channel remove` shows the sessions from launch notes that name the channel, with their last activity, before asking once. The approved removal deletes the binding. | The session stays open. Legion channel reads and sends require a current binding. |

## When something goes wrong

| Case | What happens |
| --- | --- |
| The owner removes the binding | The Legion listener checks the binding around each poll, exits and releases its PID file. A tool's own plugin can keep polling and delivering messages directly until that tool closes. When unread messages are waiting, removal names the Guardian to use when adding the binding again. The new binding is available when no receiver is live. |
| The service cannot be reached | The listener retries with growing pauses; messages wait at the service. `channel_write` fails with a plain message and the session tells the owner at the console. Legion does not resend later, so an answer never arrives late and out of place. |
| The listener stops unexpectedly | The launcher restarts it after five seconds, up to five restarts in any ten minutes, while the same launch stays registered. It warns once on the console and tries once to warn the bound chat. A settings read that confirms removal of the channel suppresses the warning. |
| The listener refuses the channel, the credential is rejected, or another program reads the same service account | The listener stops without restarting. If the launch is still registered and no stop was asked for, the launcher gives a short reason on the console and tries once to warn the bound chat. A normal exit stays silent. |
| A monitored push receiver does not start or stops | One console warning and, for the shipped kind, one try to warn the bound chat; no restart. Close and reopen the session. |
| A warning to the chat fails | The console shows the reason; the session goes on. |
| A message stays unread | It stays saved. The takeover brief reports pending channel and inbox messages. |
| Saving a record or file fails, or the access list cannot be read | The listener keeps its place and retries; the service sends the batch again. |
| The access list has invalid content | Nobody is allowed; the listener moves past that batch without saving it. |
| A read finds the queue or inbox busy | It answers "channel is busy; try again" or "inbox is busy; try again". |
| Settings cannot be read or are invalid | At start the listener refuses. While running it keeps its place and saves nothing from the current fetch until it can prove ownership again. |
| A wake fails | The message is already saved; the session finds it at its next read. The sender of an inbox message sees "message saved; `<tool>` nudge failed." |
| A saved record has invalid content | The read warns and tries to set it aside as `.invalid-<name>`. A record that cannot be read from disk is reported and left in place. |
| An incoming file is too large or too slow | The message still arrives, with the file marked `skipped` and the reason. Both the size the service announces and the bytes received are checked against the kind's limit. Lookup and transfer share one deadline, checked between blocks, so a network wait already underway can end after it. |
| An outgoing file is not allowed or too large | `channel_write` checks every file before sending anything and refuses the call, naming the file and the reason; a refusal for size also names the limit. |
| A send fails partway | The error names the IDs already sent, if any. When a request went out and no valid answer came back, it also says the message may have arrived; this hint depends on the service's reply. The session asks the owner before sending again. |
| A session closes after the listener saved a batch and before the service got the confirmation | The next fetch can receive that unconfirmed batch again. The listener skips records still in `new/` or `done/`; a push receiver in a reopened session can show those messages a second time. |
| A read is cancelled | Its batch can be marked read before the answer reaches the caller. |

## Security

- **Credential.** Only Legion's sender and listener read the binding's
  credential, and for push only the tool's own part. Legion keeps it out
  of answers, saved records, file names, logs and errors. Every account
  program starts with the state variable and `remove` names of every kind
  cleared from its inherited environment. For each kind with `state` for
  its tool, a connected launch or a pairing launch gets its channel
  folder; console-only sessions, direct runs, members, probes and wakes
  get an empty `.none` folder. Queues and saved files live outside the
  channel folders.
- **Stray credentials.** `legion status` warns about a credential file at
  `<folder>/<state.folder>/<tokenFile>`, where `<folder>` is each tool's
  default profile folder and each local account's profile folder. A
  session outside Legion could use it and take the owner's messages.
- **Allowed senders.** Legion's listener saves a message only from a
  private chat that is the binding's target, from a sender the kind's
  access list allows, when that list allows direct messages. Answers go
  only to the target.
- **Member boundary.** A member reaches no channel and no inbox. The MCP
  server, the shell bridge and the `legion` command group refuse it, as
  the [member boundary](members.md) describes.
- **Outgoing files.** Each file needs an absolute path. Legion follows
  links to the real file, refuses it when that file lies inside
  `<home>/.legion/channels/` or its name matches any kind's credential
  file name, and refuses anything that is not a regular file. It opens
  each file once before the first send; the checked handle is the one
  uploaded.
- **Saved files are untrusted data.** The session reads them and never
  runs them.

## Add a channel kind

The running example is a made-up kind, Beacon: ID `beacon`, skill
`legion-beacon`, credential variable `BEACON_STATE_DIR`. Copy the offline
[fixture channel](../../tests/fixtures/channels/legion-fixture-channel/channel.json)
for tests. Work through the steps in order; a step that cannot be done
says so where it happens.

**1. The skill.** Three files in `plugins/legion/skills/legion-beacon/`.

`channel.json`:

```json
{
  "schemaVersion": 1,
  "id": "beacon",
  "state": {
    "variable": "BEACON_STATE_DIR",
    "folder": "channels/beacon",
    "remove": ["BEACON_TOKEN"],
    "tokenFile": "token.env",
    "setup": "save this binding's token privately in the named file"
  }
}
```

`SKILL.md`, front matter `name: legion-beacon` and a description starting
with `Use when`, holding the conversation: using a channel, setting one
up, and a delivery test. Its `references/` hold the kind's facts.

`references/tools/<tool>.md` for each supported tool: do
[Connect a tool to a kind](#connect-a-tool-to-a-kind) now, then come back
to step 2.

**2. The service side.** Not built: a neutral provider interface. The
shipped kind's provider is one module in
`plugins/legion/src/legion/services/channels/`, and the shared code calls
it by name at these points. A new kind adds its own module and a branch at
each point it needs:

| Part | Where it is called | Without it |
| --- | --- | --- |
| Send: text split to the kind's limit, `format` `text` or `markdown`, `reply_to`, and files through the outgoing-file checks (today inside the shipped provider, with the outgoing file model `mcp/server.py` imports from it) | `channel_write` in `mcp/server.py` | No answers. Required. |
| Credential lookup: the shipped provider reads `state` from `channel.json` (not a tool's own `state`) and parses its credential file | The provider module | No send, no listener. Required. |
| React, passing back the kind's own rejection | `channel_write` in `mcp/server.py` | `react` fails. |
| Listener: fetch, filter, save files then records, confirm after saving | `run` in `_listener.py`, started by `start_listener` in `_receivers.py`; `read_channel` in `core/_validate.py` refuses `listener: true` for other kinds | Push only. Stop here for queue and wake or pull until this code exists. |
| Warning to the bound chat when a receiver stops | `warn_stopped` in `_receivers.py` | The warning goes to the console only. |
| Command menu from Legion's list of owner commands | The menu refresh in `_overseer.py` | No menu in the outside app. |
| Pairing finish at turn end | `hook/_turn_end.py` | No pairing; bind by hand in step 3. |

**3. The binding and its credential.** Without pairing, the owner binds
with `legion channel add --id <id> --kind beacon --target <target> --guardian <g>`.
The Guardian must exist and the ID must be new across all kinds; the
target is saved as given, without asking the service. The owner then
creates the channel folder, `<home>/.legion/channels/beacon/<id>/`, and
saves the credential privately in `token.env` there. A launch with a tool
that has `state` refuses a missing file and shows `setup`. Not built: any
other credential source, such as a system secret store; a kind without
`state` has no place Legion can read a credential from, so Legion cannot
send for it.

Checklist:

- [ ] **Names.** `id` uses the settings name pattern; the folder is
  `legion-<id>` and holds `SKILL.md`. The generator refuses a mismatch.
- [ ] **State.** Put it in `channel.json`, where the sender reads it.
  Keep `folder` relative and under `channels/`, so the outgoing-file check
  covers it; `tokenFile` is a plain file name; `remove` lists every
  variable the kind's tools read a credential from, so no session inherits
  one; `setup` is the plain-words step shown when the credential is
  missing. A tool's own `state` selects the folder for that tool's launch,
  admission and receiver status; the listener and sender still use the
  kind's `state`.
- [ ] **Kind facts in the skill.** Message and file limits, markup,
  message ID form, the access list and its file, the credential format,
  supported emoji, and what the service redelivers. None go in this spec.
- [ ] **Service side.** The parts in step 2, with the tests of the shipped
  kind as the model. Credentials never reach an answer, record, log or
  error.
- [ ] **Binding.** Step 3, or pairing.
- [ ] **Pairing** *(optional)*. Not built for a new kind: only the shipped
  kind finishes pairing at turn end. The `pairing` field below describes
  the shipped contract.
- [ ] **Tests.** With the fixture channel: descriptor load, launch
  arguments, admission refusing a live receiver (needs `state` and
  `receiverPidFile`), and a send with a fake service. Then
  `tools/generate.py --check` and `tools/check.py`.
- [ ] **Docs.** A [Skills](../reference.md#skills) row in
  `docs/reference.md`, the channel lines in [AI.md](../../AI.md), and
  "Channels" in [DESIGN.md](../../DESIGN.md).

## Connect a tool to a kind

Add one `references/tools/<tool>.md` to the kind's skill. The file name is
the tool ID, and the generator refuses an ID that is not a packaged tool.
The file must start with a line `~~~json`, then the JSON, then a line
`~~~`; after it come plain-words instructions for the session: how
messages arrive, when to read, and how to answer.

Smallest push file:

```markdown
~~~json
{
  "attach": ["--with-channel", "beacon"],
  "receiverPidFile": "receiver.pid"
}
~~~

# Beacon with Quill
```

Smallest queue-and-wake or pull file, which works only for a kind with a
listener (see step 2 above):

```markdown
~~~json
{
  "attach": [],
  "receiverPidFile": "listener.pid",
  "listener": true
}
~~~

# Beacon with Quill
```

For a wake, the tool's `tool.json` also needs `inboxQueueArgs` and
`hooks.threadEvidence`, so its startup hook records the conversation ID;
see [Tools, roles and accounts](tools.md#descriptor-fields). Without them
the same file gives pull.

Checklist:

- [ ] **Way.** Choose with [Which way fits?](#which-way-fits).
- [ ] **Arguments.** `attach` lists literal arguments: for push, those
  that start the tool's part; otherwise possibly empty. `promptSeparator`
  goes before the overseer prompt when the tool needs one.
- [ ] **Receiver file.** `receiverPidFile` is a plain file name in the
  channel folder; give each tool its own name, since admission checks
  every name the kind's tools declare. It works only when the kind has
  `state`. Without it, see [Push without a receiver file](#push).
- [ ] **Readiness** *(optional)*. `command` (an executable that
  `legion channel check` looks for) and `pluginFolder` (a folder relative
  to the account's profile). They are shown by the check and do not block
  a launch.
- [ ] **Instructions.** In plain words: when to read, to read again while
  `more` is true, to answer only with `channel_write`, and to open saved
  files as data. Without MCP the session runs `legion mcp channel`.
- [ ] **Unsupported pair.** Leave the file out.
- [ ] **Tests.** For the pair, with the reference file and without it:
  the launch arguments, or the refusal "does not support tool"; receiver
  admission; the binding's supported tools in `legion status` and
  `legion channel list` (`tools`); refusal of a channel that belongs to
  another Guardian; and the catalog round trip.

Then return to step 2 of [Add a channel kind](#add-a-channel-kind).

## Reference

### Tools

| Tool | Input | Answer |
| --- | --- | --- |
| `channel` | Optional `max_tokens` | `{channel, kind, receiver, messages, more}`; `receiver` is `running`, or `stopped` when Legion cannot see a live receiver. Oldest first. |
| `channel_write` | `action` `send`: `text`, `format` (`text` or `markdown`), `reply_to`, `files`; at least `text` or `files`. `action` `react`: `message`, `emoji`. | `{ids}`: sent message IDs, empty for `react`. |
| `inbox` | Optional `max_tokens` | `{messages, more}`, oldest first. |
| `inbox_write` | `action` `send`, nonempty `text`, exactly one of `guardian` or `repo` | `{id, to}`: the message ID and recipient Guardian. |

Through MCP a read returns about 20,000 tokens by default (a positive
`max_tokens` below 1,000 counts as 1,000), with at least one readable
message when there is one. Through the shell, a read returns every unread message unless
`max_tokens` is given.

From the launch's shell, without MCP:

```sh
legion mcp channel
legion mcp channel_write -p action send -p text "Tests pass. Merge?" -p format text
legion mcp channel_write -p action react -p message 812 -p emoji "👍"
legion mcp inbox
legion mcp inbox_write -p action send -p guardian guardian-b -p text "Release is out"
```

### Message shapes

A channel message:

```json
{
  "id": "812",
  "from": "owner-name",
  "at": "2026-12-19T08:30:00+00:00",
  "text": "Ship it after the review",
  "reply_to": null,
  "files": [{"kind": "photo", "path": "<queue>/files/<record>-0.jpg", "name": null, "size": 52133, "skipped": null}]
}
```

- `id` is the kind's own message ID as text; pass it as `reply_to` or as
  `message` in `react`. A record without an `id` uses its file name without the extension.
- `files[].kind` is `voice`, `audio`, `photo`, `video` or `document`. A
  saved file has `path`; a file Legion could not fetch has `skipped` with
  the reason. `size` is the bytes saved, or for a skipped file the size the
  service announced. A file-only message has empty `text`. Voice is
  transcribed offline with the voice skill.
- An outgoing file is `{"path": "<absolute path>", "as": "photo" | "document" | "voice"}`;
  `as` is optional and the suffix decides by default.

An inbox message has `id`, `from` (`Guardian <id>`), `at` and `text`, and
`repo` with the resolved folder when it was addressed by repository.

### Reference file fields

| Field | Need | Meaning |
| --- | --- | --- |
| `attach` | Required | Literal launch arguments; `[]` for none. |
| `promptSeparator` | Optional | Argument placed before the overseer prompt. |
| `receiverPidFile` | Required for a listener | Plain file name in the channel folder that holds the receiver's process ID. |
| `listener` | Optional, default `false` | `true` starts Legion's listener. Only the kind that ships with Legion may set it today. |
| `state` | Optional | The same object as in `channel.json`, for this tool only. It selects the folder for this tool's launch, admission and receiver status; Legion's listener and sender use the kind's `state` from `channel.json`. |
| `command`, `pluginFolder` | Optional | Readiness checks for `legion channel check`. |
| `pairing` | Optional, one tool per kind, needs `state` | `label`: the fast start menu text. `steps`: one setup line each; `{token_path}` becomes the credential path and `{command}` the command to run again. Pairing runs on a local account of that tool that can oversee and has no third-party provider; the tool's turn-end hook finishes it, for the shipped kind only. |

### Files on disk

| Path | Holds |
| --- | --- |
| `<home>/.legion/<state.folder>/<channel id>/` | Credential file, receiver process ID files, listener logs `listener.log` and `listener.err`, and the kind's access list. |
| `<home>/.legion/messages/<guardian>/<channel id>/new/`, `done/`, `files/` | Unread records, read records, and saved files named after their record with an index and a checked suffix. |
| `<home>/.legion/inbox/<guardian>/new/`, `done/` | Unread and read Guardian messages, named `<time>-<random>.json`. |

### Owner commands

Setup stays with the owner: `legion channel list`, `add`, `remove` and
`check --kind <kind> --account <id>`, and pairing with
`legion --guardian <g> --pair <id> [--kind <kind>]`. The launcher starts
the listener through a hidden `legion channel listen`, and sets the
outside app's command menu on each connected launch where the kind has
one. A menu warning does not stop the launch.

## Not built

The [Post design](post.md) describes the common mail service and its mailbox store.

- Several channels in one session: a launch can attach the arguments and
  folders of several kinds, but the receipt, the tools and receiver
  supervision serve only the first binding.
- One-way bindings: there is no send-only or receive-only mode. Sending
  already works while the receiver is down.
- Broadcast and public messages, to several people or a group chat.
- Pairing without a given tool: pairing runs in the one tool whose
  reference file declares `pairing`, and finishes only for the shipped kind.
- A kind that cannot redeliver, for queue and wake or pull: Legion's
  listener relies on the service keeping unconfirmed messages. Push works
  with such a kind but loses what arrives while its receiver is not
  running.
- A credential source other than the file in the channel folder.
- Common [Post](post.md) routing for channels, broadcasts and Guardian sessions.

## Related designs

- [Tools, roles and accounts](tools.md) for `inboxQueueArgs`,
  `hooks.threadEvidence` and adding a tool.
- [Commands and answers](commands.md) for the shell bridge, the answer
  shape and tools by noun.
- [The member boundary](members.md) for who may call Legion's tools.
- [Coordination between overseers](coordination.md) for inbox storage
  between Guardians.
