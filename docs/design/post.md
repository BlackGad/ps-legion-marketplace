# Post

Post carries messages between the owner, Guardians and programs. It is plain code inside the [Legion service](service.md), so it works without an open session. It checks the sender, saves the message, finds the receivers and records what happened. **Judging what a message means is left to the [Guardian](guardians.md).**

**Built.** The store for letters and private local HTTP operations for verified Guardian addresses. The other parts carry a **Not built** mark. The current sessions use [channels and the Guardian inbox](channels.md) until they are connected to Post.

In the examples, `shop` and `blog` are repositories. `river`, `stone` and `fern` are Guardians.

```mermaid
flowchart LR
    T["Channel from a skill"] <--> P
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
| Channel | A paired way in or out: a service that [a skill](#a-channel-from-a-skill) brings, or an own program |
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
| Guardian | Exactly one | Any, or chosen ones | None |
| Repository | Any, or one | Any, or chosen ones | Exactly one |
| What to send | Everything | Everything, or the owner's words | None |
| What comes in | None | None | The owner's words, or empty |
| Orders | Off, or on after a typed yes | None | None |

The owner enters a repository as an absolute folder on this computer. [One rule](guardians.md#which-repository-a-path-belongs-to) finds the repository that it belongs to, and `legion` shows the result before it saves. A folder without a repository is refused.

**What to send** and **What comes in** are the same kind of free text, one for each direction. For the first, the sending Guardian judges [what fits](#what-to-send-and-its-id). The second, such as "issues in code", stands on every letter from this topic, and the Guardian that [looks at the letter](#who-takes-a-letter) compares it with its duties. Post never drops a letter because of it.

**Any** and **nothing chosen** are different. When the last chosen Guardian or repository of a topic is gone, the topic stops until the owner chooses again. It does not become "any". A topic whose repository folder no longer exists stops too.

A new topic has no purpose and carries nothing. Only purposes that the channel can carry are offered:

| Channel | Purposes |
| --- | --- |
| To Legion and from Legion | All three |
| Only from Legion | Follow the work |
| Only to Legion | Leave messages for a repository |

If a capability goes away later, a purpose that needs it stops and `legion` shows this. Messages that still wait for it fail.

## Who gets a message

**Not built.**

A Guardian sends one message and does not name topics. Post finds them. Three checks decide, and all three must pass:

| Check | Set by | Decided by |
| --- | --- | --- |
| Guardian | The owner picks it | Post compares |
| Repository | The owner enters the path | Post compares |
| What to send | The owner writes it freely | The Guardian reads it and names its ID |

The first two say what is **allowed**. The third says what is **interesting**. A wrong judgement about the text cannot carry a new message past the first two checks. A reply has [its own way back](#the-way-back).

Post knows the Guardian from the [session](guardians.md#the-session-id) that sends. The repository is the path the Guardian gives with the message. Post finds the repository of that path and refuses a folder without one, but only the Guardian knows what the message is about.

### What to send, and its ID

Free text cannot be compared by code. "Anything that is broken" fits "the build failed" only for someone who understands both. So the Guardian judges the text, and the ID carries its answer back to Post exactly.

When the owner writes a text for a topic, Post gives it a random ID, such as `4f1c`. The [context](guardians.md#how-the-context-is-built) lists the texts that this Guardian may use in this place, each with its ID, and the version of the list. With each message the Guardian names that version and every ID that fits, or none.

```mermaid
sequenceDiagram
    actor O as Owner
    participant P as Post
    participant G as river in shop
    participant T as Topics
    O->>P: topic "releases": send releases and anything that is broken
    P->>P: save the text with ID 4f1c
    G->>P: context for shop
    P-->>G: 4f1c = releases and anything that is broken, list a7d3
    Note over G: The build failed. That fits 4f1c
    G->>P: "The build failed", about shop, list a7d3, IDs 4f1c
    P->>P: not seen before, list is current
    P->>P: save the receipt and one entry per topic together
    P-->>G: accepted for main, shop and releases
    P->>T: deliver
```

The version is a fingerprint of the Guardian, the place and every topic that this Guardian can reach from there, with its filters and text ID. The place is a repository or none, so a version for shop is not accepted for a message about blog. One version covers all pages of a long list and stands at the end of the last one. A list without any text has a version too.

The version matters most when the Guardian names no ID. Without it, a topic added five minutes ago would miss the message, and nobody would notice.

### The rule

```mermaid
flowchart TD
    M["Message: its own ID, Guardian, repository or none, list, text IDs"] --> D{"Seen this message before?"}
    D -->|yes| F["Return the first result"]
    D -->|no| K{"Is the list current and every ID in it?"}
    K -->|no| R["Send nothing. Return the current list"]
    K -->|yes| A{"Is it a reply to a letter?"}
    A -->|yes| B["Save it and queue it for its way back and the named topics"]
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
- If no topic matches, the answer says that nobody received it.
- A letter to a named Guardian needs no list.

**Sending is one step.** Post saves the receipt and all destinations in one transaction, so a stop cannot leave half of them. A refused message saves nothing.

The Guardian gives each new message an ID and uses it again only to repeat that message, for example after a lost connection. Post then returns the first result. If the text, files, repository or the letter that it answers differ, Post refuses the repeat. The list and the text IDs may differ.

### The way back

A reply goes back the way the letter came:

