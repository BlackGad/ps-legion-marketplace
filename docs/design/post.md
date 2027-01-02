# Post

Post carries messages between the owner, Guardians and programs. It is plain code inside the [Legion service](service.md), so it works without an open session. It checks the sender, saves the message, finds the receivers and records what happened. **Judging what a message means is left to the [Guardian](guardians.md).**

**Built.** Guardian and repository mailboxes, session tools and context, chunked file transfer, notices on new letters, topic routing, sending to topics from a session and the outgoing queue. Own programs connect through the local HTTP door. Installed skills can supply a channel program. Their named secrets rest in the system’s safe.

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
        P --> OUT["Queue, one entry per topic"]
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

**Built** in Post and in `legion` for own programs and skill channels.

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

**Any** and **nothing chosen** are different. Post removes a deleted Guardian from the choice when it next reads the topics. A Guardian made again under the same name before that counts as the same one. If none remain, the topic waits for the owner to choose again. A folder or Guardian that Post cannot check stops delivery for that address while it is away. The choice stays and delivery goes on when the address returns.

A new topic has no purpose and carries nothing. Only purposes that the channel can carry are offered:

| Channel | Purposes |
| --- | --- |
| To Legion and from Legion | All three |
| Only from Legion | Follow the work |
| Only to Legion | Leave messages for a repository |

A new purpose replaces the old one when what it needs is chosen. Until then the old one stays, and choosing the present purpose again changes nothing.

If a capability goes away later, a purpose that needs it stops and `legion` names what to switch on. Messages that still wait for it fail. The rest of the topic can still be changed.

## Who gets a message

**Built.**

A Guardian sends one message and does not name topics. Post finds them. Three checks decide, and all three must pass:

| Check | Set by | Decided by |
| --- | --- | --- |
| Guardian | The owner picks it | Post compares |
| Repository | The owner enters the path | Post compares |
| What to send | The owner writes it freely | The Guardian reads it and names its ID |

