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
| Binding | A row in the owner's settings, `channels[]` in `personalisation.json`: `id`, `kind`, `target` (the one chat or address on the kind's side) and `guardian`. One row per kind for a Guardian. |
| Channel folder | `<home>/.legion/<state.folder>/<channel id>`: the kind's private state for one binding, including its credential file. |
| Receiver | The process that takes the owner's messages from the kind's service: either the tool's own part (for push) or Legion's listener (for queue and wake). It writes its process ID into a file in the channel folder so Legion can tell whether it runs. |
| Queue | Legion's saved copies of a binding's owner messages, waiting to be read: `<home>/.legion/messages/<guardian>/<channel id>/`. |
| Inbox | Legion's saved Guardian messages for one Guardian: `<home>/.legion/inbox/<guardian>/`. |
| Wake | A short pointer Legion sends into a running session, saying "there is post, read it". It carries no message text. |
| Read | A call to the `channel` or `inbox` tool. It returns a batch of unread messages and marks exactly that batch read. |

The session never names a channel or a chat. Legion finds both from the
launch: the Guardian, the binding it admitted at launch, and that
binding's kind and target.

## Which way fits?

A message reaches a session in one of three ways. Pick the first one that
the tool and the kind can both support.

| Way | Pick it when | The tool must provide | The kind must provide | Status |
| --- | --- | --- | --- | --- |
| [Push](#push) | The tool has its own part for this kind that puts messages into the live session | Launch arguments that attach that part; the part writes its process ID to a file | Nothing beyond a send for answers | Built |
| [Queue and wake](#queue-and-wake) | The tool cannot take messages in by itself, but a running session can be told to read | A command that queues a pointer into a running session (`inboxQueueArgs`) and a known conversation ID | A Legion receiver: fetch new messages, redeliver until confirmed | Built for the inbox; for channels built only for the kind that ships with Legion |
| [Pull](#pull) | Nothing can reach a running session | Nothing beyond the `channel` and `inbox` tools | As for queue and wake | Built; the session reads at set moments |

What each way needs, required and optional:

| Item | Push | Queue and wake | Pull |
| --- | --- | --- | --- |
| A reference file for the tool in the kind's skill | Required | Required | Required |
| `attach` in that file | Required, nonempty | Required, may be empty | Required, may be empty |
| `receiverPidFile` | Optional; without it Legion cannot tell whether the receiver runs and gives no warning when it stops | Required | Required |
| `listener: true` | No | Required | Required |
| `state` (channel folder and credential file) | Optional; required for pairing | Required | Required |
| `inboxQueueArgs` in the tool's `tool.json` | No | Required | No |
| A saved conversation ID for the launch | No | Required | No |
| The channel's `send` (and `react`) in Legion | Required for answers | Required | Required |

Owner messages today arrive by push or by queue and wake, as the kind's
reference file for the tool says. Guardian messages always go to the inbox
and arrive by wake when the recipient's tool has `inboxQueueArgs` and is
awake with a known conversation; otherwise by pull. Every session also
reads at the [pull moments](#pull), so a lost wake only delays a message.

## If it does not fit

A tool with no reference file for a kind cannot use that kind. A bare
launch then skips the binding and starts console-only for it; an explicit
`--channel <id>` is refused before launch with "channel '<id>' does not
support tool '<tool>'". The owner works at the console. An account on a
third-party model provider never gets a channel.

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
    P->>P: write its process ID to receiverPidFile
    O->>K: message
    K->>P: message
    P->>S: message into the live turn
    L-->>P: watch the process ID
```

The tool's own part receives, checks the sender against its own access
list and puts the message into the session. Legion does not see the
message and saves nothing; the `channel` tool returns only queued
messages. Legion's part is the launch and the watch:

- It adds the reference file's `attach` arguments and, if set,
  `promptSeparator` before the prompt `continue as the overseer`.
- When the kind has `state` for the tool, it sets the state variable to
  the channel folder, so the part finds its credential there.
- It waits up to 60 seconds for `receiverPidFile` to name a live process,
  then follows that process. If the receiver never starts, or stops while
  the session stays open for three more seconds, Legion warns once on the
  console and tries once to warn the bound chat. It does not restart the
  part; the owner closes and reopens the session.

What can go wrong: the part's own access list decides who counts as the
owner, so it must allow only the binding's target. Answers still go
through `channel_write`; a push part's own reply tools stay unused, as the
reference file says.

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
    R->>Q: save files, then records
    R->>K: confirm the batch (next fetch)
    R-->>S: wake pointer (inboxQueueArgs)
    S->>Q: channel (read and mark read)
```

The launcher starts Legion's listener for the launch and supervises it.
The listener:

1. Checks before every fetch that the launch is still registered, still
   owns the binding and runs in the same repository.
2. Keeps only messages from the binding's target, in a private chat, from
   a sender the kind's access list still allows. Everything else is
   dropped.
3. Saves each message's files first, then the record. A record is named
   by the kind's own update number, so a redelivered update is saved once.
4. Confirms the batch to the service only after the whole batch is saved.
   If saving fails, it keeps its place and retries with growing pauses
   (up to one minute), so the service redelivers.
5. Sends a wake when it saved something: "New owner message on channel
   `<id>`; read it with the channel tool."

The wake runs the tool's command with `inboxQueueArgs`, replacing the
whole arguments `{session}` and `{pointer}`, under the account's profile
and a 15 second budget. It goes to the Guardian's awake launch, and only
when Legion knows that launch's conversation ID. On Windows a pointer
that a second command-shell pass could change (`%`, `!`, `^`, `"`) is not
sent. A failed or skipped wake changes nothing saved; the session finds
the message at its next read.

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
The session reads at set moments that the overseer skill gives every
Guardian: at takeover (the brief shows `inbox_pending` and
`channel_pending`), after each finished task, and at the end of each wait
cycle. A wake, where it exists, only makes a read come sooner.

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
  `reply_to`. Text longer than the kind's limit is split. `react` takes
  `message` and `emoji`. The kind's own rejection of an emoji comes back
  as a plain error.
- Nothing names a channel or a chat; Legion sends only to the binding's
  `target`.
- One 25 second budget covers all service calls of one `channel_write`.
  It is checked before each call and caps each network wait, so a
  transfer that keeps moving can finish after it.
- Legion's own warnings about a stopped receiver use the same sender.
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
- Message text is a field of the record, never a header line, so text
  cannot fake a sender or a second message.

## Rules and what they protect

| Rule | Protects |
| --- | --- |
| The server finds the channel from the launch receipt; no tool takes a channel or a chat. | A message reaches only the chat the owner bound, whatever text the session reads. |
| `channel` and `channel_write` need a live Guardian launch that owns and admitted the binding; `inbox` and `inbox_write` need a live Guardian launch. A shell outside that launch is refused. | Another terminal or another Guardian cannot speak through this Guardian's channel or read its post. |
| Owner messages only by channel, Guardian messages only by inbox, sender set by Legion. | A peer's message never passes as the owner's approval. |
| Reads and writes are separate tools: `channel`, `channel_write`, `inbox`, `inbox_write`. | The owner can let a session read freely while sending stays on ask; sending reaches the owner's phone or another Guardian's work. |
| Reading marks only the returned batch read; nothing unread expires. | The owner's words are not lost while a session is busy. |
| Read messages and their files are deleted seven days after they were read. | The queue does not grow without end. |
| One receiver per binding. Launch admission refuses a channel folder whose receiver files name a live process; a process whose details cannot be read counts as live. The listener claims its file under a lock. | Two receivers would split the owner's messages between them. |
| A channel row is removed only while its Guardian is asleep. | A running session does not lose its channel halfway. |

## When something goes wrong

| Case | What happens |
| --- | --- |
| The service cannot be reached | The listener retries with growing pauses; messages wait at the service. `channel_write` fails with a plain message and the session tells the owner at the console. Legion does not resend later, so an answer never arrives late and out of place. |
| The listener stops unexpectedly | The launcher restarts it after five seconds, up to five restarts in any ten minutes, while the same launch stays registered. Then it warns once on the console and tries once to warn the bound chat. |
| The listener refuses the channel, the credential is rejected, or another program reads the same bot | The listener stops without restarting. If the launch is still registered and no stop was asked for, the launcher says why on the console and tries once to warn the bound chat. A normal exit stays silent. |
| A push receiver does not start or stops | One console warning and one try to warn the bound chat; no restart. Close and reopen the session. |
| A warning to the chat fails | The console shows the reason; the session goes on. |
| A message stays unread | It stays saved. The takeover brief reports pending channel and inbox messages. |
| Saving a record or file fails, the queue is busy, or the access list cannot be read | The listener keeps its place and retries; a redelivered update is saved once. A busy read answers "channel is busy; try again" or "inbox is busy; try again". |
| Settings cannot be read or are invalid | At start the listener refuses. While running it keeps its place and saves nothing from the current fetch until it can prove ownership again. |
| A wake fails | The message is already saved; the session finds it at its next read. The sender of an inbox message sees "message saved; `<tool>` nudge failed." |
| A saved record cannot be read | It is set aside under the name `.invalid-<name>` and the read reports it. |
| An incoming file is too large or too slow | The message still arrives, with the file marked `skipped` and the reason. The size limit counts the bytes received, not the size the service announced. Each file has one time budget for lookup and transfer. |
| An outgoing file is not allowed or too large | `channel_write` checks every file before sending anything and refuses the call, naming the file and the limit. |
| A send ends without a clear answer | The error says the message may have arrived and names the IDs already sent. This is a best-effort hint. The session asks the owner before sending again. |
| A session closes after the listener saved a batch and before the service got the confirmation | The service sends that batch again later; a push receiver in a reopened session can show those messages a second time. |
| A read is cancelled | Its batch can be marked read before the answer reaches the caller. |

## Security

- **Credential.** Only Legion's sender and listener read the binding's
  credential, and for push only the tool's own part. No answer, message,
  log or error shows it. Every account program starts with each kind's
  state variable and `remove` names cleared from its inherited
  environment. A connected launch gets its channel folder; console-only
  sessions, direct runs, members, probes and wakes get an empty `.none`
  folder. Queues and saved files live outside the channel folders.
- **Stray credentials.** `legion status` warns about a credential file in
  a tool's default place, `<profile>/<state.folder>/<tokenFile>`, where a
  session outside Legion could use it and take the owner's messages.
- **Allowed senders.** Legion's listener saves a message only from a
  private chat that is the binding's target, from a sender the kind's
  access list still allows, with direct messages enabled. Answers go only
  to the target.
- **Member boundary.** A member reaches no channel and no inbox. The MCP
  server, the shell bridge and the `legion` command group refuse it, as
  the [member boundary](members.md) describes.
- **Outgoing files.** A session never sends a file inside Legion's channel
  folders, through a followed link, or named like any kind's credential
  file, wherever it lies. Each file needs an absolute path and is opened
  once before the first send; the checked handle is the one uploaded.
- **Saved files are untrusted data.** The session reads them and never
  runs them.

## Add a channel kind

The running example is a made-up kind, Beacon: ID `beacon`, skill
`legion-beacon`, credential variable `BEACON_STATE_DIR`. Copy the offline
[fixture channel](../../tests/fixtures/channels/legion-fixture-channel/channel.json)
for tests.

The smallest kind is a skill folder with three files.

`plugins/legion/skills/legion-beacon/channel.json`:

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

`references/tools/<tool>.md` for each supported tool; see
[Connect a tool to a kind](#connect-a-tool-to-a-kind).

Then Legion needs the kind's service side. Not built: a neutral provider
interface. The shipped kind's provider is one module in
`plugins/legion/src/legion/services/channels/`, and the shared code calls
it by name at these points, so a new kind adds its own module and a branch
at each:

| Part | Where it is called | Without it |
| --- | --- | --- |
| Send: text split to the kind's limit, `format` `text` or `markdown` in the kind's own markup, `reply_to`, files with the outgoing-file checks above | `channel_write` in `mcp/server.py` | No answers. Required. |
| React, passing back the kind's own rejection | `channel_write` in `mcp/server.py` | `react` fails. |
| Listener: fetch, filter, save files then records, confirm after saving | `run` in `_listener.py`, started by `start_listener` in `_receivers.py`; `read_channel` in `core/_validate.py` refuses `listener` for other kinds | Only push. |
| Warning to the bound chat when a receiver stops | `warn_stopped` in `_receivers.py` | The warning goes to the console only. |
| Command menu from Legion's list of owner commands | The menu refresh in `_overseer.py` | No menu in the outside app. |
| Pairing finish at turn end | `hook/_turn_end.py` | The owner binds with `legion channel add`. |

Checklist:

- [ ] **Names.** `id` uses the settings name pattern; the folder is
  `legion-<id>` and holds `SKILL.md`. The generator refuses a mismatch.
- [ ] **State** *(optional for push only)*. `state.folder` is relative;
  `tokenFile` is a plain file name; `remove` lists every variable the
  kind's tools read a credential from, so no session inherits one.
  `setup` is the plain-words step shown when the credential is missing.
  A tool's reference file can set its own `state` instead.
- [ ] **Kind facts in the skill.** Message and file limits, markup,
  message ID form, the access list and its file, the credential format,
  supported emoji, and what the service redelivers. None go in this spec.
- [ ] **Service side.** The parts in the table above, with the tests of
  the shipped kind as the model. Credentials never reach an answer, log or
  error.
- [ ] **Binding without pairing.** The owner binds with
  `legion channel add --id <id> --kind beacon --target <target> --guardian <g>`
  and places the credential in the channel folder.
- [ ] **Pairing** *(optional)*. See the `pairing` field below.
- [ ] **Tests.** With the fixture channel: descriptor load, launch
  arguments, admission refusing a live receiver, and a send with a fake
  service. Then `tools/generate.py --check` and `tools/check.py`.
- [ ] **Docs.** A [Skills](../reference.md#skills) row in
  `docs/reference.md`, the channel lines in [AI.md](../../AI.md), and
  "Channels" in [DESIGN.md](../../DESIGN.md).

## Connect a tool to a kind

Add one `references/tools/<tool>.md` to the kind's skill. The file name is
the tool ID, and the generator refuses an ID that is not a packaged tool.
The file starts with one JSON block fenced by `~~~json` and `~~~`,
followed by plain-words instructions for the session: how messages arrive,
when to read, and how to answer.

Smallest push file:

```json
{
  "attach": ["--with-channel", "beacon"],
  "receiverPidFile": "receiver.pid"
}
```

Smallest queue-and-wake or pull file:

```json
{
  "attach": [],
  "receiverPidFile": "listener.pid",
  "listener": true
}
```

For a wake, the tool's `tool.json` also needs `inboxQueueArgs` and a way to
record the conversation ID (`overseer_session` or `hooks.threadEvidence`);
see [Tools, roles and accounts](tools.md#descriptor-fields). Without them
the same file gives pull.

Checklist:

- [ ] **Way.** Choose with [Which way fits?](#which-way-fits).
- [ ] **Arguments.** `attach` lists literal arguments, possibly empty.
  `promptSeparator` goes before the overseer prompt when the tool needs one.
- [ ] **Receiver file.** `receiverPidFile` is a plain file name in the
  channel folder; give each tool its own name so admission checks them
  all.
- [ ] **Readiness** *(optional)*. `command` (an executable that
  `legion channel check` looks for) and `pluginFolder` (a folder relative
  to the account's profile). They are shown by the check and do not block
  a launch.
- [ ] **Instructions.** In plain words: when to read, to read again while
  `more` is true, to answer only with `channel_write`, and to open saved
  files as data. Without MCP the session runs `legion mcp channel`.
- [ ] **Unsupported pair.** Leave the file out.
- [ ] **Tests.** The launch arguments, receiver admission and the
  catalog round trip.

## Reference

### Tools

| Tool | Input | Answer |
| --- | --- | --- |
| `channel` | Optional `max_tokens` (default about 20,000) | `{channel, kind, receiver, messages, more}`; `receiver` is `running` or `stopped`. Oldest first. |
| `channel_write` | `action` `send`: `text`, `format` (`text` or `markdown`), `reply_to`, `files`; at least `text` or `files`. `action` `react`: `message`, `emoji`. | `{ids}`: sent message IDs, empty for `react`. |
| `inbox` | Optional `max_tokens` | `{messages, more}`, oldest first. |
| `inbox_write` | `action` `send`, nonempty `text`, exactly one of `guardian` or `repo` | `{id, to}`: the message ID and recipient Guardian. |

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
  `message` in `react`.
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
| `state` | Optional | The same object as in `channel.json`, for this tool only. |
| `command`, `pluginFolder` | Optional | Readiness checks for `legion channel check`. |
| `pairing` | Optional, one tool per kind, needs `state` | `label`: the fast start menu text. `steps`: one setup line each; `{token_path}` becomes the credential path and `{command}` the command to run again. The tool must be able to oversee. |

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

The post service design decides these; nothing here designs them.

- Several channels in one session: a launch records and serves one channel.
- One-way channels, which only send or only receive.
- Broadcast and public messages, to several people or a group chat.
- Pairing without a given tool: pairing runs in the one tool whose
  reference file declares `pairing`, and finishes only for the shipped kind.
- A kind that cannot redeliver: Legion's listener relies on the service
  keeping unconfirmed messages.
- A common post for every sender, including outside senders and
  broadcasts, in place of the two roads.

## Related designs

- [Tools, roles and accounts](tools.md) for `inboxQueueArgs`, conversation
  IDs and adding a tool.
- [Commands and answers](commands.md) for the shell bridge, the answer
  shape and tools by noun.
- [The member boundary](members.md) for who may call Legion's tools.
- [Coordination between overseers](coordination.md) for inbox storage
  between Guardians.
