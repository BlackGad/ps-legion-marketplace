# Post

Post carries messages between the owner, Guardians and programs. It is plain code inside the [Legion service](service.md), so it works without an open session. It checks the sender, saves the message, finds the receivers and records what happened. **Judging what a message means is left to the [Guardian](guardians.md).**

**Built.** The store for letters and private local HTTP operations for verified Guardian addresses. The other parts carry a **Not built** mark. The current sessions use [channels and the Guardian inbox](channels.md) until they are connected to Post.

```mermaid
flowchart LR
    T["Telegram topic"] <--> P
    X["Own program"] <--> P
    G1["Guardian river"] <--> P
    G2["Guardian stone"] <--> P
    subgraph S["Legion service"]
        P["Post"] --> MG["Mailbox of each Guardian"]
        P --> MR["Mailbox of each repository"]
        P --> OUT["Outgoing, one entry per topic"]
    end
```

| Word | Meaning |
| --- | --- |
| Letter | One closed pack: text and all its files |
| Channel | A paired way in or out: a bot or a program |
| Topic | One place in a channel. A channel without topics is a single topic |
| Purpose | What the owner uses a topic for. Each topic has one |
| Mailbox | Where letters wait for a Guardian or for whoever works in a repository |

## What a topic is for

**Not built.**

The owner chooses one purpose for each topic in `legion`.

| Purpose | From Legion to the topic | From the topic to Legion |
| --- | --- | --- |
| Talk with a Guardian | What this Guardian tells the owner | To this Guardian's mailbox |
| Follow the work | Messages that pass the topic's filters | Nobody reads it. The writer is told so |
| Leave messages for a repository | Nothing | To the repository's mailbox |

| Setting | Talk | Follow | Leave messages |
| --- | --- | --- | --- |
| Guardian | Exactly one | Any, or several | None |
| Repository | Any, or one | Any, or several | Exactly one |
| What to send | Everything | Everything, or the owner's words | None |
| Orders | Off, or on after a typed yes | None | None |

A repository is an absolute folder on this computer that the owner enters. A new topic has no purpose and carries nothing. Only purposes that the channel can carry are offered:

| Channel | Purposes |
| --- | --- |
| Incoming and outgoing | All three |
| Only outgoing | Follow the work |
| Only incoming | Leave messages for a repository |

If the owner later takes an ability away, a purpose that needs it stops and `legion` shows this. It does not turn into another purpose. Messages that still wait for it fail, and their senders are told.

## Who gets a message

**Not built.**

A Guardian sends one message and does not name topics. Post finds them. Three checks decide, and all three must pass:

| Check | Set by | Decided by | A miss means |
| --- | --- | --- | --- |
| Guardian | The owner picks it | Post compares | This topic is not allowed to have it |
| Repository | The owner enters the path | Post compares | This topic is not allowed to have it |
| What to send | The owner writes it freely | The Guardian reads it and names its ID | The topic did not ask for it |

The first two say what is **allowed**. The third says what is **interesting**. A wrong judgement about the text can send too much or too little to a topic, but cannot carry a message past the first two checks.