The first two say what is **allowed**. The third says what is **interesting**. A wrong judgement about the text cannot carry a new message past the first two checks. A reply has [its own way back](#the-way-back).

`Channels` keeps channel configuration and pairing. `Topics` keeps topic settings and resolves their addresses.

Post knows the Guardian from the [session](guardians.md#the-session-id) that sends. The repository is the path the Guardian gives with the message. Post finds the repository of that path and refuses a folder without one, but only the Guardian knows what the message is about.

### What to send, and its ID

Free text cannot be compared by code. "Anything that is broken" fits "the build failed" only for someone who understands both. So the Guardian judges the text, and the ID carries its answer back to Post exactly.

When the owner writes a text for a topic, Post gives it a random ID, such as `4f1c`. The [context](guardians.md#how-the-context-is-built) lists the texts that this Guardian may use in this place, each with its ID, and the version of the list. For news the Guardian names that version and every ID that fits, or none.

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

The context shows up to five texts, each on one quoted line of up to 120 characters. The list and preview give the channel kind for texts from skill channels. If the context cannot show all texts in full, it leaves out the version, and the Guardian reads the whole list with `inbox` before it sends. No list is shown when no topic has a text. When the list is not read in time, the context says to read it with `inbox`. A message goes with `inbox_write`, and `tell_topics` keeps it apart from a letter to a Guardian.

The version is a fingerprint of the Guardian, the place and every topic that this Guardian can reach from there, with its filters and text ID. The place is a repository or none, so a version for shop is not accepted for a message about blog. One version covers all pages of a long list and stands at the end of the last one. A list without any text has a version too.

The version matters most when the Guardian names no ID. Without it, a topic added five minutes ago would miss the message, and nobody would notice.

### The rule

```mermaid
flowchart TD
    M["Message: its own ID, Guardian, repository or none"] --> D{"Seen this message before?"}
    D -->|yes| F["Return the first result"]
    D -->|no| A{"Is it a reply to a letter?"}
    A -->|yes| B["Save it and queue it for its way back"]
    A -->|no| K{"Is the list current and every ID in it?"}
    K -->|no| R["Send nothing. Return the current list"]
    K -->|yes| E["For each topic for talk or follow"]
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

The Guardian gives each new message an ID and uses it again only to repeat that message, for example after a lost connection. Post then returns the first result. If the text, files, repository or the letter that it answers differ, Post refuses the repeat. The list and the text IDs may differ. One receipts table keeps the sender, kind, message ID, fingerprint and answer for three days. Letters, messages to topics and messages from channels each have their own set of IDs.

### The way back

A reply goes back the way the letter came:

| The letter came from | The reply goes to |
| --- | --- |
| A talk topic | That topic, unless it has [changed](#when-a-topic-changes) since or the owner gave the letter to another Guardian |
| Another Guardian | That Guardian, through the letter door |
| A topic for leaving messages | Nowhere. That topic only takes messages in |

The repository that the reply is about does not matter: who asks about blog in the shop topic gets the reply there. A reply uses the letter ID to reach its source.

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

**Built** for both kinds of channel. A paired writer’s own text or voice in a talk letter carries the owner’s word. Forwarded text and a message that names a sender are information. [Orders](#orders) are built.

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
- Giving, putting back or deleting a [letter that needs the owner](#letters-that-need-the-owner) takes [the owner's words in the session or an order](../../plugins/legion/skills/legion-overseer/references/inbox.md#owner-inbox-actions). Information cannot start it.
- **Only the owner may approve** to merge, release, install, delete anything else or spend.
- Pairing, rights and deleting sessions stay in the console. No letter can do them.
- The owner's voice message counts the same as typed text, also as an order. The Guardian writes back what it heard.
- A yes counts only for the question that it answers, and an approval only for the action that the question or the order names. Stickers and emoji alone are information.
- **When the Guardian is not sure what the owner means, it asks again and offers one phrase for each action.** The phrases sound completely different from each other, so a bad recording cannot turn one into another. They are in the owner's language. "Not sure" includes an unclear recording, words whose opposite sounds almost the same, and an answer that fits more than one open question.

```text
Owner:  (voice, noisy) ... merge it
river:  I am not sure I heard you right.
        To merge shop 7, say: green mountain
        To leave it, say: stop
```

Post adds a repository to each letter from a topic: the one of the topic, otherwise the one of the message that the owner replies to, otherwise none. It says what the letter is probably about. It does not decide what [an order](#orders) can approve.

When Post saves an edit as a new letter, the envelope's `edits` names the original message. Reading or taking the letter shows `previous_text` when Post still has the preceding version in the same mailbox and topic history. The edit time is used for orders. When Post can already tell that the edit is unchanged, it leaves the matching letter as it is and sends no answer. An informational edit, another known quote or another writer ends the earlier order even when the text is the same.

### When a topic changes

A topic changes when its Guardian, repository or purpose changes. This cuts it off from everything before:

- A message written before the change is not delivered. Neither is a reply to a message Post still keeps from before it. Post tells the writer: "This topic changed. Please send it again."
- The right to orders ends.
- A letter that has already arrived stays where it is, but it has no way back through this topic.

A channel from a skill gives the provider’s time. If it is ahead of Post, Post counts the time of arrival. An own program states the time. Post refuses its message if the time is missing or more than a minute in the future, because two clocks can differ a little. For a time up to a minute ahead, Post counts the time of arrival instead. If the topic changed less than a minute before that arrival, Post counts the message as written before it. [Orders](#orders) have a stricter rule.

### Which session gets the notice

**Built.** How a tool is woken lives in its skill. Post asks the skill to signal the window. See [Something arrived](tool-roles.md#something-arrived).

Post wakes sessions for letters from Guardians, topics and dashboard answers. Inbox lists and context show the sender’s name.

**Built.** Post records the sending session with each Guardian letter.

**Built.** An outgoing entry carries the sending session ID. Showing its title or short ID is **not built**.

| Letter | Session to notify |
| --- | --- |
| A dashboard answer | Only the session that asked |
| A reply from the owner or a Guardian | The one that sent the message it answers |
| Another message in a talk topic | The one of this Guardian that wrote last in that topic |
| Any other letter to a Guardian | Every open session of that Guardian |
| A letter for a repository | Every open session that [works there](#who-takes-a-letter) |

For topic letters and replies, if there is no last writer or the named session is closed, unknown or outside the current address, use the rule for that address. Post saves letters before trying to wake a session and skips the sender’s session. For each chosen session, Legion follows the [window wake rules](tool-roles.md#something-arrived). Letters stay available in Inbox and context when the window misses a signal.

A message from outside for a named Guardian without an open session is saved, and its receipt says “River is not open. Your message waits.” The channel shows that line to the writer.

If Post cannot find the message being answered, it delivers the letter as another message and sets `answer_missing`. A bare “yes” answers nothing. The session asks again and offers [one phrase for each action](#messages-from-outside). If Post still has the message and the topic has changed since, it tells the writer “This topic changed. Please send it again.”

## Planned letters

The service keeps one private pack per plan in `<home>/.legion/service/planned/`. The manifest holds the text, file entries, intended time with its offset, writer and window, and receiving Guardian with an optional repository. File bytes are copied into the pack when the plan is saved. Publishing the pack is a single rename. Startup removes incomplete staging folders.

The service calls `PostServices.planned.plan` with the writer, destination, aware time and Post manifest. It streams attachments through the returned upload and gets the ID on success. A repeated message ID with the same content returns the existing plan while it is stored. The list maps IDs to manifests with an optional `waiting_reason`, a retry message for a manifest in use, or `None` for an unreadable manifest. Read opens the manifest or an attachment by part ID. Delete removes the pack by ID, including an unreadable pack. These are service calls. The calling interface supplies authorization and interprets local time input.

Every five seconds the service checks the computer's clock against each saved instant. Each pass tries newly due letters before retrying those already waiting. Within each group it goes by time, breaking ties by ID. A letter more than a minute late ends with its planned time and the file names. Post delivers it as information and puts it in the ordinary mailbox for its Guardian, even if that Guardian was deleted. The wake prefers the planning window when eligible, otherwise all eligible receiving sessions. A missing or damaged attachment adds a sentence to the letter and the other attachments still go. Other attachment read errors hold the letter for retry and name the file. A wait shows its reason in the log and the list. An unreadable manifest stays visible by ID. If the planned folder fails, the list gives the reason and ordinary Post still opens and cleans up.

Post takes the plan's ID as the message ID and commits the letter and receipt together. A restart checks the receipt, of any age, before trying delivery. Acknowledged plans are removed by one rename before their files are swept. If Post is full or unavailable the service retries on another tick. It removes a failed send's Post copy once it can confirm that the copy has no receipt. A receipt is protected from expiry while its plan folder exists. A store format change waits for those folders to finish sending so it cannot discard the receipt early.

Power-loss recovery relies on the filesystem honoring directory syncs on Linux and macOS and write-through renames on Windows. If the Post store is moved away or loses a receipt while its planned folder still exists, that letter can arrive a second time. A cancel after the final check for the plan may still let the complete letter arrive once. The service checks for a stop between letters and file blocks and retries unfinished sends on restart.

## The life of a letter

**Built.** Session tools and context show Guardian and repository letters. Post keeps finished letters for [the time the owner chose](#looking-back). The owner can read, give, put back and delete letters in Inbox.

```mermaid
stateDiagram-v2
    [*] --> New
    New --> Taken: a session takes it
    Taken --> New: put back or its session is deleted
    Taken --> Done: the session finishes it
    Done --> [*]: after the chosen time
    New --> [*]: owner deletes
    Taken --> [*]: owner deletes
    Taken --> New: owner gives it to another Guardian
    New --> New: owner gives it to another Guardian
    Done --> [*]: owner deletes
```

| State | Meaning |
| --- | --- |
| New | It waits without expiring. Nobody has to be running |
| Taken | One session has it. Post records its Guardian, session, conversation and time. There is no time limit or renewal |
| Done | The session finished it and may leave a note. The letter and its files stay for [the chosen time](#looking-back) |

### Who takes a letter

A Guardian sees letters sent to it wherever its sessions work. A repository letter is visible after the calling conversation has completed its context read for that repository or one of its worktrees. Post uses the repository root saved when the context read finished. Looking at a letter leaves it as it was.

A session takes a letter with one conditional write. The first session gets it. Another is told who has it. The same session gets it again with the original conversation and time, even if it has reopened in a different conversation. The session can list, read, download and reply to its taken letters after its context resets. A session can take several letters.

Take a new letter before starting work on it. When a talk letter is taken, Post saves the [first emoji](#emojis) in the same write. The Guardian checks its duties before taking a repository letter. **Not built.** What comes in and adding a line about a repository letter.

### Finishing it

- Only the session that took a letter can finish it. A repeat returns the first note and time.
- Any session of the Guardian that took the letter can put it back by ID with the taking time it saw. If the time changed, Post returns the current state. A successful put-back makes the letter new for sessions that can see its mailbox.
- When a session closes, its letters stay taken. If its saved session record is gone, Post puts its taken letters back before listing them. If the record cannot be read, the letters stay taken.
- A session answers a letter it has taken. A done letter is answered by any session of the Guardian that finished it, for as long as Post [keeps it](#looking-back). One letter can get several answers. A letter that is new or taken by another session is refused, and so is a letter that another Guardian finished.
- A reply to a Guardian's letter goes to the original sender as a new letter that names the one it answers. A reply to a channel letter goes [back through its topic](#the-way-back). Finishing needs no reply.
- An answer leaves a done letter done, with its note and times, and does not extend the time it is kept. After that time, or once the owner deletes it, Post says that the letter may be gone.

The [context](guardians.md#what-is-in-it) lists unfinished letters of the session and names the conversation that took each. Check whether the work is already done before doing it again. Other sessions see the taking session's last activity. A letter waiting for a day [needs the owner](#letters-that-need-the-owner).

- If another conversation of the session is still active, leave the letter to it.
- After a pause, look whether the session still has the letter before finishing it or answering a letter that is not done.
- Any other session of the Guardian, and the owner, can put back the letters of a session that nobody opens again.

### Letters that need the owner

The browser [Letters page](dashboard.md#letters) reads retained letters and their files through the owner's Inbox. Both dashboard token rights include letters between Guardians. The service checks the manifest size before reading an attachment. HTML received through a channel opens with scripting disabled.

**Built.**

| A letter needs the owner when | Reason shown |
| --- | --- |
| Nobody took it for a day | Waiting since yesterday |
| It was taken a day ago and is not done | Taken by River, last active 2 days ago |
| It has no receiver | Choose a Guardian |
| Its Guardian or folder is gone | Moss is deleted |

`legion` shows their number beside [Inbox](console.md#interactive-pages). [Context](guardians.md#what-is-in-it) reads the Guardian's own mail first. If the Inbox check finishes in time, it adds the count and the five newest Inbox IDs. The Guardian mentions it once in the place where it talks with the owner, and again when a new ID appears. If no session is open, the letters wait.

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
- The [dashboard](dashboard.md#in-a-browser) shows these letters with the start of their text, and reads one whole text through `GET /dashboard/letter`. It opens a letter as Inbox does and takes, finishes or changes nothing.
- It can give a new or taken letter to another Guardian, put a taken letter back, or delete a letter, including a finished one, when the owner asks. Inbox offers the same. The revision covers the state, time taken and receiver. If one changed, Post returns the current state and keeps the action unapplied.
- Giving a letter to another Guardian makes it information. It keeps its original topic as a possible reply address. Only the Guardian of the same talk topic can reply there, and the topic's delivery settings must still match. A repeat of the first send still gets the [first answer](#looking-back).
- Giving or putting back a letter restarts its waiting time. The owner's actions also try to wake a session at the receiving address.

### Looking back

A finished letter can be read for the number of days that the owner chose on the [Options page](console.md#interactive-pages), 3 by default and at most 365. Then Post deletes it with its text, files and record. There is no longer history, so storage does not grow with every letter. Letters that are not done stay as long as they need.

The number counts at once, also while the Legion service runs: a letter whose time is over is hidden from the next call. Lists and context only read. Maintenance deletes the letters and their files in small parts, and reads the number again for each part. While the settings file is missing or cannot be read, nothing is deleted. Before fewer days delete letters, the page shows how many and asks.

The number changes only how long a finished letter can be read. Post tries to send and keeps the results of sending for three days, whatever the number is.

Every accepted letter, from a Guardian or a channel, leaves a receipt: the sender, the message ID, the letter ID, a fingerprint of the destination, reply and content, and the time. It has no text and no name. For three days from the arrival, the same content gets the first answer and other content is a conflict, whatever happened to the letter. After that the same message ID is a new message. The letter keeps its message ID.

**Built.** Within this time the owner can find a finished letter by date, Guardian and repository, in [Inbox](console.md#interactive-pages) or by asking any Guardian. It shows:

- the text and file details. Post checks a file's digest when it sends the full file
- who took it and when, who finished it, and the note
- the reply, if there was one

Looking back changes nothing. The owner can delete a finished letter before its time is over. In `legion`, Delete all finished letters includes hidden rows and leaves letters finished since the page was read. A file that the owner opened from the letter stays in Legion's temp folder until the next file is opened. The [receipt](#looking-back) stays. To have the work done again, the owner asks for a new letter.

## Addresses and access

**Built.** Each Guardian and each repository has its own mailbox. A letter names a Guardian, a repository, or both. When a Guardian is named, the repository is a label about the letter. Post checks the Guardian profile for a Guardian address and the repository setup for a repository mailbox. Letters can wait for an offline Guardian.

A repository address is its resolved root. Aliases of the same root share a mailbox. Separate clones have separate mailboxes. Moving a repository leaves the original mailbox at its original address.

| Caller | Allowed work |
| --- | --- |
| Local Guardian session | Send information, read the mailboxes it can see, take letters, put back letters taken by its Guardian, reply to and finish letters it has taken, and read and reply to letters its Guardian has finished |
| Member, container, SSH worker or unverified chat | No access |
| Owner on the computer | Inspect all mail, give, put back and delete letters. Manage channels in `legion` through owner HTTP calls. Only the owner can confirm a pairing |
| Channel | Bring or carry mail within its rights through the internal Python interface or the local HTTP calls for own programs |

### How a session proves its address

The [local door](service.md#the-local-door) checks the host key. Post also requires the [call ID](guardians.md#the-session-id) that the Guardian uses for its tools. `GuardianCaller` resolves it against the local launch or the saved conversation of an open chat. Post checks the Guardian, session and conversation against their records and rechecks the caller before accepting an upload. Call IDs travel in the `Legion-Call-Id` header. Post keeps them out of letters, URLs, errors and logs.

Every session of a Guardian can read a letter that its Guardian finished, also a repository letter whose place it has not read, so that it can answer it. Every operation checks the caller. Looking up another mailbox's letter ID gives the same result as looking up an unknown letter. The taking Guardian can put back its letters by ID, even from another conversation that has yet to read that repository's context.

## What travels

**Built.** Post accepts information letters between Guardians and to repositories. A letter carries text, a stable message ID, an optional ID of the letter it answers, and all its files. Post supplies the letter ID, source Guardian and session or source channel and topic, time and state. Quotes and forwarded text carry information.

- Send one multipart form. The first field is `metadata`. Its JSON manifest gives every file's part ID, display name, byte count and SHA-256 digest. Each attachment field uses its part ID.
- Post rejects missing, extra, duplicate, truncated or mismatched parts. It stores the text as sent. It replaces path separators, colons and control characters in display names and opens only its own pack files.
- A reader gets the envelope and manifest as JSON. It downloads each file by part ID. Post checks the size before sending and checks the digest while sending a full file. A mismatch breaks the download. A reader can use the manifest digest to check a file assembled from ranges.

### Size and number of files

**Built.** Legion sets no file, pack or mailbox quota. Attachments stream in pieces to Post's private store and back. A transfer can continue as long as data moves. If an upload breaks, Post removes its stage. On a full disk it refuses the letter and removes the stage. Post does not delete waiting mail to make room.

The content type can use 256 characters and a multipart boundary can use 70 bytes. Each part can have up to 16 headers of up to 16 KiB each. The JSON metadata, including the text and attachment list, can use up to 64 MiB. The same limit applies to the body with a finishing note. File bytes use fixed-size chunks.

A channel can set its own file limit and report a failed entry. Post records the result and a reason code. The Guardian sees the failure in the topic list and in context.

## Saving a letter

**Built.** Private packs, a SQLite index, repeat checks, retention and startup recovery.

Post owns `<home>/.legion/service/post/`. Only the running service writes there. SQLite keeps the envelope, state, sender's message ID and manifest digest. At acceptance it saves the first line of text and, for an answer, the original sender's session. Lists and context previews use the index. Text, attachment metadata and file bytes live together on disk beside it. A generated ID locates the pack. Post checks storage paths for links and reparse points and uses owner-private storage.

```mermaid
sequenceDiagram
    participant S as Sender
    participant P as Post
    participant F as Private pack folder
    participant D as SQLite
    S->>P: Send metadata with a stable message ID
    P->>F: Create a private stage
    S->>P: Stream each attachment
    P->>F: Write, flush and check each file
    P->>F: Rename the complete folder into place
    P->>D: Commit the new letter and its mailbox cursor
    P-->>S: Accepted with letter ID
```

The receipt of a sender Guardian and message ID decides concurrent repeats. The same destination, reply and logical manifest return the first letter ID after Post checks the attachments. A change gives a conflict. Database writes finish independently of the connection.

| Interruption | Recovery |
| --- | --- |
| The upload or publication stops before the acceptance commit | Remove unfinished stages and packs without an index row at startup. A sender can retry with the same message ID |
| The commit succeeds but the connection breaks before the receipt | Return the saved ID when the sender repeats the same letter. If the client generated the message ID, its transport error gives the sender that ID |
| A record lacks a complete pack | Keep the record and report damage when it is read |
| The index is missing, empty or damaged and there are no packs | Start with a fresh index |
| The old index has no update views, letters or packs | Start with a fresh index |
| The index of Legion 0.54.0 has only its letters table, every letter in it is finished and every pack beside it belongs to one of them | Start fresh and remove the old packs |
| The index has a different format and its update views show no open letters or waiting messages | Start fresh and remove the old packs and receipts |
| The index is missing, empty or damaged beside packs, or a different format has pending mail, cannot be read or is a 0.54.0 index outside the rule above | Preserve the files and report Post as unavailable. Host management stays available |
| The index cannot be opened during a call because of a passing storage error | Report the error for the call and try the index again on the next call |

Post needs a local filesystem. It opens under the existing host lock and checks index integrity before recovery. It flushes the files before publishing their folder. On POSIX it also syncs the directories. Cleanup preserves folders with unexpected or linked entries. If Post cannot remove the pack of a deleted letter because a file is open, maintenance tries again, and so does the next start.

**Built.** Install and update check the store before asking and after stopping the service. A format change stops if the store is unreadable or holds open letters or waiting messages. Channel commands stay out of the count and bulk deletion. A message already picked up by a channel becomes unconfirmed if the owner deletes it from the waiting queue. Resend is unavailable while delivery is unconfirmed. When a check detects a format change that can proceed, it names the channels and own programs to reconnect when Post starts fresh. It tells the owner to stop the old keys of skill channels at the provider.

### Keeping a letter as an artifact

Save copies the retained letter's bytes. Its project comes first. A letter without a project goes with its holder, addressee or writer, in that order. A letter with no available home or no files has no save row. A Guardian can use `artifacts keep` on letters it can read in the project or its own scope. The copy has the first nonempty line as its title, up to 60 characters, or the first attachment name for a files-only letter. Its description gives the sender and the letter's date. The original text goes in `letter.txt`. File names are made portable and repeated names are numbered. A missing or damaged file or one over 100 MiB leaves no artifact. The attachment preview limits still apply when reading the saved copy. The original letter keeps its usual lifetime. HTML from a channel runs inline scripts in the artifact’s closed frame after saving.

The artifact ID combines the letter’s UTC second and the first four hex digits of its ID. The artifact uses the letter’s date. An existing artifact at that address stays openable after edits. Two letters for the same home from the same second have a 1 in 65,536 chance of sharing an artifact ID, in which case the second opens the first letter’s artifact.

Legion stages the copies in a hidden folder. It takes the artifact guard for setup and for publishing, leaving it free during the copy. Just before publishing it checks that the letter still belongs there and the dashboard token can still act. One rename publishes the completed artifact. When starting a new copy, Legion uses the guard to clean up staging folders older than a day.

## Reading and handling

**Built.** List new and taken letters in acceptance order. Continue after the last sequence seen to get the next page of up to 100 envelopes. Fetch reads a letter without taking it. A done letter can be read for [the chosen time](#looking-back). New and taken letters stay.

### Internal HTTP operations

Every operation uses the host key. Guardian routes also require one `Legion-Call-Id` header. The owner Inbox route expects no call ID. Programs running under the owner's login can read the host key and use the owner route.

<a id="post-refusals"></a>

Post refusals carry a JSON body with exactly `code` and `detail`. Legion uses the door's sentence and code when the code matches the HTTP status in the table below and the body is shorter than 4,096 bytes. Other error replies get a general sentence.

| HTTP status | Post code |
| --- | --- |
| 400 | `invalid` |
| 401 | `unauthorized` |
| 403 | `forbidden` |
| 404 | `missing` |
| 409 | `conflict` |
| 429 | `rate` or `backlog` |
| 503 | `unavailable` |
| 507 | `full` |

| Operation | Request and result |
| --- | --- |
| `POST /post/letters` | Send `multipart/form-data`. The JSON `metadata` field comes first and contains `destination` with `guardian`, `repository` or both, `message_id`, `manifest` and optional `reply_to`. Attachment fields use their part IDs. The receipt contains `letter_id` and can report that the letter waits for a Guardian session |
| `POST /post/proof` | For `legion status --test`: write a letter and its pack, take the row back so no reader sees it, then read the pack and remove it. Answers 204 |
| `POST /post/summary` | Send JSON null for own mail or the resolved repository path for place mail. Returns the context section as a JSON string |
| `POST /post/owner/inbox` | Count, list, open, give, put back or delete letters. Show all letters lists every new or taken letter. Fetch a file by letter ID and part ID. Delete all finished letters using the page's `read_at` time |
| `POST /post/guardian/inbox` | List up to 100 matches and their total, open, give, put back or delete one letter, [as the owner asks](../../plugins/legion/skills/legion-overseer/references/inbox.md#owner-inbox-actions). To save a file through `inbox`, the caller must have access to its mailbox |
| `GET /post/letters` | List envelopes. Use `view` to choose `all`, `waiting` (new), `taken` (this session) or `others` (other sessions of this Guardian). Use `after` and `limit` for paging |
| `GET /post/letters/{letter_id}` | Read JSON with `envelope` and `manifest` |
| `GET /post/letters/{letter_id}/files/{part_id}` | Read the file bytes. A single HTTP byte range can return part of the file |
| `POST /post/letters/{letter_id}/take` | Take or reread a letter held by this session. Returns the envelope and manifest |
| `POST /post/letters/{letter_id}/put-back` | Send JSON with the `taken_at` you saw. Returns the current envelope |
| `POST /post/letters/{letter_id}/done` | Finish it. Accepts an empty body or JSON with a `note`. Returns the finished envelope |
| `POST /post/letters/{letter_id}/order` | Send the repository that the action changes as an absolute path string or `null`. Returns `allowed` and may include an `answer` explaining the decision or its scope |
| `POST /post/letters/{letter_id}/emoji` | Put the `emoji` of the JSON body on a letter from a channel. Returns no content |
| `POST /post/filters` | Read the list for this Guardian and place. The JSON body is an absolute path string or `null` |
| `POST /post/messages` | Send for topic routing. The multipart metadata includes `id` and `manifest`. An answer includes `reply_to`. News includes `version` and can include `repository` and `text_ids`. The receipt lists accepted and skipped topics with reasons, says nobody received it or there is no way back, or supplies the current list |

## Connecting a channel

Post stores capabilities, mode and topics and checks what the channel may carry. An own program connects with its key and reads the wanted state. The owner connects an own program and manages it in `legion`: its topics, capabilities and mode, its key, and failed messages and changes. A skill supplies the capabilities and pairing steps. Legion asks for the final yes.

Connecting has two separate steps. **Pairing** proves who is on the other side, once per channel. **The purpose** says what a topic is for, and can change at any time.

A page sends only what the owner changed, and Post applies it to the channel or topic as it is then. So two windows keep each other's changes, and the last change of the same thing wins. A red box names every topic that goes, including topics that rest. If more would go at the time of the yes, nothing changes and the box shows the present list.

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
    "toLegion": ["text", "files", "menu", "emojis"],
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
| | `emojis` | The channel brings the owner’s emoji on a Guardian message |
| `fromLegion`: what the channel carries out | `text` | Messages |
| | `files` | Files, pictures and recorded messages |
| | `emojis` | A Guardian can put [an emoji](#emojis) on a message |
| `modes` | `simple` | The whole channel is one place |
| | `topics` | It has separate places inside |

- **A direction is supported when its group holds anything.** There is no separate switch for it. A channel needs at least one direction and at least one mode.
- The pages in `legion` show the full list, also what the channel cannot do.
- An own program does not report what it can do. It reads what it may do with `GET /channel`, and Post refuses anything else.
- A change counts at once. If a purpose needs what the owner takes away, that topic stops and the page says so. Taking away the mode that is on is [a switch to the other mode](#the-mode-of-a-channel).
- Post sends a letter to the topics that can carry it and names each skipped topic with its reason. A resting topic with its own text is named only if the news was meant for it. If none can carry it, or the way back cannot carry it, Post says why and saves nothing.
- The channel splits a long text itself.

**Text is just text for Post.** A letter and its preview identify the kind of a connected skill channel. Before replying, the Guardian reads that skill for its formatting and file rules. For an own program, the owner writes those rules in the general notes. News for topics is plain text and can include [quoted gates](../../plugins/legion/skills/legion-overseer/references/communication.md#gate-format). The Post client infers the media type of a Guardian's attachment from its name and uses a generic type when it does not recognize the extension.

### The mode of a channel

With both modes the owner switches between them on the page of the channel. A script cannot switch.

- **To simple mode** puts named topics to rest. Legion keeps their settings, channel topic IDs and letters already received. While they rest, Post sends no messages or topic commands to them and accepts no new letters from them. The part outside the topics is used for all messages. A topic deletion waits for topics mode for up to three days.
- **To topics mode** brings back the named topics and applies changes such as a removed Guardian. What was used for all messages stays for the part outside the topics. A letter from there is labelled with the channel name and “outside topics”.
- A mode change ends the right to orders outside the topics. Putting named topics to rest also ends their rights. The page asks first when rights will end.
- If a skill loses its current mode, the channel stops until the owner chooses a supported mode. When the owner switches off the current mode for an own program, the change selects the other mode.

The switch counts in Legion at once, and the channel gets `mode_update`.

### ID and name of a channel

- **The name** is what the owner enters and the pages show. Legion keeps the name as entered and asks again if it contains only blanks. The owner can change it on the channel page at any time. It exists only in Legion, and the channel does not learn it.
- **The ID** is made by Legion in the transaction that saves the channel. It uses small letters, digits and `-`. Each run of other characters becomes one dash. Legion drops dashes at the ends and uses the kind's ID if the result is empty.
- An ID that is taken, even by a removed channel, gets a suffix such as `-2` or `-3`. Two pairings can use the same name. The ID fits in 128 characters with its suffix. The console and commands use it. It is shown below the name on the channel page and stays the same after a rename.

### Legion decides, the channel follows

**Topics, menu and mode belong to Legion.** The owner changes them in `legion`, where they count at once. The channel gets [a command](#commands-for-a-channel) and applies it.

Legion does not read them back and does not adopt a change that somebody makes on the other side. A topic that Legion does not know has no purpose, so a message from there goes nowhere. The writer is told that nobody reads it.

Removing a topic ends its purpose and its right, and its waiting outgoing messages fail. Removing a channel does this for all its topics and stops its key and open calls. Letters that already arrived stay, without a way back. The ID of a removed topic or channel is not used again.

### A channel from a skill

**The general code knows no provider.** Everything that belongs to one is in its skill `legion-<kind>`: the texts of its pages, its calls, its limits and its program. Legion finds the installed skills and offers each kind under "Connect a channel". Another provider needs a new skill and no change in Post, in `legion` or in its pages.

| The skill brings | Where | Post and `legion` do |
| --- | --- | --- |
| Name, description and [capabilities](#capabilities) | Manifest `channel.json` | Show them and hold to them |
| Python packages | Optional `dependencies` in `channel.json` | Ask when needed during pairing and use a private Python environment |
| Options | Schema named by `options` in `channel.json` | Draw the fields in schema order and check the values |
| [Pairing](#pairing) | Program | Draw the code and ask for the last yes |
| Reading messages, with writer, place, time and files | Program | Check rights, save and deliver |
| How to write for this channel: formatting, types of files, limits | Text for the Guardian | Nothing. The Guardian reads it |
| Sending a letter | Program | Queue it, repeat it and record the result |
| Carrying out [the commands for a channel](#commands-for-a-channel) | Program | Give the commands and wait for `done` |

```json
{
  "id": "lantern",
  "program": "channel",
  "name": "Lantern",
  "options": "options.schema.json",
  "description": "Talk to Legion from another device",
  "capabilities": {
    "toLegion": ["text", "files", "menu", "emojis"],
    "fromLegion": ["text", "files", "emojis"],
    "modes": ["simple", "topics"]
  }
}
```

Legion starts the skill's [program](skill-programs.md) with the Python of its package environment, or with Legion's Python when the manifest lists no packages. The program speaks the contract of an own program through a pipe. Post decides who may write and give orders. At open the program receives its own channel state, `options` and `secrets`.

### Pairing

**Built.** The Connect page shows the Legion name and the skill's fields. Connect checks the required values. If a new channel needs a package environment, Legion shows a scrollable package list before it starts the program. Yes installs the packages and what they need. No ends pairing.

The `pair` call carries all values together. Fields marked `writeOnly` go in `secrets`, and the other fields go in `options`. The code and final confirmation appear below the fields.

| Call | What the owner sees |
| --- | --- |
| `show` | Plain text, including a link |
| `code` | Six digits, shown as `482 913`. The code works once for ten minutes from the time it appears. Spaces do not matter |
| `wait` | "Waiting for the code…", until the program is done or the owner goes back |

At the end the program names the account and its address, and the person and place on the other side. With both modes, Legion sends the initial mode after confirmation. **Legion asks "Is this you?" itself, and nothing is connected before the yes.** The program returns the code for Legion to check. If a step fails, the owner sees the reason and can try again.

This is the way for a provider that gives a token.

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant K as Skill program
    participant V as Provider
    participant P as Post
    O->>L: choose the kind
    L->>O: name and fields from the schema
    O->>L: fill the fields and connect
    L->>K: pair with options and secrets
    K->>V: whose token is this?
    V-->>K: name and address
    K->>L: show the account, then a code
    L->>P: make a one-time code
    L->>K: six digits to wait for
    L->>O: account and code below the fields
    O->>V: code, from the phone
    V-->>K: code, with the writer and the place
    K-->>L: account, person, place
    L->>O: Is this you?
    O->>L: yes
    L->>P: save all named secrets under a new reference in the safe
    P->>P: make the ID and commit the reference, options, person and place
    L->>O: What is it for?
```

Messages from anyone else are counted and dropped without an answer. To pair with another account, connect a new channel.

### Changing a skill channel's options

**Built.** Options shows the same fields as Connect. Enter changes one field. A required field needs a value. Clear an optional field to use its default or `none`. A saved hidden value shows as dots and its prompt starts empty. If the schema has no fields or cannot be read, the page shows one line in place of Options.

The program checks all proposed values with the provider and returns the actual account ID. Legion saves the checked values when the account matches. The writer and place stay paired. The running channel keeps its old values during the check and on a refusal. After a save it opens with the new values.

If another window saves during a check, Legion applies your field to the latest values and checks them all again. Different fields keep both edits, and the later save counts for the same field.

If the safe entry is missing or damaged, enter the required hidden values in Options. The page names the next field it needs. Legion checks the full set and opens the channel once all required fields are there.

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant K as Skill program
    participant V as Provider
    participant P as Post
    O->>L: change one field in Options
    L->>K: pair with options, secrets and expected_account
    K->>V: check values and identify the account
    V-->>K: account or refusal
    K-->>L: actual account or error
    alt same account
        L->>P: save the checked values
        P->>P: make open orders information if hidden values changed
        P->>K: open with the saved values
        L-->>O: Options saved
    else other account or refusal
        L-->>O: show the reason on the channel page
    end
```

A changed hidden value makes open orders from the channel information. The topics keep their right to orders for new messages. If the old secret could not be removed from the safe, the page tells the owner to stop it at the provider.

### An own program

**Built.**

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

The first call with the key connects the program. For an own program, Connected records the first use of its current key and can remain visible after the program stops. Only the owner has seen the key, so there is no other question. A new channel has no purpose yet, so until the owner chooses one it carries nothing. A key that nobody uses within ten minutes expires.

### Orders

**Built.** The switch is on the page of a talk topic. A session asks with `action: order` of `inbox`.

An order can approve what [only the owner may](#messages-from-outside), such as a merge. A talk topic starts without this right.

1. Only the owner in `legion` can allow it, for one topic at a time.
2. Name the Guardian, the repository and the topic and warn: **"Anyone who controls this channel can give orders in your name, including approving a merge or other dangerous work."**
3. Ask for a typed `yes`. Anything else leaves it off. If the topic is different by then, also in its mode, pairing, capabilities or the channel's name, nothing is switched on and Post asks again. Switching off asks nothing.
4. The right ends when [the topic changes](#when-a-topic-changes) and when a capability that it needs goes away. It also ends when a named topic goes to rest or the part outside the topics changes mode. [A new key](#changing-a-key) keeps the right, but orders that are still open become information.

Each right has its own ID, and Post records it with each order that arrives. An order is open while its letter is new or taken. When a right ends, its open orders become information. A new right does not revive them. When Post sees an edit it cannot yet tell is unchanged, it makes every unfinished earlier version in that topic's current history information. This includes same-text edits that are informational or change the known quote or writer. An unchanged edit spares only the matching letter. When an edit returns to text whose earlier letter was already superseded, it can become a new letter. The order check says that a newer version was sent, even if Post refuses the edit. If Post later verifies that the files match, the edit can still become a new letter under the usual rules. A message that arrives after a saved edit of it in the same topic history gets no order right.

**A message is an order only when it was surely written under the present right.** The right that Post finds when the message begins to arrive must still be the right when Post accepts it. Clocks differ, so for every program Post counts the stated time a minute earlier, or the time of arrival a minute earlier when that comes first. The counted time must be:

- after the right was given,
- after the last change of the chosen menu item,
- less than three days before the arrival.

A stated time more than a minute ahead of Post gives no order. So a repeat that Post no longer recognises is never a second order. A message that misses any of this is the owner's word. So messages count from a minute after the switch. The page names the first whole minute after that. When Orders is off again by then, the page says so.

**Directly before the protected action, the session asks Post again.** It names the letter and the repository that the action changes, or none. It does not guess the repository from the folder it works in. If it is not clear, it asks the owner. For the owner's word without a right, the answer asks the owner to write it again only when the topic it came from is unchanged, takes orders now and allows this Guardian and repository. For topic letters, Post allows the action when all of these are true:

- This session has [taken the letter](#the-life-of-a-letter) and it is not done.
- The letter is still an order. Its original right is still alive and belongs to this session's Guardian.
- The topic allows that repository. A topic for shop cannot approve a merge in blog, or an action outside any repository. A topic for any repository can.

The session then looks whether the action was already done.

The answer is allowed, or not allowed with one sentence that tells the session to ask the owner. Post checks all of this in one read at that moment and keeps nothing. **Post cannot stop a session from acting. It only answers the question.**

If the topic does not allow the repository, the Guardian says so and asks in a topic that does, or in its session on the computer. If Post cannot check, the action is refused.

The owner is told on the computer when a right changes. **Built** on the page of the topic. Elsewhere the mark ◆ goes away.

### Dashboard answers

Post can save a selected answer to a handoff question as an order addressed to the
Guardian who asked. The letter starts with the answer and carries the question,
details, link and choices. The envelope shows Dashboard as the sender.

Post checks and saves the answer in one write transaction. A repeat returns the
first answer and its state, and tries the wake again while the letter is new.
The same question can receive a new answer if a later handoff save still asks
it after the earlier letter is done. Deleting or expiring that finished letter
also lets Post accept an answer without a later save. A computer clock change
can make a handoff save look newer or older than the finish, so Post can accept
an answer too soon or keep the first answer until a save has a later time.
The status lookup returns the latest order's choice, state and finish time by
question ID. Post stores the question ID and asking session in existing letter fields.

The notice goes only to the asking session. The letter waits in the Guardian's
mailbox if that session cannot be woken. Other sessions see which session the
answer is for. Putting the letter back keeps the chosen answer and makes it
new again. Giving the letter to another Guardian makes it information and lets
the owner answer the question again.

Any session of the same Guardian that takes the order may act on its full
question, since sessions can work as one Guardian.

The session holding the unfinished dashboard order gets the scope sentence
“This approves only the answer to its question, never deleting, spending,
installing or giving access.” This check uses the question's scope and needs no
topic or repository match.

## Carrying messages out

**Built** in Post. The service sends ready entries to skill programs. Own programs can read their ready entries and receive a signal when more are ready. The host runs one maintenance task to check waiting entries, delete letters whose time is over and clean up expired packs. A retry is ready again when its recorded time is due. Maintenance signals retries when they become due. The transport comes with the channel. The host waits for a ready or active mode change before starting entries for named topics in a skill channel. A channel can send any ready entry independently of the other entries.

**Built** for own-program HTTP, the channel pages, menu actions and emojis.

Post saves a message once and keeps one outgoing entry per topic. Each entry has its own ID, so two topics of one program do not share a result. A reply on its [way back](#the-way-back) has an entry too. A slow or broken topic does not hold up the others.

The topic list and context show the Guardian's failed and unconfirmed counts and up to five failures, newest first. Each failure shows the channel, the start of the message or the emoji and its letter, and the reason when known. A send receipt includes the counts and names the topics that Post **accepted** the message for. Delivery comes later and can fail.

- Before it hands a message over, Post checks again that the topic still exists, still has the same purpose and text and still allows the message. For the way back it checks only that the topic has not changed. A change that rules out the message ends the entry. A folder or Guardian that cannot be checked leaves the entry waiting.
- A temporary failure stays in the queue. An entry that is not delivered within three days ends.
- A message counts as taken once the program has read it or one of its files. A message that was never taken, or that the channel reports as failed, is failed. A taken one that gets no result in time, or that Post ends for its own reason, may have arrived.
- When a channel reports that a message may have arrived, its entry is unconfirmed. Post does not send it again. The page of the channel and the sender see it apart from failed entries, as "may have arrived". The Guardian asks the owner before it sends the message again.
- The page of the channel shows failed entries. The owner can send a failed message again while Post still keeps it. It goes as a new entry, and only if the channel still allows it. The old entry stays marked as sent again, whatever the channel reports about it later. The sender sees one line with their number in its next answer from Post and in its [context](guardians.md#what-is-in-it). Post sends no letters about failures.
- An entry without a result is offered again, so a crash between sending and recording can send a message twice. Post passes the entry ID along, so that a program can recognise the repeat.
- An entry that was delivered, failed or is unconfirmed is kept for three days. The pack stays as long as one entry needs it. Removed channels and topics keep only their IDs.

### Calls for an own program

**Built.**

| Call | Meaning |
| --- | --- |
| `GET /channel` | Is this key accepted, what is the channel's ID, what may it do, and what must it look like: its mode, its topics, each with ID and name, and its [menu](#the-menu) when it has one? |
| `POST /channel/emojis` | Bring the owner’s emoji on a Guardian message |
| `POST /channel/letters` | Bring a message with all its files in one `multipart/form-data` form. It carries the program's own message ID, so a repeat is recognised, and the time it was written. It can name the message that it `answers` |
| `GET /channel/entries` | List ready messages and [commands](#commands-for-a-channel). Command fields match the single-entry answer. Message text and files are in the single-entry answer |
| `GET /channel/entries/{entry}` | Fetch one entry as JSON |
| `GET /channel/entries/{entry}/files/{file}` | Fetch [one file](#files-for-a-program) of a message |
| `GET /channel/entries/{entry}/files` | Fetch all files of a message in one ZIP, or some of them with `?file=f1&file=f2` |
| `POST /channel/entries/{entry}/result` | Report [what happened to it](#results-and-message-ids) |
| `GET /channel/events` | Optional: keep the line open and get the IDs of new entries at once |

The [service description](service.md#the-description) is the home of the fields, answers and errors of these calls. See the [Post refusal table](#post-refusals) for the JSON body and codes.

In the multipart form, the first part is `metadata` without a filename. Its JSON fields are `id`, `written_at` (Unix seconds), optional `topic`, `answers`, `edits`, `sender`, `forwarded`, `informational` and `menu`, and a `manifest` with `text` and `parts`. In a talk topic, the paired writer's own words or voice carry the owner's word. `sender` names anybody else who wrote it, and `"sender": null` says that the program does not know the writer. `forwarded: true` marks text that was passed on. These make the message information, along with a blank name or `informational: true`. Use `informational: true` for a sticker rendered as text. A program leaves `sender` out only when the owner wrote the message. `menu` is one [command](#the-menu); anything else is refused as an invalid message. Each part declares `part_id`, `display_name`, `size`, a SHA-256 `digest`, optional `type` and optional `voice`. Send the attachment bytes as form parts named by their `part_id`. Each attachment form part needs a filename.

For an edit, use a stable new `id` for that version, the original provider message ID in `edits` and the edit time in `written_at`. Send the whole text and all files. Send the versions of one message in order and finish retrying one before sending the next. Use `answers` for a reply to a Guardian's message. The outgoing `message` field gives the provider's original message ID for both replies and reactions.

The event stream sends each entry ID as a JSON string in an SSE `data` field. Poll `GET /channel/entries` on reconnect. Each command result can carry `topic_id` when reporting a successful topic add. Message results can carry `message_ids`, and a retry can carry `retry_at` in Unix seconds.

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

Each file has its own address and comes as plain bytes with its type. So the program needs no special reader and saves a file directly to disk. If a download breaks, it asks for the rest with an HTTP `Range` and does not start again. `voice` marks a recorded message. To get several files in one call, the program asks for a ZIP. In it each file starts with its ID and its position in the message, such as `f1~1-page.png`. The position keeps names unique even on systems that ignore case. Post writes the ZIP while it sends it and does not compress again. A broken ZIP starts again, so for very large files the single addresses are better.

A retry takes the entry off the list until its retry time. By ID, the entry and its files stay available until a result ends the entry. If a transfer is cancelled, the connection breaks so the program can retry the download.

#### Emojis

**Built.**

When a session takes a letter from a talk topic with a way back and `emojis`, Post queues 👀 to show that the Guardian has it. Taking the same letter again while it is held adds nothing. The sign is for the current version. A Guardian's own reaction for that version takes precedence when it is waiting or has arrived. Post leaves failures of its own sign out of delivery reports. A retake after reactions expire can put 👀 over the Guardian’s emoji.

A Guardian can put an emoji on a message instead of writing one. It comes as its own kind of entry and names the program's own message ID:

```json
{ "id": "e45", "kind": "reaction", "topic": "t7", "message": "m812", "emoji": "👀" }
```

- Which emojis exist is a matter of the channel. If it does not know one, it answers `failed` with the reason, and the Guardian can write a message.
- An emoji is one word or name without spaces.
- A new emoji of the same Guardian on the same message replaces a waiting one.
- The Guardian uses `react` of `inbox_write` on a letter it can read. An emoji goes back the [way a reply goes](#the-way-back), so only a letter from a talk topic can get one. A channel without `emojis` gets one sentence that tells the Guardian to write instead.
- `done` ends the entry. A failed one counts among the failed messages of the Guardian, and the Guardian's [context](guardians.md#what-is-in-it) names the letter and the reason. Its page does not send it again.
With `emojis` under `toLegion`, a program brings a reaction using `POST /channel/emojis`. Send `message` with the delivered message ID, and `emoji` with the new emoji or `null` to remove it. Include `topic` when the message ID alone is ambiguous. Use `null` for the part outside the topics. Post accepts reactions only on messages it still knows were sent by a Guardian. It keeps the newest emoji with that message. When the Guardian next reads or takes a letter from that topic, the letter includes the emoji and the start of the message in `owner_emojis`. The reaction counts as no letter or approval and wakes nobody. For a message sent in pieces, Post can miss an emoji before delivery ends or clear it when the owner removes an emoji from another piece.

#### Commands for a channel

**Built.**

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

- A channel gets topic commands with topics mode, `mode_update` with both modes and `menu_update` with a menu.
- A command names the wanted state, so a repeat does no harm. When Post refuses the result of a `topic_add`, the topic exists already. Read the entry again: it is now a `topic_update`. A newer change of the same thing replaces a command that still waits.
- The channel answers `done`, `retry` or `failed`. A page waits up to two seconds for the commands it just sent before drawing. It shows “waiting for the channel” before an answer and “the channel will try again” after a retry. After `failed`, or without an answer for three days, the page shows the reason and offers to send the command again. The state in Legion stays as the owner set it. A menu sent again is the present list.
- Messages for a new topic wait until its `topic_add` is done.
- A channel carries out one command for a topic, records the result and then asks for the next one.
- The answer to `topic_add` can carry the channel’s own ID, even after a rename or removal. Post uses it to update or delete that topic.
- A channel that was off or lost its state reads the wanted state with `GET /channel` and applies it.
- The program of [a channel from a skill](#a-channel-from-a-skill) gets the same commands and turns them into calls of its provider.

#### The menu

**Built.**

A channel that can show a menu offers the owner a list to choose from, such as the commands in a messenger. `menu_update` always carries the whole list of commands and descriptions. `GET /channel` gives the same list in `menu`:

```json
{
  "id": "e44", "kind": "command", "command": "menu_update",
  "items": [
    { "name": "status", "text": "What is running and what needs you" },
    { "name": "limits", "text": "How much is left on each account" },
    { "name": "dashboard", "text": "Open the dashboard" }
  ]
}
```

The owner changes the menu on the page of the channel. It belongs to the channel, not to one topic. Each item has a command, a description and one of these actions:

| Action | What happens |
| --- | --- |
| Status, Limits, Inbox, Dashboard | Legion answers in the same topic or main chat. This needs no Guardian and uses no quota |
| Message | The text that the owner prepared goes to whoever reads the topic where the item is chosen: its Guardian or a mailbox |

- `status`, `limits`, `inbox` and `dashboard` are reserved words. They always mean their own action. Post includes `dashboard` in every channel menu.
- A typed command alone in a message, such as `/status`, is the same as a choice, including when it arrives as an edit. A typed command that the menu lacks, and is not reserved, is an ordinary message. A choice of such a command is answered as for a changed topic, because its item is gone. What goes on as text needs `text` to Legion, like typed text.
- A choice written before its item last got another command, action or text is answered as for a changed topic, also when the item changes while the message arrives. A new description changes nothing.
- Only the owner's own choice gets a Legion answer. From a named sender or as forwarded text it goes on as information, as does a Message item.
- The answer is an ordinary message entry without a letter. The receipt of the choice says `accepted` without a letter ID, and the answer follows. A repeat of the same choice is not answered again. A read that fails is answered with one sentence.
- A choice written before its topic changed is refused. The answer goes out only while that topic is unchanged and the channel still has its menu. Otherwise it is dropped. A reply to an answer is an ordinary message.
- Status, Limits and Inbox answer with short Markdown for chat. The answer leaves out paths, commands to type and technical errors.
- Dashboard uses the current Address for other devices under Options → Service. It sends a bare link ending in `/dashboard`, or gives the settings location when the address is empty.
- The default descriptions are “How Legion is doing”, “What is left on each account”, “Letters that wait” and “Open the dashboard”. A Message description starts with its prepared text. A description that matches the default follows it when it changes.
- Legion reads the answers one after another. Those that still wait when the service stops are dropped.
- A Message item without a prepared text sends the command itself. The prepared text is always text, also when it is a command such as `/status`.
- For a Guardian, a message counts the same as text that the owner types in that topic, not more.
- In a topic without a Guardian the prepared text goes to a mailbox, as information. This is the mailbox of the topic's repository. If the topic has no repository or several, the letter waits in the [Inbox](console.md#interactive-pages) without an address, and the owner gives it to a Guardian. A topic without a purpose, or a stopped one, carries no prepared text, and the writer is told that nobody reads it.
- A choice comes back as a message with the command, such as `"menu": "status"`. The program does not see the prepared text. A typed `/status` means the same.
- Only a person in `legion` changes the menu, because the prepared text speaks for the owner.
- A command has up to 32 small letters, digits or underscores.
- The menu needs incoming `menu` and outgoing `text`, because Legion answers in the channel. Post queues the full menu at service start for paired channels that support it, and when a channel gets its menu back.

#### Results and message IDs

`Queue` decides what is ready and in which order. `Delivery` hands over packs and records results. `History` shows settled entries and resends failures.

Each outgoing entry records its kind, such as a reply or a test, and its delivery outcome. Post also records when a newer entry replaces it or the owner sends it again. The queue and counts use these values, and the pages turn them into words.

| Result | Meaning | What Post does |
| --- | --- | --- |
| `done` | The command or reaction is carried out. Not for a message | Ends the entry |
| `arrived` | The message is there. Only for a message. The result can list the IDs of the messages that the letter became | Ends the entry |
| `retry` | Not now, with a time if the program knows one | Offers the entry again after that time, or after a short pause without one. The limit of three days stays |
| `unconfirmed` | It may have arrived. Only for a message | Does not offer it again. Only an own program can later report `arrived` or `failed` |
| `failed` | It will not arrive, or the command cannot be carried out | Ends the entry |

`failed` can carry a `reason` of `unavailable`, `unsupported`, `too_large` or `rejected`.

A final result from the channel stands. An own program can replace a failure that Post set before it heard back. If only some messages of a letter arrived, the program reports `failed`, or `unconfirmed` if it is not sure, with the IDs of those that arrived. It does not report `retry`, because that would send them twice.

One letter can become several messages, for example a long text in parts or a file on its own. A reply to any of them finds the same letter. Post keeps the IDs with the entry. When a channel reuses an ID, the newer entry takes it.

`answers` holds a message ID from a result. Post looks for it only in the topic that the message names. The letter stores the Guardian’s original message ID in a quote column, so the session knows which question the answer is for. A reply between Guardians stores the ID of the letter it answers. A channel that does not know the provider’s message ID leaves out `answers`, and then the session asks again.

## Keys

**Built.** For a skill, `SystemSafe` keeps the channel’s named secrets together through the Python package `keyring`. It names the safe of the system itself, so no plugin of `keyring` can write the key into a plain file. Tests use a safe in memory.

Every call from a program carries its key:

```http
Authorization: Bearer ps-<random text>
```

The key alone says which channel is calling. A name inside a message proves nothing. Post looks up the key on each call, so a removed key stops working at once.

| The call has | Answer |
| --- | --- |
| A known key and an allowed action | Accepted |
| No key, or an unknown or old one | `401`, and nothing is stored |
| A known key, but an action the channel cannot do | `403`, and nothing is stored |
| A message to an unknown or removed topic in topics mode | A receipt that says nobody reads this topic |

| Key | Does Post need it again? | How it is kept |
| --- | --- | --- |
| `ps-` key of a program | No, it only checks it | A fingerprint in a dedicated column of the channel row. The key cannot be read back |
| Named `writeOnly` values, such as a bot token | Yes, to call the provider | In the system's safe: Credential Manager, Keychain or Secret Service |

Post stores the other options with the channel. Legion keeps provider secrets out of settings, state, logs and errors. It replaces each secret in incoming text with `[hidden]`. It does not search files. A computer without a safe cannot pair a channel that needs a token. While the safe is locked, the channel shows "waiting for the safe" and Post tries again. Deleting a channel removes it from Post and stops its program. Legion then removes the key and the private folder independently. If either cleanup fails, the owner is asked to stop the key at the provider. At startup the service removes unused channel folders.

### Changing a key

**Built.** An own program gets a new key through its channel page. For a channel from a skill, use [Options](#changing-a-skill-channels-options).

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
- The page that shows a new key closes when another window changes that key.
- The old key ends every open line and unfinished call that uses it. The channel is off until the program has the new key. Messages wait meanwhile.
- Orders that came with the old key and are still open become information, because somebody else may have sent them. The topics keep their right to orders for new messages.
- Topics, purposes, the menu and waiting messages stay.
- A program cannot change its own key, because then a stolen key could lock the owner out.

## Protecting the door

**Built** for the local host, Guardian, pairing and own program calls.

- Every path keeps the checks for the address and the origin from [the local door](service.md#the-local-door). Which key opens it depends on the path:

| Path | Key | Where the key is kept |
| --- | --- | --- |
| `/channel` and everything under it | The key of that program | A fingerprint in Post |
| Everything else | The service's own key, new at each start | The state file of the service, readable by this user |

- The key is checked before a message is read. One key is not tried in place of the other.
- Each call of a program is also checked against its capabilities, its topics and, for a waiting message, whether it is meant for this program.
- A program's key opens only `/channel`. It cannot stop the service, pair, change settings or see another channel. The service's own key cannot act as a channel.
- Each channel can bring 60 new messages per minute and keep 1,000 incoming letters waiting or taken per topic. Edits count toward the minute limit and need room if they would add a letter. An unchanged edit gets a `dropped` receipt at the minute limit. See [how Post handles orders when an edit arrives](#orders). An own program gets HTTP 429 with code `rate` at the minute limit or `backlog` when a full topic refuses a letter. At the minute limit, Post answers a skill program with `rate` and the program retries the same message after a pause. The backlog refusal is permanent. Sending continues in both refusal cases. A repeat with the same ID and contents keeps its existing receipt. There is no limit for [files](#size-and-number-of-files).
- Pairing, changes of rights and refusals are recorded without message text or keys.
- The service publishes its `address` as `127.0.0.1:<port>` in `<home>/.legion/service/address.json`. A program that cannot connect reads the file again. The port can change, and a reader holding the file open can delay its replacement.

A channel that carries orders must be trusted: it can lie about who wrote a message. A program that runs as the same user can read that user's files. These checks do not protect against it.

## Owner channel calls

The service status includes each channel's ID, name, kind and connection state. It uses the connection words from Channels and a general failure message for provider details. When live state is unavailable, Status reads the saved channel identities and shows Unknown.

These calls use the same service key as Inbox and reject a Guardian call ID. The channel list gives each channel's settings, connection state, topics, waiting messages, failures, unconfirmed messages and pending commands. Each topic has `stopped`, a `reason` when stopped, `orders` and `revision`. For own programs, add and replace-key calls return the channel's `id`, address and key. The key is shown only in that answer. The answer includes `issued`, the time the key was made. The list gives the same time as `key_issued`.

| Call | Meaning |
| --- | --- |
| `GET /post/owner/channels/kinds` | List installed skill manifests without loading their code |
| `POST /post/owner/channels/pairing` | Start with `action=start`, `kind`, `name` and a `values` object keyed by field name. Send the returned `session` with `poll`, `install`, `again`, `confirm` or `cancel`. Use the new session returned by `again`. Only `confirm` after proof saves the channel. The `connected` answer gives the channel ID |
| `GET /post/owner/channels` | List channels and their state. For a skill channel, `channel.binding.hidden_fields` lists saved hidden field names |
| `POST /post/owner/channels` | Add an own program with `name`, `mode` and `capabilities`. The answer gives the generated `id` |
| `PATCH /post/owner/channels/{channel}` | Change one thing: `name`, `mode`, own program `capability` (`group`, `value`, `on`) or `menu` (the item's `id` with `add`, `remove`, `command`, `description`, `action` or `text`). An item keeps its ID when its command changes; a program never sees it. `ends` lists the IDs of the places that the owner agreed to stop or take orders away from. `null` is the place outside the named topics. When more would end, the answer is 409 and nothing changes |
| `PATCH /post/owner/channels/{channel}/options` | Change one field of a skill channel with `field` and `value`. Send an empty value to clear an optional field. On success, the answer can name the next required hidden field or carry a warning from the safe. Otherwise it is an empty string |
| `POST /post/owner/channels/{channel}/key` | Replace an own program key after owner approval |
| `DELETE /post/owner/channels/{channel}` | Remove the channel. The body names in `ends` the topics that the owner saw. When there are more, the answer is 409. Success returns 204, or 200 with a `warning` if the key or folder could not be removed |
| `PATCH /post/owner/channels/{channel}/topics?id={topic}` | Change a topic: `name`, `purpose`, `what_to_send`, `what_comes_in`, and `guardians` or `repositories` as `action` (`any`, `only`, `add`, `remove`) with `value`. An ID that does not exist yet adds a topic when `name` is given. Omit `id` for the place outside the named topics |
| `DELETE /post/owner/channels/{channel}/topics?id={topic}` | Remove a topic |
| `PUT /post/owner/channels/{channel}/orders?id={topic}` | Allow [orders](#orders). The body is the `revision` of the topic that the owner saw. It changes with the topic's name, purpose, Guardian and repository, and with the channel's name, mode and capabilities. When it is different now, the answer is 409 and nothing changes. Only the pages of `legion` call it |
| `DELETE /post/owner/channels/{channel}/orders?id={topic}` | Switch orders off |
| `POST /post/owner/channels/{channel}/entries/{entry}/resend` | Send a failed message, or the latest failed command for its topic, again |
| `POST /post/owner/channels/{channel}/test` | Send a test message to one `topic` by the normal way out. `null` is the place outside the named topics. `mode` is the mode that the owner saw. If it changed, nothing is sent |

## Service boundary and extension

The host opens one store under the host lock, builds the doors with their dependencies and closes the store after its workers finish. Python callers use `legion.services.post.letters`, `legion.services.post.channels`.

| Class | Job |
| --- | --- |
| `Letters` | Save, list, read and change letters for a verified session. |
| `OwnerInbox` | Read and change the owner's Inbox. |
| `LetterDoor` | Handle verified session calls for letters and messages to topics. |
| `InboxDoor` | Handle Inbox requests from the owner and verified Guardians. |
| `ChannelDoor` | Handle the owner's channel, topic, key and delivery requests. |
| `ProgramDoor` | Handle requests from programs with a current channel key. |
| `SkillChannels` | Pair skill channels and run their listeners. |
| `ChannelMailbox` | Receive channel messages and save letters. |
| `PostNotices` | Wake eligible sessions when a letter becomes available. |
| `Channels` | Manage channel configuration and pairing. |
| `Topics` | Keep topic settings and resolve their addresses. |
| `Queue` | Order outgoing entries. |
| `Delivery` | Hand over entries and record results. |
| `History` | Show settled entries and resend failures. |

Channel intake carries a program grant or a skill binding revision through the save. A skill call supplies the full manifest with file sizes and digests, plus the file paths. Inbox rows with an attention reason carry its kind and detail alongside the reason text, so the console can use the Guardian's display name.

Keep HTTP and process lifetime in `host/` and Post rules in `services/post/`. Use `core/` for shared path and launch checks. Open Post before publishing readiness. At shutdown, stop admitting work, allow a bounded drain and close storage before releasing the host lock. An interrupted upload follows the same recovery rules as a crash.

Keep the names and ways of single tools out of Post's routing and storage.

### Add a channel skill

1. In `plugins/legion/skills/legion-<kind>/`, write `SKILL.md` for the Guardian. Explain formatting, file types, sizes and limits. Copy the [manifest example](#a-channel-from-a-skill) into `channel.json`. Match the ID to the skill folder suffix and put `__main__.py` in the folder named by `program`.
2. Read and write the [pipe contract](skill-programs.md#the-contract-through-the-pipe) in UTF-8. Add any [pinned packages](skill-programs.md#the-manifest) to the manifest. A program with packages uses its own environment. Keep provider diagnostics and keys out of files and output. Stop provider calls and exit when stdin closes.
3. Put `ChannelOptions` in `options.py` beside `__main__.py`. Name the generated schema in `channel.json`. See the example below.
4. On `pair`, read `options` and `secrets` from the call. Use `show` for the account and `code` and `wait` for the owner to prove who they are. Consider only new messages of six digits after removing spaces. Confirm the matching message at the provider. If that drops earlier messages, document that the writer can send them again. Return the account, address, writer ID, person, place ID and received code. Legion checks the code and asks “Is this you?” The safe stores all named secrets together. Windows Credential Manager allows 1,280 UTF-16 code units for the whole JSON entry.
5. On `open`, read `options` and `secrets` again. Restore the cursor, mode and topic IDs from the private folder. Clear its `downloads` folder. Bring letters with stable IDs, provider times and Legion topic IDs. Omit `sender` for the owner's words. Bring a stranger's IDs to Post for counting and skip their downloads. Tell only the paired person about a local refusal. On a Post answer, attempt the reply once and advance the cursor. Keep the cursor on a temporary error.
6. Handle `entry` while polling the provider. Post can send one entry per topic at a time. Read files by path in blocks. Return a [result](#results-and-message-ids) with all known message IDs. Save a new provider topic ID before answering `topic_add` and reuse it on a repeat. Return `retry` for a command that arrives before its mode is on. Report a lost connection with `problem`.
7. Exercise the program with in-memory input and a fake provider. Use [Lantern](../../tests/python/legion/test_skill_channels.py) as the example of a service test and run the repository checks. Test EOF and process errors through the pipe.

```python
from typing import Literal

from pydantic import BaseModel, Field


class ChannelOptions(BaseModel):
    tenant: str = Field(title="Tenant", description="The name of your workspace", pattern=r"^[a-z]+$")
    region: Literal["river", "quill"] = Field("river", title="Region", description="Where your workspace lives")
    key: str = Field(title="Key", description="Paste the key for your workspace", json_schema_extra={"writeOnly": True})
```

Run `tools/generate.py` in the repository's Python environment. It generates the schema and `--check` checks it. Every field is a string. The schema uses titles, descriptions, required fields, `writeOnly`, choices, defaults and patterns. An optional visible field can use a default. A hidden field cannot have a default. The generator shares its schema code with [tool role options](tool-roles.md#options).


To connect a session, let it pull its mailbox. Wake can signal that mail waits after commit. A missed notice has no effect on delivery or handling.