| The letter came from | The reply goes to |
| --- | --- |
| A talk topic | That topic, unless it has [changed](#when-a-topic-changes) since or the owner gave the letter to another Guardian |
| Another Guardian | That Guardian |
| A topic for leaving messages | Nowhere. That topic only takes messages in |

The repository that the reply is about does not matter: who asks about blog in the shop topic gets the reply there. A reply reaches more topics only through IDs that the Guardian names, and only those that allow this Guardian and repository.

Without a way back, Post sends nothing and tells the session. The session can write what it did in the [note of the letter](#the-life-of-a-letter) or tell the owner with an ordinary message.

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

A new text gets a new ID, even for a small correction, and no ID is used twice. A long session may still remember the old meaning, and with the old ID it would judge by that. Each change of a topic or a text also changes the version, so a Guardian learns about it with its next message.

### Duties and "What to send"

Both are free text by the owner, for different questions.

| | Duty | What to send |
| --- | --- | --- |
| Belongs to | A Guardian | A topic |
| Answers | Who should do this **work**? | Who wants to see this **message**? |
| Read by | Every Guardian, in the list of other Guardians | The Guardian that sends |
| Result | A question to the owner about delegating | IDs on a message |
| Used by Post | No | Only its ID |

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
    else Written before the topic changed
        P-->>W: This topic changed. Please send it again.
    else Talk with a Guardian
        P->>M: Guardian's mailbox, as the owner's word or an order
    else Leave messages for a repository
        P->>M: repository's mailbox, as information, with What comes in
    else Follow, stopped or no purpose
        P-->>W: nobody reads this topic
    end
```

Post gives each letter one of three levels:

| Level | What gets it | Starts ordinary work | Answers a question about ordinary work | Approves what only the owner may |
| --- | --- | --- | --- | --- |
| Information | Letters between Guardians, letters for a repository and letters that the owner gave to another Guardian. In every letter also files, quotes and forwarded text, except the owner's own voice message | Yes | No | No |
| Owner's word | The paired person's own text in a talk topic | Yes | Yes | No |
| Order | The same text, when the owner allowed [orders](#orders) for the topic | Yes | Yes | Yes |

- **Ordinary work** includes delegating, replying to a letter, adding a duty or creating `.legion`.
- Giving, putting back or deleting a [letter that needs the owner](#letters-that-need-the-owner) takes the owner's word or an order. Information cannot start it.
- **Only the owner may approve** to merge, release, install, delete anything else or spend.
- Pairing, rights and deleting sessions stay in the console. No letter can do them.
- The owner's voice message counts the same as typed text, also as an order. The Guardian writes back what it heard.
- A yes counts only for the question that it answers, and an approval only for the action that the question or the order names.
- **When the Guardian is not sure what the owner means, it asks again and offers one phrase for each action.** The phrases sound completely different from each other, so a bad recording cannot turn one into another. They are in the owner's language. "Not sure" includes an unclear recording, words whose opposite sounds almost the same, and an answer that fits more than one open question.

```text
Owner:  (voice, noisy) ... merge it
river:  I am not sure I heard you right.
        To merge shop 7, say: green mountain
        To leave it, say: stop
```

Post adds a repository to each letter from a topic: the one of the topic, otherwise the one of the message that the owner replies to, otherwise none. It says what the letter is probably about. It does not decide what [an order](#orders) can approve.

### When a topic changes

A topic changes when its Guardian, repository, purpose or pairing changes. This cuts it off from everything before:

- A message written before the change is not delivered, and neither is a reply to a message from before it. Post tells the writer: "This topic changed. Please send it again."
- The right to orders ends.
- A letter that has already arrived stays where it is, but it has no way back through this topic.

A channel from a skill gives the time when the provider says the message was written. An own program states the time. Post refuses its message if the time is missing or more than a minute in the future, because two clocks can differ a little. For a time up to a minute ahead, Post counts the time of arrival instead. If the topic changed or got the right to orders less than a minute before that arrival, Post counts the message as written before it.

### Which session gets the notice

**Built** for the [current channels](channels.md) and Guardian inbox. A busy default channel stays with the session using it. An explicit request for that channel is refused. A channel message wakes the launch that received it when its tool supports waking and its conversation ID is known. That launch can read the channel's queue. For a Guardian letter, Legion tries the most recently active recipient session with a launch note, a supported tool and a known conversation ID. It tries the next window or session when a wake fails. The Post routing rules below are **not built**.

A Guardian can have several sessions. Post records the sending session with each outgoing message, and a message in a topic shows the title of that session, or its short ID.

| Letter | Session to notify |
| --- | --- |
| A reply from the owner or a Guardian | The one that sent the message it answers |
| Another message in a talk topic | The one of this Guardian that wrote last in that topic |
| Any other letter to a Guardian | Every open session of that Guardian |
| A letter for a repository | Every open session that [works there](#who-takes-a-letter) |

If there is no last writer, or the named session is closed, unknown or outside the current address, use the rule for that address. A notice only shows the letter. The session still [takes it](#who-takes-a-letter), so a lost notice loses nothing.

If Post no longer keeps the message being answered, first check whether it belonged to this topic since its last change. If it did not, or Post cannot tell, send nothing to a session and tell the writer “This topic changed. Please send it again.” Otherwise count the reply as “another message” and say so in the letter. A bare answer such as “yes” answers nothing, and the session asks again and offers [one phrase for each action](#messages-from-outside).

## The life of a letter

**Not built.**

Letters are for Guardians. The owner rarely needs to look at them.

```mermaid
stateDiagram-v2
    [*] --> New
    New --> Taken: a session takes it
    Taken --> New: put back, given away, or its session is deleted
    Taken --> Done: the work is finished
    New --> Done: the owner deletes it
    Taken --> Done: the owner deletes it
    Done --> [*]: after three days
```

| State | Meaning |
| --- | --- |
| New | It waits for a Guardian. Nobody has to be running, and it does not expire |
| Taken | One session works on it. Post keeps the session, its conversation and the time. The mark has no time limit and needs no renewal |
| Done | The work is finished, or the owner deleted the letter. A short note can say how, such as "nothing to do". Post keeps the whole letter with its files for [three days](#looking-back) |

### Who takes a letter

```mermaid
sequenceDiagram
    participant P as Post
    participant A as river, session 7c1e
    participant B as fern, session e94a
    P-->>A: new letter for shop: "issues in code", first line
    P-->>B: new letter for shop: "issues in code", first line
    Note over A: fits my duty "developer"
    A->>P: take 101a
    P-->>A: the whole letter with its files
    B->>P: take 101a
    P-->>B: already taken by river
    A->>A: does the work
    opt the sender needs to know
        A->>P: reply to 101a
    end
    A->>P: done with 101a, "search fixed"
```

- **Post decides who sees a letter.** A letter for river is seen by the sessions of river. If it names a repository too, that only says what it is about. A letter left for `shop` is seen by every session that works there. A session works in a repository once it has read its [context](guardians.md#what-is-in-it).
- **The Guardian decides whether it fits.** Looking at a letter changes nothing. For a letter to a repository the Guardian compares the text, and What comes in if there is any, with its duties. A letter to the Guardian itself needs no such check.
- **Taking is one write.** The first session gets the letter. The next one is told who has it. If the same session takes it again, it gets the letter again.
- **A letter that fits no duty stays new.** If a Guardian thinks that it should act anyway, it takes the letter and [asks the owner](guardians.md#finding-the-right-guardian).
- A Guardian that leaves a letter for a repository can add one line that says what it is, in the way of What comes in.

### Finishing it

The [context](guardians.md#what-is-in-it) of a session lists the letters it took and did not finish. A session reads its context when it starts, after its conversation was compacted and regularly in between. So it sees them after a crash too. The list says: check first whether the work is already done. Post cannot know that.

- **Done is separate from a reply.** Most letters need no reply. A reply is a new letter that names the one it answers. It is marked as a reply, and nobody has to answer it.
- **A session that nobody opens again** leaves its letters taken. The other sessions of this Guardian see them with that session and its last activity. Each of them can put a letter back, and so can the owner. Then it is new, and anyone who sees it can take it.
- **Deleting a session** puts its unfinished letters back: a taken letter whose session no longer exists is new.
- **Only the session that has a letter can finish it.** Another one is told who has it. After a pause, a session looks whether it still has the letter before it replies or finishes. The letter may have been put back or given to someone else.
- **A session can have [several conversations](guardians.md#one-session-several-accounts).** The list names the one that took each letter and its last activity. If another conversation is still active, leave the letter to it.
- **A letter that is not taken, or not done, for a day** [needs the owner](#letters-that-need-the-owner).

### Letters that need the owner

| A letter needs the owner when | Reason shown |
| --- | --- |
| Nobody took it for a day | Waiting since yesterday |
| It was taken a day ago and is not done | Taken by river, last active 2 days ago |
| It has no receiver | Choose a Guardian |
| Its Guardian or folder is gone | moss is deleted |

`legion` shows their number beside [Inbox](console.md#interactive-pages). The [context](guardians.md#what-is-in-it) of every Guardian says how many there are, with their IDs and nothing about their contents. The Guardian mentions it once, in the place where it talks with the owner, and again when an ID is there that it has not mentioned. If no session is open, the letters wait.

The owner can then ask any Guardian, in any session:

```text
River:  2 letters in the Inbox need you.
You:    What is in there?
River:  1. For blog: "The search shows old results". Waiting since yesterday
        2. For Moss: "Look at the pictures". Moss is deleted
You:    Give the first one to Stone and delete the other
```

- Any Guardian can list these letters, also those for others: sender, receiver, first line and reason. It opens the text when the owner asks for it.
- It finds [finished letters](#looking-back) in the same way.
- On [the owner's word](#messages-from-outside), it gives a letter to a Guardian, puts it back or deletes it. Inbox offers the same. A letter alone cannot ask for this.
- A letter that the owner gives to another Guardian becomes information and loses its way back through the source topic. Post keeps its original sender and address for repeat checks.

### Looking back

Three days after a letter is done, Post deletes it with its text, files and record. There is no longer history, so storage does not grow with every letter. Letters that are not done stay as long as they need.

Within these days the owner can find a finished letter by date, Guardian and repository, in [Inbox](console.md#interactive-pages) or by asking any Guardian. It shows:

- the text and every file as it arrived. Post compares a file with its digest and says whether it is still the file that the sender sent
- who took it and when, who finished it, and the note
- the reply, if there was one

So the owner can see whether a file was already broken when it arrived or went wrong later. Looking back changes nothing. The owner can delete a finished letter before the three days are over, for example a very large one. `legion` can also delete all finished letters at once. A Guardian cannot do that. After such a deletion Post keeps only the message ID and the time until the three days are over, so that it still recognises a repeat. To have the work done again, the owner asks a Guardian to send it as a new letter.

## Addresses and access

| | One Guardian in one repository | A Guardian, or a repository |
| --- | --- | --- |
| State | **Built** | **Not built**. It takes the place of the first one |
| Mailbox | `guardian@repository` | One per Guardian, and one per repository for [letters without a Guardian](#who-takes-a-letter) |
| The repository of a letter | Part of the address | A label that says what the letter is about. It can be empty |
| Proof of the sender | The launch that Legion made | The [call ID](guardians.md#the-session-id) of the session, also in a chat that Legion did not open |

Owner administration and the rights of channels are **not built**. The rest of this section, including the proof below, describes the built address.

Any number of sessions can work as one Guardian, including in the same repository. No session reserves a mailbox. Only a channel is exclusive: one reader at a time takes the messages of a channel. A mailbox can have several channels.

| Caller | Allowed work |
| --- | --- |
| Owner on the computer | Inspect all mail, pair channels and control their rights |
| Local Guardian session | List and fetch letters of its own mailbox, confirm their delivery and handling, send information to a named mailbox and reply through permitted channels. **Not built.** List the [letters that need the owner](#letters-that-need-the-owner) and [finished letters](#looking-back), and change the first on the owner's word |
| Channel | Bring mail from its paired source or carry mail to its paired destination, within its rights |
| Member, unverified session, container or SSH worker | No Post access |

An internal send names the destination Guardian and local repository explicitly. Post checks the Guardian profile and repository setup. Accept a letter for an offline recipient. Refuse an incomplete or unknown address. Never guess from the current folder, repository name, a running session or a default Guardian.

Use the resolved repository root and Guardian ID as the address. Post stores one key per end of the letter, `guardian@repository`, with the full repository path normalized for the platform. The launch check uses the repository key to find the record. The full resolved identity must match. Two aliases for one root reach the same mailbox. Two clones with the same name stay separate. A changed assignment cannot redirect stored letters. Moving a repository gives it a different address. Post leaves the original mailbox intact for owner inspection.

### How a session proves its address

The [local door](service.md#the-local-door) checks the host key. That check alone grants no mailbox access. On each internal request the Legion client supplies its launch ID separately from the letter. Post reads the Guardian launch note in the host's home. The note supplies the resolved repository and sender. A caller cannot set its own sender, authority or reading address.

Use `require_registered_guardian` with an explicit launch ID. Reject an absent ID before calling it. Keep the ID out of URLs, logs and letter contents. The ID identifies the caller. `require_registered_guardian` also applies the member refusal to the service's own environment. Require a Guardian registration at the service. Refuse stale, mismatched, ordinary account and pairing launches. Recheck before accepting a long upload. A session without this proof has no fallback.

Apply the address check to every operation, including lookups by letter ID, replies and acknowledgements. A guess about another mailbox reveals nothing. **Not built.** The [letters that need the owner](#letters-that-need-the-owner) and [finished letters](#looking-back) are the exceptions. Owner administration has a separate local entry and cannot be requested by setting a field in a letter.

## What travels

**Built.** Multipart transport and validation for internal information letters. The host derives the sender and authority.

One letter has one destination. It carries the sender's stable message ID, an optional ID of the letter it answers, text and every attachment together. Post supplies its own letter ID, verified source, destination, time, authority and delivery record. A reply is a new letter. Quoting or forwarding an owner command between Guardians produces information only.

- Send a single multipart pack with a manifest and all file bytes, also between Guardians. The manifest gives each file a unique part ID, display name, byte count and digest. Text can refer to a part with `cid:` and its ID. Web links and repository plus commit names can provide context. Nothing outside the pack supplies a required file.
- Refuse missing, extra, duplicate, truncated or mismatched parts, `cid:` targets without a matching part, and `file:` addresses that start with a slash or backslash immediately after the colon. The door gives a general error for invalid metadata or part IDs. Pack validation can name the affected part. Senders include every required file in the pack. Renderers apply their own link rules. Post never follows text, fetches links or opens a sender's path.
- Count bytes and parts as they arrive. Enforce limits even without a declared length. Stream into private storage under generated names. Display names are inert text. Refuse path components, links and unsafe storage locations. Never execute or unpack a file.
- A receiver checks the whole pack before presenting it or acknowledging delivery. If a part is unreadable or damaged, give a clear failure naming the part and leave the letter unsettled. Deleting or changing an original after acceptance has no effect.

### Size and number of files

**Not built.** The limits [described below](#saving-a-letter) are built today.

Legion sets no limit for the size of a file, their number or the size of a letter with its files.

- A video of several gigabytes is an ordinary case. Files go directly to disk and from there to the reader, piece by piece. Legion does not hold a whole file in memory.
- A transfer has no time limit as long as data still moves.
- An upload that breaks starts again, and Post keeps nothing of it.
- If the disk is full, Post refuses the letter, says so and removes what already arrived. It does not delete waiting mail to make room.
- A channel can have a limit of its own, and nobody has to enter it in Legion. For a file that is too large the channel answers `failed` with the reason, and the Guardian sees it. For a file that comes in, the channel tells the writer itself.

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

**Not built.** An update does not convert stored mail. If the new version stores mail in another way and letters that are not done or outgoing entries wait, the update stops before it changes anything and names them. The owner runs it again when none is left. The update deletes letters that are done, finished entries and the receipts that recognise a repeat. So a message written before such an update is not an order.

**Not built.** Letters that are done stay for [three days](#looking-back). The store uses seven today.

**Built.** Keep all unhandled mail. Keep handled letters for seven days from handling. Addressed lookups and repeat checks apply the cutoff even while cleanup has batches left. Cleanup deletes expired rows before their pack folders. If removing an expired pack fails, leave its remaining files and keep Post available. Run cleanup on start and in small batches during use. A repeat beyond retention clears the expired sender entry and can arrive as new mail. Count both stored mail and temporary uploads against capacity. Allow up to 16 files and 64 MiB per pack, 256 MiB or 1,000 letters per source, and 1 GiB or 10,000 letters per home. Provider limits may be lower. Refuse new work at the limit and explain why. Never make space by discarding pending mail. Ordinary updates and uninstall preserve mail. An approved home purge includes it.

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

Open means pending or delivered.

List pending envelopes in acceptance order, in bounded pages. Continue after the last sequence seen so settling a letter cannot skip its neighbour. Fetch the pack by ID. Neither operation changes state. Only the addressed mailbox can confirm delivery or handling. An empty list means the mailbox has no pending mail. Unavailable storage gives an error.

Two sessions can fetch the same letter. The first delivery confirmation verifies the pack and records the receiving session and time. The first valid handling confirmation after delivery records who settled it and when, even if the pack was damaged after delivery. Each change is one conditional database write. A repeat returns the recorded outcome. No confirmation can move a letter backwards or replace the recorded actor. Use a non-secret session reference for attribution.

If a session exits after delivery, another session at that address sees the letter as delivered and open. It can inspect the work and finish it without waiting for a timeout. Post can record settlement once. It cannot guarantee that two readers never act on the same text. Check the result of a real-world action before repeating it.

**Not built.** [New, taken and done](#the-life-of-a-letter) take the place of pending, delivered and handled. The first session that takes a letter is the only one that works on it, and a letter can be put back. [Notices](#which-session-gets-the-notice) point sessions to mail.

Test two sessions taking the same letter at once: one gets it and the other is told who has it. Test a session that ends with an unfinished letter and finds it in its context, a letter that is put back and taken by another session, and a deleted session whose letters become new.

**Built.** On a connection break the local client rereads the service address and authorization from fresh host state, retries briefly with the same message ID and lists unsettled mail again. If the service stays down the client reports that mail is unavailable. Other session work continues.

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

Connecting has two separate steps. **Pairing** proves who is on the other side, once per channel. **The purpose** says what a topic is for, and can change at any time.

Both steps need a person in `legion`. A script can prepare a purpose, which then waits for the owner's yes. It can also remove a whole topic, channel or right. It cannot remove a filter or a text, because that would make a topic wider.

### Capabilities

What a channel can do is one piece of JSON:

| Channel | Who sets it | Can the owner change it? |
| --- | --- | --- |
| From [a skill](#a-channel-from-a-skill) | The manifest `channel.json` of the skill | No. The pages only show it |
| [Own program](#an-own-program) | The owner, when connecting it | Yes, at any time on the page of the channel |

```json
{
  "capabilities": {
    "toLegion": ["text", "files", "menu"],
    "fromLegion": ["text", "files", "emojis"],
    "modes": ["simple", "topics"]
  }
}
```

| Group | Can hold | Meaning |
| --- | --- | --- |
| `toLegion`: what the channel brings | `text` | Messages |
| | `files` | Files, pictures and recorded messages |
| | `menu` | The channel shows [a menu](#the-menu) and brings the choice |
| `fromLegion`: what the channel carries out | `text` | Messages |
| | `files` | Files, pictures and recorded messages |
| | `emojis` | A Guardian can put [an emoji](#emojis) on a message |
| `modes` | `simple` | The whole channel is one place |
| | `topics` | It has separate places inside |

- **A direction is supported when its group holds anything.** There is no separate switch for it. A channel needs at least one direction and at least one mode.
- The pages in `legion` show the full list, also what the channel cannot do.
- An own program does not report what it can do. It reads what it may do with `GET /channel`, and Post refuses anything else.
- A change counts at once. If a purpose needs what the owner takes away, that topic stops and the page says so. Taking away the mode that is on is [a switch to the other mode](#the-mode-of-a-channel).
- Post does not accept a letter with something that the group `fromLegion` does not hold, such as a file, and tells the Guardian.
- The channel splits a long text itself.

**Text is just text for Post.** Which formatting and which types of files a channel understands is told to the Guardian in words. For a channel from a skill, the skill says it. For an own program, the owner writes it in the general notes. A message that can go to several channels is written without formatting.

### The mode of a channel

With both modes the owner switches between them on the page of the channel. A script cannot switch.

- **To simple mode** removes all topics from Legion. If there are any, the owner first types `yes` in [the danger box](visual-identity.md#the-danger-box), which lists them. What was used outside the topics is then used for all messages.
- **To topics mode** removes nothing. What was used for all messages stays for the part outside the topics.
- A new version of a skill can lose the mode that is on. Then the channel stops, and the owner chooses the other mode with the same question.

The switch counts in Legion at once, and the channel gets `mode_update`.

### ID and name of a channel

- **The ID** is chosen when the channel is connected, such as `my-test-bot`. It has small letters, digits and `-`, exists once in Legion and never changes. The console and the commands use it.
- **The name** is what the pages show. The owner can change it on the page of the channel at any time. It exists only in Legion, and the channel does not learn it. At first it is the same as the ID.

### Legion decides, the channel follows

**Topics, menu and mode belong to Legion.** The owner changes them in `legion`, where they count at once. The channel gets [a command](#commands-for-a-channel) and applies it.

Legion does not read them back and does not adopt a change that somebody makes on the other side. A topic that Legion does not know has no purpose, so a message from there goes nowhere. The writer is told that nobody reads it.

Removing a topic ends its purpose and its right, and its waiting outgoing messages fail. Removing a channel does this for all its topics and stops its key and open calls. Letters that already arrived stay, without a way back. The ID of a removed topic or channel is not used again.

### A channel from a skill

**The general code knows no provider.** Everything that belongs to one, such as Telegram, is in its skill `legion-<kind>`: the texts of its pages, its calls, its limits and the program part. Legion finds the installed skills and offers each kind under "Connect a channel". Another provider needs a new skill and no change in Post, in `legion` or in its pages. [Telegram](telegram.md) is the first one.

| The skill brings | Where | Post and `legion` do |
| --- | --- | --- |
| Name, description and [capabilities](#capabilities) | Manifest `channel.json` | Show them and hold to them |
| [Pairing](#pairing) | Part | Draw each step, keep the secret, ask for the last yes |
| Reading messages, with writer, place, time and files | Part | Check rights, save and deliver |
| How to write for this channel: formatting, types of files, limits | Text for the Guardian | Nothing. The Guardian reads it |
| Sending a letter | Part | Queue it, repeat it and record the result |
| Carrying out [the commands for a channel](#commands-for-a-channel) | Part | Give the commands and wait for `done` |

```json
{
  "id": "telegram",
  "name": "Telegram",
  "description": "A bot of yours. You talk to Legion from your phone",
  "capabilities": {
    "toLegion": ["text", "files", "menu"],
    "fromLegion": ["text", "files", "emojis"],
    "modes": ["simple", "topics"]
  }
}
```

The part is Python code in the skill. It runs inside the service, and Post calls it only through these points. It does not decide who may write or give orders. It sees only its own channel and its own key.

### Pairing

Providers pair in different ways: one gives a token, another shows a picture to scan. So the skill decides the steps, and Legion draws them. The pairing of a part gets four calls from Legion and can use them in any order:

| Call | What the owner sees |
| --- | --- |
| Ask | A field with a label and a help text. A secret stays hidden and goes into [the system's safe](#keys) |
| Show | A text, a link or a picture |
| Code | A one-time code from Post. It works once and for ten minutes |
| Wait | "Waiting for the code…", until the part is done or the owner goes back |

At the end the part names the account and its address, and the person and place on the other side. Legion then sends it the mode. **Legion asks "Is this you?" itself, and nothing is connected before the yes.** A part cannot skip this. If a step fails, the owner sees the reason and can try again.

This is the way for a provider that gives a token, such as [Telegram](telegram.md):

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant K as Part from the skill
    participant V as Provider
    participant P as Post
    O->>L: connect a channel: kind, ID
    L->>K: pair
    K->>L: ask for the token
    L->>O: field, hidden
    O->>L: token
    L->>K: token
    K->>V: whose token is this?
    V-->>K: name and address
    K->>L: show the account, then a code
    L->>P: make a one-time code
    L->>O: account, capabilities, code
    O->>V: code, from the phone
    V-->>K: code, with the writer and the place
    K-->>L: account, person, place
    L->>O: Is this you?
    O->>L: yes
    L->>P: pair this person and place
    P->>P: token into the system's safe
    L->>O: What is it for?
```

Messages from anyone else are counted and dropped without an answer. [A new key](#changing-a-key) uses the same steps.

### An own program

Legion makes the key, and the program proves to have it. The program runs by itself on the same computer. It always calls Legion, so it needs no server, and Legion does not start or stop it.

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant P as Post
    participant X as Own program
    O->>L: connect a channel: own program, ID, capabilities
    L->>P: make a key
    P->>P: keep only its fingerprint
    P-->>L: key
    L-->>O: address and key, shown once
    O->>X: put both into its settings and start it
    X->>P: first call with the key
    P->>P: pair it
    P-->>L: connected
    L->>O: What is it for?
    X->>P: messages, each call with the key
```

The first call with the key connects the program. Only the owner has seen the key, so there is no other question. A new channel has no purpose yet, so until the owner chooses one it carries nothing. A key that nobody uses within ten minutes expires.

### Orders

An order can approve what [only the owner may](#messages-from-outside), such as a merge. A talk topic starts without this right.

1. Only the owner in `legion` can allow it, for one topic at a time.
2. Name the channel and the Guardian and warn: **"Anyone who controls this channel can give orders in your name, including approving a merge or other dangerous work."**
3. Ask for a typed `yes`. Anything else leaves it off.
4. The right ends when [the topic changes](#when-a-topic-changes), and when a capability that it needs goes away. [A new key](#changing-a-key) keeps the right, but orders that are still open become information.

Each right has its own ID, and Post records it with each order that arrives. An order is open while its letter is new or taken. When a right ends, its open orders become information. A new right does not revive them.

A message is not an order if it was [written](#when-a-topic-changes) before the right was given or more than three days before it arrives. After that time Post no longer recognises a repeat.

**Directly before the protected action, the session asks Post again.** It names the letter and the repository that the action changes, or none. It does not guess the repository from the folder it works in. If it is not clear, it asks the owner. Post allows the action when all of these are true:

- This session has [taken the letter](#the-life-of-a-letter) and it is not done.
- The letter is still an order. Its original right is still alive and belongs to this session's Guardian.
- The topic allows that repository. A topic for shop cannot approve a merge in blog, or an action outside any repository. A topic for any repository can.

The session then looks whether the action was already done.

If the topic does not allow the repository, the Guardian says so and asks in a topic that does, or in its session on the computer. If Post cannot check, the action is refused.

The owner is told on the computer when a right changes.

## Carrying messages out

**Not built.**

Post saves a message once and keeps one outgoing entry per topic. Each entry has its own ID, so two topics of one program do not share a result. A reply on its [way back](#the-way-back) has an entry too. A slow or broken topic does not hold up the others.

The answer to the Guardian lists the topics that Post **accepted** the message for. Delivery comes later and can fail.

- Before it hands a message over, Post checks again that the topic still exists, still has the same purpose and text and still allows the message. For the way back it checks only that the topic has not changed. If a check fails, the entry fails.
- A temporary failure stays in the queue. An entry that is not delivered within three days fails.
- When a channel reports that a message may have arrived, its entry is unconfirmed. Post does not send it again. The page of the channel and the sender see it apart from failed entries, as "may have arrived". The Guardian asks the owner before it sends the message again.
- The page of the channel shows failed entries. The sender sees one line with their number in its next answer from Post and in its [context](guardians.md#what-is-in-it). Post sends no letters about failures.
- An entry without a result is offered again, so a crash between sending and recording can send a message twice. Post passes the entry ID along, so that a program can recognise the repeat.
- An entry that was delivered, failed or is unconfirmed is kept for three days. The pack stays as long as one entry needs it.

### Calls for an own program

| Call | Meaning |
| --- | --- |
| `GET /channel` | Is this key accepted, what is the channel's ID, what may it do, and what must it look like: its mode, its topics, each with ID and name, and its menu? |
| `POST /channel/letters` | Bring a message with all its files in one `multipart/form-data` form. It carries the program's own message ID, so a repeat is recognised, and the time it was written. It can name the message that it `answers` |
| `GET /channel/entries` | List what waits for this program: messages, [emojis](#emojis) and [commands](#commands-for-a-channel) |
| `GET /channel/entries/{entry}` | Fetch one entry as JSON |
| `GET /channel/entries/{entry}/files/{file}` | Fetch [one file](#files-for-a-program) of a message |
| `GET /channel/entries/{entry}/files` | Fetch all files of a message in one ZIP, or some of them with `?file=f1&file=f2` |
| `POST /channel/entries/{entry}/result` | Report [what happened to it](#results-and-message-ids) |
| `GET /channel/events` | Optional: keep the line open and get the IDs of new entries at once |

Asking from time to time is enough. The open line only makes it faster, and after a break the program asks again. In topics mode a program names the topic in each message, and a message without one belongs to the part outside the topics. In simple mode Post refuses a message that names a topic. The program learns the mode from `GET /channel`.

#### Files for a program

The text of a message is JSON and names its files:

```json
{
  "id": "e43", "kind": "message", "topic": "t7", "text": "The new page",
  "files": [
    { "id": "f1", "name": "page.png", "type": "image/png", "size": 48211 },
    { "id": "f2", "name": "note.ogg", "type": "audio/ogg", "size": 90412, "voice": true }
  ]
}
```

Each file has its own address and comes as plain bytes with its type. So the program needs no special reader and saves a file directly to disk. If a download breaks, it asks for the rest with an HTTP `Range` and does not start again. `voice` marks a recorded message. To get several files in one call, the program asks for a ZIP. In it each file has its ID in front of its name, such as `f1-page.png`, so two files with the same name do not collide. Post writes the ZIP while it sends it and does not compress again. A broken ZIP starts again, so for very large files the single addresses are better.

The files stay until the program reports a result that ends the entry.

#### Emojis

A Guardian can put an emoji on a message instead of writing one, for example 👀 for "I am on it". It comes as its own kind of entry and names the program's own message ID:

```json
{ "id": "e45", "kind": "reaction", "topic": "t7", "message": "m812", "emoji": "👀" }
```

- Which emojis exist is a matter of the channel. If it does not know one, it answers `failed` with the reason, and the Guardian can write a message.
- A new emoji of the same Guardian on the same message replaces the last one.
- An emoji from the owner reaches nobody and never counts as a yes.

#### Commands for a channel

A program gets the owner's changes as entries too:

```json
{ "id": "e42", "kind": "command", "command": "topic_update", "topic": "t7", "name": "releases" }
```

| Command | Carries |
| --- | --- |
| `mode_update` | `simple` or `topics` |
| `topic_add` | Topic ID and name |
| `topic_update` | Topic ID and new name. The ID stays |
| `topic_delete` | Topic ID |
| `menu_update` | The whole [menu](#the-menu) |

- A channel gets only the commands that it can use: the ones for topics with topics mode, `mode_update` with both modes, and `menu_update` with `menu`.
- A command names the wanted state, so a repeat does no harm. A newer change of the same thing replaces a command that still waits.
- The channel answers `done`, `retry` or `failed`. Until then its page shows "waiting for the channel". After `failed`, or without an answer for three days, the page shows the reason and offers to send the command again. The state in Legion stays as the owner set it.
- Messages for a new topic wait until its `topic_add` is done.
- The answer to `topic_add` can carry the channel's own ID of the topic. Post keeps it and adds it to each message and command for this topic.
- A channel that was off or lost its state reads the wanted state with `GET /channel` and applies it.
- The part of [a channel from a skill](#a-channel-from-a-skill) gets the same commands and turns them into calls of its provider.

#### The menu

A channel that can show a menu offers the owner a list to choose from, such as the commands in a messenger. `menu_update` always carries the whole list:

```json
{
  "id": "e44", "kind": "command", "command": "menu_update",
  "items": [
    { "name": "status", "text": "What is running and what needs you" },
    { "name": "limits", "text": "How much is left on each account" }
  ]
}
```

The owner changes the menu on the page of the channel. It belongs to the channel, not to one topic. Each item has a command, a description and one of these actions:

| Action | What happens |
| --- | --- |
| Status, Limits, Inbox | Legion answers in the same topic at once. This needs no Guardian and uses no quota |
| Message | The text that the owner prepared goes to whoever reads the topic where the item is chosen: its Guardian or a mailbox |

- `status`, `limits` and `inbox` are reserved words. They always mean their own action.
- For a Guardian, a message counts the same as text that the owner types in that topic, not more.
- In a topic without a Guardian the prepared text goes to a mailbox, as information. This is the mailbox of the topic's repository. If the topic has no repository or several, the letter waits in the [Inbox](console.md#interactive-pages) without an address, and the owner gives it to a Guardian.
- A choice comes back as a message with the command, such as `"menu": "status"`. The program does not see the prepared text. A typed `/status` means the same.
- Only a person in `legion` changes the menu, because the prepared text speaks for the owner.
- A command has up to 32 small letters, digits or underscores.
- The menu needs `menu` and `text` from Legion, because Legion answers in the channel. An empty list removes it.

#### Results and message IDs

| Result | Meaning | What Post does |
| --- | --- | --- |
| `done` | The command or reaction is carried out. Not for a message | Ends the entry |
| `arrived` | The message is there. Only for a message. The result lists the IDs of all messages that the letter became | Ends the entry |
| `retry` | Not now, with a time if the program knows one | Offers the entry again after that time, or after a short pause without one. The limit of three days stays |
| `unconfirmed` | It may have arrived. Only for a message | Does not offer it again. Only a later `arrived` or `failed` replaces this one |
| `failed` | It will not arrive, or the command cannot be carried out | Ends the entry |

After `done`, `arrived` or `failed`, a later result changes nothing. If only some messages of a letter arrived, the program reports `failed`, or `unconfirmed` if it is not sure, with the IDs of those that arrived. It does not report `retry`, because that would send them twice.

One letter can become several messages, for example a long text in parts or a file on its own. A reply to any of them finds the same letter. Post stores the IDs of a program as plain text and reads no meaning into them.

`answers` holds a message ID from a result. Post looks for it only in the topic that the message names. It ties a message to a question, so a bare "yes" reaches the right session and counts for the right question. A channel that does not know it leaves it out, and then the session asks again.

## Keys

**Not built.**

Every call from a program carries its key:

```http
Authorization: Bearer ps-<random text>
```

The key alone says which channel is calling. A name inside a message proves nothing. Post looks up the key on each call, so a removed key stops working at once.

| The call has | Answer |
| --- | --- |
| A known key and an allowed action | Accepted |
| No key, or an unknown or old one | `401`, and nothing is stored |
| A known key, but an action or topic that is not allowed | `403`, and nothing is stored |

| Key | Does Post need it again? | How it is kept |
| --- | --- | --- |
| `ps-` key of a program | No, it only checks it | A fingerprint. The key cannot be read back |
| Key of a provider, such as a bot token | Yes, to call the provider | In the system's safe: Credential Manager, Keychain or Secret Service |

No channel key or token is written to settings, state, logs, errors, letters or a Guardian's context. A computer without such a safe cannot pair a channel that needs a token. Legion says so instead of falling back to a plain file. While the safe is locked, for example before the owner has signed in, the channel shows "waiting for the safe" and Post tries again.

### Changing a key

A new key always stops the old one at once. The owner does not have to say whether somebody got it.

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant P as Post
    participant X as Own program
    O->>L: change the key
    L->>O: danger box
    O->>L: yes
    L->>P: make a new key
    P->>P: stop the old key
    P->>P: open orders of this channel become information
    P-->>O: new key, shown once
    O->>X: put in the new key
    X->>P: first call with the new key
```

- The owner types `yes` in [the danger box](visual-identity.md#the-danger-box) first.
- The old key ends every open line and unfinished call that uses it. The channel is off until the program has the new key. Messages wait meanwhile.
- Orders that came with the old key and are still open become information, because somebody else may have sent them. The topics keep their right to orders for new messages.
- Topics, purposes, the menu and waiting messages stay.
- For a channel from a skill, the owner gets a new key from the provider and enters it in `legion`. Post accepts it only for the same account at the provider and then stops using the old one.
- A program cannot change its own key, because then a stolen key could lock the owner out.

## Protecting the door

**Built.** The checks for the host key and the Guardian's launch. The rest is **not built**.

- Every path keeps the checks for the address and the origin from [the local door](service.md#the-local-door). Which key opens it depends on the path:

| Path | Key | Where the key is kept |
| --- | --- | --- |
| `/channel` and everything under it | The key of that program | A fingerprint in Post |
| Everything else | The service's own key, new at each start | The state file of the service, readable by this user |

- The key is checked before a message is read. One key is not tried in place of the other.
- Each call of a program is also checked against its capabilities, its topics and, for a waiting message, whether it is meant for this program.
- A program's key opens only `/channel`. It cannot stop the service, pair, change settings or see another channel. The service's own key cannot act as a channel.
- Limits for the rate and the number of messages apply per channel. There is no limit for [files](#size-and-number-of-files).
- Pairing, changes of rights and refusals are recorded without message text or keys.
- The address of the service is written to a separate file without a key while it runs. A program reads it again after a restart, because the port can change.

A channel that carries orders must be trusted: it can lie about who wrote a message. A program that runs as the same user can read that user's files. These checks do not protect against it.

## Service boundary and extension

**Built.** The Python contract and lazy singleton registration in the Post package. The host container wires the Post door for each run. The door opens its store under the host lock and closes it after its workers finish.

Keep HTTP and process lifetime in `host/`. Put the new Post rules in `services/post/`, using `core/` for shared path and launch checks. Reuse the host lock, private service folder, rotating log, FastAPI app and Uvicorn runner. Open Post under the lock before publishing readiness. During shutdown stop admitting work, allow a bounded drain and close storage before releasing the lock. An interrupted upload follows the same recovery rules as a crash.

The host container uses the owner's `ps-dependency-injection` (`ps.di`) and wires constructor dependencies in one place. Keep Claude, Codex and Copilot out of Post's routing and storage.

To add a provider, write [a skill with its part](#a-channel-from-a-skill) and prove pairing, denial and replay with a test source. Keep rights checks in Post and every name of a provider out of it. A repository check fails when the general code names one. To connect a session, let it pull its mailbox. Wake can signal that mail waits after commit. A missed notice has no effect on delivery or handling.