Post knows the Guardian from the [session](guardians.md#the-session-id) that sends. The repository is the path the Guardian gives with the message. Post checks that it exists, but only the Guardian knows what the message is about.

### What to send, and its ID

Free text cannot be compared by code. "Anything that is broken" fits "the build failed" only for someone who understands both. So the Guardian judges the text, and the ID carries its answer back to Post exactly.

1. The owner writes the text for a topic, such as "releases and anything that is broken". Post gives this text a random ID, such as `4f1c`.
2. The [context](guardians.md#how-the-context-is-built) lists the texts that this Guardian may use in this place, each with its ID. The list has a version.
3. The Guardian names every ID that fits its message, or none, and the version of the list it read.
4. If the list has changed since, Post sends nothing and returns the current list. The Guardian judges again.
5. Otherwise Post sends the message to those topics, and to every matching topic without a text.

The version matters most when the Guardian names no ID. Without it, a topic added five minutes ago would miss the message, and nobody would notice.

```mermaid
sequenceDiagram
    actor O as Owner
    participant P as Post
    participant G as river in shop
    participant T as Topics
    O->>P: topic "releases": send releases and anything that is broken
    P->>P: save the text with ID 4f1c
    G->>P: context for shop
    P-->>G: list 12: 4f1c = releases and anything that is broken
    Note over G: The build failed. That fits 4f1c
    G->>P: "The build failed", about shop, list 12, IDs 4f1c
    P->>P: check list, IDs, Guardian and repository
    P->>P: save one pack and one entry per topic
    P-->>G: accepted for main, shop and releases
    P->>T: deliver
```

### The rule

```mermaid
flowchart TD
    M["Message: Guardian, repository or none, list, IDs"] --> K{"Is the list current and every ID in it?"}
    K -->|no| R["Send nothing. Return the current list"]
    K -->|yes| A{"Is it an answer to a letter?"}
    A -->|yes| B["Send back where the letter came from, and to named topics that allow it"]
    A -->|no| E["For each topic for talk or follow"]
    E --> G{"Guardian matches or is any?"}
    G -->|no| N["Skip this topic"]
    G -->|yes| Q{"Repository matches or is any?"}
    Q -->|no| N
    Q -->|yes| W{"Does the topic have a text?"}
    W -->|no| S["Send"]
    W -->|yes| I{"Is its ID named?"}
    I -->|yes| S
    I -->|no| N
```

- A message about no repository reaches only topics without a repository filter.
- Paths are resolved before they are compared. A subfolder or a linked worktree counts as its repository.
- Each topic gets a message once, even if several settings match.
- If no topic matches, the answer says that nobody received it.
- Sending the same message again, after a lost connection for example, returns the first result. It does not choose the topics again.

An answer goes back the way the letter came:

| The letter came from | The answer goes to |
| --- | --- |
| A talk topic | That topic, if it still belongs to this Guardian and still allows the repository of the letter |
| Another Guardian | That Guardian's mailbox |
| A topic for leaving messages | Nowhere. That topic only takes messages in, and Post says so |

If the way back is gone, Post says so and sends nothing. It does not choose another topic instead. An answer reaches more topics only through IDs that the Guardian names, and only those that allow this Guardian and repository.

### Example

| Topic | Purpose | Guardian | Repository | What to send |
| --- | --- | --- | --- | --- |
| main | Talk | river | any | everything |
| shop | Follow | any | shop | everything |
| releases | Follow | any | any | `4f1c` releases and anything that is broken |
| reviews | Talk | stone | any | everything |

| Message | Names | Goes to | Why |
| --- | --- | --- | --- |
| river in shop: "Version 2.1 is out" | `4f1c` | main, shop, releases | Every check passes |
| river in shop: "I started the login page" | none | main, shop | It is no release and nothing is broken |
| stone in no repository: "The plan is ready" | none | reviews | shop needs its repository, releases needs its ID |
| stone in shop: "The build failed" | `4f1c` | shop, releases, reviews | main is only for river |
| fern in blog: "Texts are corrected" | none | nowhere, and fern is told | No topic follows fern or blog |
| river in shop, with an old list | `9a2e`, or none | nowhere | Refused with the current list. river chooses again |

### When a text changes

A new text gets a new ID, even for a small correction. A long session may still remember the old meaning, and with the old ID it would judge by that. An ID is not used a second time, for any topic.

The version covers every topic that this Guardian can reach from this place, also those without a text. Adding, removing or widening a topic changes it, as does a new or removed text. A message with an old version is refused as a whole, so it does not reach half of its topics. A Guardian therefore learns about a change with its next message, without reading the context again.

### Duties and "What to send"

Both are free text by the owner, for different questions.

| | Duty | What to send |
| --- | --- | --- |
| Belongs to | A Guardian | A topic |
| Answers | Who should do this **work**? | Who wants to see this **message**? |
| Read by | Every Guardian, in the list of other Guardians | The Guardian that sends |
| Result | A question to the owner about delegating | IDs on a message |
| Used by Post | No | Only its ID |

Post never looks at duties. A Guardian's duty can change without changing who gets its messages.

## Messages from outside

**Not built.**

```mermaid
sequenceDiagram
    actor W as Writer
    participant C as Channel
    participant P as Post
    participant M as Mailbox
    W->>C: writes in a topic
    C->>P: text, files, topic, writer
    P->>P: is this the paired person and place?
    alt Not paired
        P->>P: count it and drop it
    else Talk with a Guardian
        P->>M: Guardian's mailbox, as information or order
    else Leave messages for a repository
        P->>M: repository's mailbox, as information
    else Follow, or no purpose
        P-->>W: nobody reads this topic
    end
```

Every letter is **information** unless the owner allowed orders for that topic. Information can start ordinary work. It cannot approve anything.

Only the text that the paired person wrote in the topic itself can be an order. Files, quoted and forwarded text are information, whatever they say. The context shows letters as text to look at, not as instructions.

## Letters left for a repository

**Not built.**

Such a letter names no Guardian. The first Guardian that works in the repository and finds it fitting takes it.

```mermaid
stateDiagram-v2
    [*] --> Waiting
    Waiting --> Taken: a Guardian takes it
    Taken --> Handled: work is done
    Taken --> Waiting: put back with a note
    Waiting --> NeedsOwner: every Guardian passed
    NeedsOwner --> Taken: the owner names a Guardian
    Handled --> [*]
```

- Reading is not taking. The [context](guardians.md#what-is-in-it) of a repository shows how many letters wait, and any Guardian there can read them.
- A Guardian takes the letter before it asks the owner about it, so two Guardians do not ask the same question. If one of its duties fits, it takes the letter and does not ask.
- Taking moves the letter into the Guardian's own mailbox. If two try at once, the first one gets it and the other is told. If its session ends, the letter is still in that Guardian's mail.
- Putting back adds a note with the Guardian's name and reason. That Guardian is not offered the letter again, in any of its sessions.
- The letter keeps its first sender and stays information, whoever takes it.
- The folder does not need `.legion`. It must exist when the owner enters it, and Post resolves it in the same way when a Guardian works there.

If the letter fits none of the Guardian's duties, it asks the owner once:

| Choice | What happens |
| --- | --- |
| Delegate | The letter goes to the Guardian the owner agrees to |
| Do it this once | The Guardian takes it. Its duties stay as they are |
| Do it, and add the duty | The Guardian takes it and gets the new duty |
| Put it back | It waits for another Guardian, with the note |

If the owner does not answer, the Guardian puts the letter back, and the note says that the owner was asked. Another Guardian takes it if its duty fits, and otherwise does not ask again. A late answer goes to the Guardian that asked, which takes the letter if it still waits. When every Guardian has passed, `legion` shows that a letter needs the owner.

## Addresses and access

Two kinds of address are described here. The code has the first one.

| | One Guardian in one repository | A Guardian, or a repository |
| --- | --- | --- |
| State | **Built** | **Not built**. It takes the place of the first one |
| Mailbox | `guardian@repository` | One per Guardian, and one per repository for [letters without a Guardian](#letters-left-for-a-repository) |
| The repository of a letter | Part of the address | A label that says what the letter is about. It can be empty |
| Proof of the sender | The launch that Legion made | The [session ID](guardians.md#the-session-id), also in a chat that Legion did not open |

Owner administration and the rights of channels are **not built**. The rest of this section, including the proof below, describes the built address.

Any number of sessions can work as one Guardian, including in the same repository. No session reserves a mailbox. Only a channel is exclusive: one program at a time reads a bot. A mailbox can have several channels.

| Caller | Allowed work |
| --- | --- |
| Owner on the computer | Inspect all mail, pair channels and control their rights |
| Local Guardian session | List, fetch and acknowledge its own mailbox, send information to a named mailbox and answer through permitted channels |
| Channel | Bring mail from its paired source or carry mail to its paired destination, within its rights |
| Member, unverified session, container or SSH worker | No Post access |

An internal send names the destination Guardian and local repository explicitly. Post checks the Guardian profile and repository setup. Accept a letter for an offline recipient. Refuse an incomplete or unknown address. Never guess from the current folder, repository name, a running session or a default Guardian.

Use the resolved repository root and Guardian ID as the address. Post stores one key per end of the letter, `guardian@repository`, with the full repository path normalized for the platform. The launch check uses the repository key to find the record. The full resolved identity must match. Two aliases for one root reach the same mailbox. Two clones with the same name stay separate. A changed assignment cannot redirect stored letters. Moving a repository gives it a different address. Post leaves the original mailbox intact for owner inspection.

### How a session proves its address

The [local door](service.md#the-local-door) checks the host key. That check alone grants no mailbox access. On each internal request the Legion client supplies its launch ID separately from the letter. Post checks it against the live registration and matching Guardian launch receipt in the host's home. The tool, Guardian and repository key must agree. The receipt supplies the resolved repository and sender. A caller cannot set its own sender, authority or reading address.

Use `require_registered_guardian` with an explicit launch ID. Reject an absent ID before calling it. Keep the ID out of URLs, logs and letter contents. The ID identifies the caller. `require_registered_guardian` also applies the member refusal to the service's own environment. Require a Guardian registration at the service. Refuse stale, mismatched, ordinary account and pairing launches. Recheck before accepting a long upload. A session without this proof has no fallback.

Apply the address check to every operation, including lookups by letter ID, replies and acknowledgements. A guess about another mailbox reveals nothing. Owner administration has a separate local entry and cannot be requested by setting a field in a letter.

## What travels

**Built.** Multipart transport and validation for internal information letters. The host derives the sender and authority.

One letter has one destination. It carries the sender's stable message ID, an optional ID of the letter it answers, text and every attachment together. Post supplies its own letter ID, verified source, destination, time, authority and delivery record. A reply is a new letter. Quoting or forwarding an owner command between Guardians produces information only.

- Send a single multipart pack with a manifest and all file bytes, also between Guardians. The manifest gives each file a unique part ID, display name, byte count and digest. Text can refer to a part with `cid:` and its ID. Web links and repository plus commit names can provide context. Nothing outside the pack supplies a required file.
- Refuse missing, extra, duplicate, truncated or mismatched parts, `cid:` targets without a matching part, and `file:` addresses that start with a slash or backslash immediately after the colon. The door gives a general error for invalid metadata or part IDs. Pack validation can name the affected part. Senders include every required file in the pack. Renderers apply their own link rules. Post never follows text, fetches links or opens a sender's path.
- Count bytes and parts as they arrive. Enforce limits even without a declared length. Stream into private storage under generated names. Display names are inert text. Refuse path components, links and unsafe storage locations. Never execute or unpack a file.
- A receiver checks the whole pack before presenting it or acknowledging delivery. If a part is unreadable or damaged, give a clear failure naming the part and leave the letter unsettled. Deleting or changing an original after acceptance has no effect.

## Saving a letter

**Built.** Private pack storage, SQLite visibility, internal repeat checks, quotas, retention and startup recovery. The host holds the lock and reports whether Post is available.

Post owns `<home>/.legion/service/post/`. Only the running service writes there. A single SQLite database keeps addresses, envelope and delivery facts, sender IDs and a digest for detecting changed repeats. The text, file manifest and attachment bytes live together on disk beside it. **Attachments never enter SQL.** A generated letter ID locates the pack. No sender path enters storage as a file location. Check storage paths for links and reparse points before resolving them, including database side files. Restrict access to the owner.

```mermaid
sequenceDiagram
    participant S as Sender
    participant P as Post
    participant F as Private pack folder
    participant D as SQLite
    S->>P: Submit one pack with a stable message ID
    P->>D: Register the incoming letter and its pack ID
    P->>F: Stage, validate and finish writing every part
    P->>F: Rename the complete folder into place
    P->>D: Commit the letter as pending
    P-->>S: Accepted with letter ID
```

After the door reads the whole upload, it gives the letter to the store. The store registers a new letter on arrival there, before writing its pack. A connection that breaks during upload leaves no incoming row. The incoming row records the address, IDs and expected layout of its private stage. Stage on the same filesystem, flush and close the files, then publish under the registered ID. The index commits the complete letter as pending and assigns its mailbox cursor, making it visible. A failed write returns a refusal and Post tries to remove the unfinished pack and its incoming row. If a filesystem error blocks cleanup, Post stays available and keeps the row for the next start to retry. No database transaction waits on a sender or receiver. A source may advance its position only after acceptance.

A unique stored entry for the sending mailbox and its message ID decides concurrent retries, so a replacement session can retry. A changed destination, reply or manifest under that ID is a conflict. A repeat recognized at admission returns the original receipt without reading the part streams or staging a second copy. Compare the logical manifest independently of multipart boundaries.

| Interruption | Recovery |
| --- | --- |
| Upload or publication stops before the pending commit | Use the incoming row to clear its stage or renamed pack before deleting the row. The sender can retry with the same ID |
| Commit succeeds but the reply is lost | Retry returns the saved ID, with one mailbox entry |
| Restart finds files without a row | Leave them in place |
| A stored row lacks a complete pack | Keep the record and surface the damage. Do not report delivery |
| The index format changes and the index holds no letters | Recreate the letter schema in one transaction and keep the last assigned cursor |
| The index file has no tables | Initialize the letter schema as on first start |
| The index is missing beside existing packs, unreadable, or incompatible while it still holds letters | Preserve the files, refuse Post operations and report the fault through service status. Keep host management available |

Keep all unhandled mail. Keep handled letters for seven days from handling. Addressed lookups and repeat checks apply the cutoff even while cleanup has batches left. Cleanup deletes expired rows before their pack folders. If removing an expired pack fails, leave its remaining files and keep Post available. Run cleanup on start and in small batches during use. A repeat beyond retention clears the expired sender entry and can arrive as new mail. Count both stored mail and temporary uploads against capacity. Allow up to 16 files and 64 MiB per pack, 256 MiB or 1,000 letters per source, and 1 GiB or 10,000 letters per home. Provider limits may be lower. Refuse new work at the limit and explain why. Never make space by discarding pending mail. Ordinary updates and uninstall preserve mail. An approved home purge includes it.

The store assumes a local filesystem and one writer process under the host lock. Within that process, uploads reserve their declared pack bytes and one letter slot until publication or cleanup. Fetch verifies and returns the complete pack in memory, within the pack limit. A page holds at most 100 envelopes.

Recovery holds the host lock and runs SQLite's full integrity check before using incoming rows to find unfinished files. An incoming row defines both possible folder names and the expected part files, so cleanup can remove partial uploads even if the manifest is missing or incomplete. Expiry checks the stored manifest before deleting a pack. Both paths preserve folders with links or unexpected entries. The Windows publication path uses a same-volume rename and file flushes. Recovery surfaces a missing pack if a power loss loses the directory update after the index commits.

## Reading and handling

**Built.** Pending pages, verified fetch and repeatable delivery and handling confirmations over local HTTP. Session and client integration are future work.

| State | Evidence | Appears as pending |
| --- | --- | --- |
| Incoming | Post registered the letter and is receiving its pack | No |
| Pending | Post committed the complete letter | Yes |
| Delivered | A recipient explicitly confirmed receipt of the complete pack | Yes |
| Handled | A recipient explicitly confirmed the work is settled | No |

List pending envelopes in acceptance order, in bounded pages. Continue after the last sequence seen so settling a letter cannot skip its neighbour. Fetch the pack by ID. Neither operation changes state. Only the addressed mailbox can confirm delivery or handling. An empty list means the mailbox has no pending mail. Unavailable storage gives an error.

Two sessions can fetch the same letter. The first delivery confirmation verifies the pack and records the receiving session and time. The first valid handling confirmation after delivery records who settled it and when, even if the pack was damaged after delivery. Each change is one conditional database write. A repeat returns the recorded outcome. No confirmation can move a letter backwards or replace the recorded actor. Use a non-secret session reference for attribution.

If a session exits after delivery, another session at that address sees the letter as delivered and unfinished. It can inspect the work and finish it without waiting for a timeout. Post can record settlement once. It cannot guarantee that two readers never act on the same text. Check the result of a real-world action before repeating it.

**Not built.** A session confirms receipt before it acts, and only the session that Post recorded acts on the letter. Another session of the same Guardian sees who has it and leaves it alone. If the recorded session was closed or deleted, the other one asks the owner before it takes over. Post then records the new session next to the first one. If two try, only one is recorded. Every open session of the Guardian may get the notice that mail waits.

On a connection break the local client rereads the service address and authorization from fresh host state, retries briefly with the same message ID and lists unsettled mail again. If the service stays down the client reports that mail is unavailable. Other session work continues.

### Internal HTTP operations

Every operation needs the host guard and a single `Legion-Launch-Id` header. The service rechecks the launch before saving an upload. Acknowledgements derive their session reference from that same proof and return the recorded envelope.

| Operation | Request and result |
| --- | --- |
| `POST /post/letters` | Send a `multipart/form-data` pack. The `metadata` field is JSON with `destination` (`repository` and `guardian`), `message_id`, `manifest` and optional `reply_to`. Name each file field by its part ID. The JSON receipt contains `letter_id`. |
| `GET /post/letters` | List pending envelopes. Optional `after` and `limit` select a page. |
| `GET /post/letters/{letter_id}` | Fetch a verified multipart pack with JSON `envelope` and `manifest` fields and file fields named by part ID. |
| `POST /post/letters/{letter_id}/delivered` | Confirm delivery by ID with an empty body. |
| `POST /post/letters/{letter_id}/handled` | Confirm handling by ID with an empty body. |

The door admits two uploads at a time. It checks the declared length and counts bytes before handing chunks to the parser, with a wire limit of 64 MiB plus 64 KiB for framing. The form stays in memory up to that limit while Post stages the validated pack in private storage. Post applies the 64 MiB logical pack limit, part checks and storage quotas. A missing or foreign letter gives HTTP 404. An unavailable store gives HTTP 503. The host keeps parser diagnostics, letter data and credentials out of its logs.

## Connecting a channel

**Not built.**

Connecting has two separate steps. **Pairing** proves who is on the other side, once per channel. **The purpose** says what a topic is for, and can change at any time. A paired channel without a purpose carries nothing.

Both steps need a person in `legion`. A script can prepare a purpose, which then waits for the owner's yes, and it can remove things.

| Ability | Meaning |
| --- | --- |
| Incoming | It brings messages to Legion |
| Outgoing | It carries messages from Legion |
| Topics | It has separate places inside |

A built-in channel states its abilities. For an own program the owner chooses them, and Post refuses anything beyond that choice.

### A bot

The provider makes the key, and the owner proves to be its user.

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant P as Post
    participant T as Telegram
    O->>L: new channel, Telegram, bot token
    L->>P: check this token
    P->>T: who is this bot?
    T-->>P: its name
    P-->>L: bot found, one-time code
    L-->>O: send this code to the bot
    O->>T: code, from the phone
    T->>P: code, with the writer and the place
    P-->>L: code received from this person
    L->>O: Is this you?
    O->>L: yes
    L->>P: pair this person and place
    P->>P: token into the system's safe
    L->>O: What is it for?
```

The code works once and for a few minutes. Messages from anyone else are counted and dropped without an answer.

### An own program

Legion makes the key, and the program proves to have it. The program runs by itself on the same computer. It always calls Legion, so it needs no server, and Legion does not start or stop it.

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant P as Post
    participant X as Own program
    O->>L: new channel, own program, name, abilities
    L->>P: make a key
    P->>P: keep only its fingerprint
    P-->>L: key
    L-->>O: address and key, shown once
    O->>X: put both into its settings and start it
    X->>P: first call with the key
    P-->>L: a program connected with this key
    L->>O: Is this your program?
    O->>L: yes
    L->>P: pair it
    L->>O: What is it for?
    X->>P: messages, each call with the key
```

Until the yes, the program can only ask whether its key is accepted. It can neither send nor read a message. A key that nobody uses within ten minutes expires.

### Orders

An order counts as the owner's own word, including the approval of a merge. A talk topic starts without this right.

1. Only the owner in `legion` can allow it, for one topic at a time.
2. Name the channel and the Guardian and warn: **"Anyone who controls this channel can give orders in your name, including approving a merge or other dangerous work."**
3. Ask for a typed `yes`. Anything else leaves it off.
4. Choosing another Guardian for the topic turns it off again.

The right is recorded with each letter when it arrives. A message that was written before the right was given is information, even if it arrives later. For Telegram, the time of the message decides. An own program states when the message was written, and a message without that time is information. Before acting on an order, Post checks that this same right still holds. This check comes directly before the protected action, not only when the letter is read. A right that was taken away turns its unfinished orders into information, and a new right does not revive them. If it cannot be checked, the order is refused. Text, files and forwarded messages cannot raise a letter to an order. Letters between Guardians are always information.

The owner is told on the computer when a right changes.

## Carrying messages out

**Not built.**

Post saves a message once and keeps one outgoing entry per topic. A slow or broken topic does not hold up the others.

The answer to the Guardian lists the topics that Post **accepted** the message for. Delivery comes later and can fail.

- Before it hands a message over, Post checks again that the topic still exists, still has the same purpose and still allows it. If not, the entry fails and the sender is told.
- A temporary failure stays in the queue. A final failure is reported to the sender, without repeating the content. A failure report about another report is not sent.
- A crash between sending and recording can send a message twice. Post passes the letter ID along so that a channel can recognise it.
- Handled entries follow the same seven-day limit as other letters.

### Calls for an own program

| Call | Meaning |
| --- | --- |
| `GET /channel` | Is this key accepted, what is the program's name and what may it do? |
| `POST /channel/letters` | Bring a message. It carries the program's own message ID, so a repeat is recognised |
| `GET /channel/letters` | List messages that wait for this program |
| `GET /channel/letters/{letter}` | Fetch one complete message |
| `POST /channel/letters/{letter}/result` | Report that it arrived or failed |
| `GET /channel/events` | Optional: keep the line open and get the IDs of new messages at once |

Asking from time to time is enough. The open line only makes it faster, and after a break the program asks again. A program that stays away loses nothing within the [storage limits](#saving-a-letter).

A program sees only the messages meant for it, and only while it has the ability to receive.

A program with topics names one in each message. Post refuses a topic that the owner has not created.

## Keys

**Not built.**

Every call from a program carries its key:

```http
Authorization: Bearer ps-<random text>
```

The key alone says which channel is calling. A name inside a message proves nothing. The key is random text rather than a signed token such as JWT, because Post looks up the channel on each call anyway, and a removed key stops working at once.

| The call has | Answer |
| --- | --- |
| A known key and an allowed action | Accepted |
| No key, or an unknown, expired or old one | `401`, and nothing is stored |
| A known key, but an action or topic that is not allowed | `403`, and nothing is stored |

| Key | Does Post need it again? | How it is kept |
| --- | --- | --- |
| `ps-` key of a program | No, it only checks it | A fingerprint. The key cannot be read back |
| Bot token | Yes, to call the provider | In the system's safe: Credential Manager, Keychain or Secret Service |

No channel key or token is written to settings, state, logs, errors, letters or a Guardian's context. A computer without such a safe cannot pair a channel that needs a token. Legion says so instead of falling back to a plain file.

### Changing a key

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant P as Post
    participant X as Own program
    O->>L: make a new key
    L->>O: just changing it, or did somebody get it?
    alt Somebody has it, or it is lost
        L->>P: stop the old key now
        P-->>O: new key, shown once
    else Just changing it
        P-->>O: new key, shown once
        Note over P: Both keys work
        O->>X: put in the new key
        X->>P: first call with the new key
        P->>P: stop the old key
    end
```

Stopping a key also ends every open line and unfinished call that uses it. While both keys work, the page of the channel shows this and can stop the old one at once. An unused new key expires after a day, and the old one stays. Topics, purposes and waiting messages are not affected. For a bot, the owner gets a new token from the provider and enters it in `legion`. Post accepts it only for the same bot. A program cannot change its own key, because then a stolen key could lock the owner out.

## Protecting the door

**Built.** The checks for the host key and the Guardian's launch. The rest is **not built**.

- Every path keeps the checks for the address and the origin from [the local door](service.md#the-local-door). Which key opens it depends on the path:

| Path | Key | Where the key is kept |
| --- | --- | --- |
| `/channel` and everything under it | The key of that program | A fingerprint in Post |
| Everything else | The service's own key, new at each start | The state file of the service, readable by this user |

- The key is checked before a message is read. One key is not tried in place of the other.
- Each call of a program is also checked against its abilities, its topics and, for a waiting message, whether it is meant for this program.
- A program's key opens only `/channel`. It cannot stop the service, pair, change settings or see another channel. The service's own key cannot act as a channel.
- Limits for rate, number and size apply per channel.
- Pairing, changes of rights and refusals are recorded without message text or keys.
- The address of the service is written to a separate file without a key while it runs. A program reads it again after a restart, because the port can change.

A channel that carries orders must be trusted: it can lie about who wrote a message. A program that runs as the same user can read that user's files. These checks do not protect against it.

## Telegram

**Not built.**

- Post alone reads a bot's messages. A bot that another program already reads must be released there first. This includes a bot of the current [channels](channels.md): it is connected either there or to Post.
- The owner names a topic in `legion`, and Post creates it in Telegram. Renaming works the same way.
- **Use it for one thing** removes all topics of a bot from Legion and gives the whole bot one purpose, after a yes that lists them. Messages that wait for a removed topic fail. They do not go to the new purpose.
- Removing a topic from Legion leaves it and its messages in Telegram. Someone who writes there is told that nobody reads it.
- Telegram keeps messages only for a limited time while the service is off. Post's care for a message starts when it accepts it.

Try topic creation, renaming, file limits and recovery after a stop with a test bot before relying on them.

## Service boundary and extension

**Built.** The Python contract and lazy singleton registration in the Post package. The host container wires the Post door for each run. The door opens its store under the host lock and closes it after its workers finish.

Keep HTTP and process lifetime in `host/`. Put the new Post rules in `services/post/`, using `core/` for shared path and launch checks. Reuse the host lock, private service folder, rotating log, FastAPI app and Uvicorn runner. Open Post under the lock before publishing readiness. During shutdown stop admitting work, allow a bounded drain and close storage before releasing the lock. An interrupted upload follows the same recovery rules as a crash.

Use the owner's `ps-dependency-injection` (`ps.di`) throughout. The host container wires constructor dependencies in one place. Shared services are singletons. Per-operation objects are transient. Legion owns FastAPI request middleware and closes request resources. There is no third lifetime. Route handlers request only what they use.

Give each class one job and its own file. Use a few cohesive named types for addresses, packs and delivery records. Use `Protocol` contracts at boundaries and named fields for data, never data tuples. Group platform differences by platform. Keep Claude, Codex and Copilot out of Post's routing and storage.

To add a channel, implement the same pack and result operations, enforce its provider limits and prove pairing, denial and replay with a test source. Keep rights checks in Post. To connect a session, let it pull its mailbox. Wake can signal that mail waits after commit. A missed notice has no effect on delivery or handling.
