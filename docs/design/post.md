# Post

Post carries letters between mailboxes. A mailbox belongs to **one Guardian in one repository**. If the same Guardian works on two projects, opening one project's mail cannot read or settle the other's.

The [Legion service](service.md) supplies one local host per user and Legion home. The owner installer enables it, including start at login where available. Worker and container installs omit it. The running host serves health and shutdown. [Channels](channels.md) and the [Guardian inbox](coordination.md#dispatches-handoff-inbox-and-notes) describe the tools sessions use.

**Built.** The Python mailbox store and private local HTTP operations for verified Guardian addresses. Channel and session integration are future work.

Post replaces the Guardian inbox and queue in `services/channels/_inbox.py` and `_queue.py` once sessions use Post. The current sessions still use those modules.

```mermaid
flowchart LR
    A["Guardian in project A"] -->|closed pack| P
    C["Paired channel"] <-->|closed pack| P
    subgraph Host["Legion service"]
        P["Post"] --> X["Mailbox for river in project A"]
        P --> Y["Mailbox for river in project B"]
        P -.->|mail waiting| W["Wake"]
    end
    S["Sessions for river in A"] -->|pull| X
    T["Sessions for river in B"] -->|pull| Y
    W -.->|notice| S
    W -.->|notice| T
```

Post uses plain code to check the sender, save the pack, route it and record what happened. It runs without an open session. The overseer interprets requests, assigns jobs and judges approvals. Neither Post nor the launcher chooses who should do a job.

## Addresses and access

**Built.** Address identity, mailbox scope and local launch proof. Owner administration and channel rights are future work.

A Guardian is a personality with a list of possible channels. Jobs belong to that Guardian. Any number of sessions can work as that Guardian, including in the same repository. There is no Guardian lease, exclusive session, takeover step or refusal because a Guardian is awake. No session reserves a mailbox. Only a channel is exclusive. Its paired destination can be active in one place at a time. A mailbox can have several channels.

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

## Pairing and authority

**Not built.**

Every channel starts without permission to command, including Telegram and external plugins. Its type limits what the owner can grant. Pairing proves the route. Command permission requires a separate decision.

| Kind | Can send out | Can bring information | Eligible to bring commands |
| --- | --- | --- | --- |
| Duplex | Yes | Yes | Yes |
| Broadcast | Yes | No | No |
| Command | No | Yes | Yes |
| Information source | No | Yes | No |

Mail between Guardians uses a mailbox route.

1. The owner starts pairing on the computer, selects the mailbox, channel and kind, and supplies any provider credential privately. No channel or session can initiate its own grant.
2. A short-lived, single-use code crosses the channel. For incoming mail the owner sends it from the intended place and identity. For broadcast the owner reads it at the destination and enters it on the computer.
3. Show the exact destination and incoming sender for local confirmation. Bind only that place, topic where applicable and person. Test the direction with one information letter. Drop and count unpaired traffic without replying.
4. Only the owner on the computer can request command permission for this pairing. Name the channel and mailbox, then warn **“Anyone who controls this channel can give orders in your name, including approving a merge or other dangerous work.”** Require an explicit yes. Silence, cancellation and a reply from the channel leave commands disabled.
5. Notify the owner on the computer when the right changes. Send a content-free notice through the owner's other verified private outgoing routes. Never broadcast security notices publicly.

Label every incoming letter **information** or **owner command** from the verified route and the permission at acceptance. An explicit owner approval on an authorized command channel counts, including for a merge, subject to the project's gates. Internal mail cannot grant approval. No text, attachment, forwarded message or sender field changes authority.

Revocation takes effect immediately. Keep the original source and grant record for audit. Before presenting or acting on a command, check that the very same grant remains valid. Revoked commands have information value only. A new grant cannot promote earlier letters or restore a revoked approval. Reject a command when the grant cannot be checked. Unpairing disables the route and ends its permissions. No grant can undo an action already performed.

## Channel delivery

**Not built.**

A channel carries packs. Post owns pairing, routing and rights. A channel reply returns through the originating binding if it allows sending. A new outgoing letter names one permitted route. Never fall back to another channel. Built-in channels use a Python `Protocol`. An external channel is a separate program in any language. It uses HTTP through the same local door. No tool-specific plugin or shared Python package is required.

Identify channel repeats by the pairing and the provider's message scope. A repeat keeps the recorded authority.

| HTTP operation | Meaning for this channel |
| --- | --- |
| `POST /channels/{id}/letters` | Submit an incoming pack with the provider's message ID, place and sender |
| `GET /channels/{id}/letters` | Pull a bounded list of outgoing letters awaiting a result |
| `GET /channels/{id}/letters/{letter}` | Fetch one complete outgoing pack |
| `POST /channels/{id}/letters/{letter}/result` | Record delivery or a failure for that outgoing letter |
| `GET /channels/{id}/events` | Optional server-sent events (SSE) with letter IDs only |

Pull works on its own. Pull again after a restart or a lost event. Keep outgoing mail available until a result arrives. A temporary failure leaves it pending. A permanent failure returns an information notice to the sender without echoing private content. A final result is safe to repeat. The first final result closes the outgoing record and starts the same seven-day retention period. Do not send a failure notice about another failure notice. Transport success says nothing about whether a person acted. A crash between sending and reporting can repeat the send. Use the letter ID for provider deduplication where possible. Status shows last contact or an open stream without a separate health call.

### Protecting the door

**Not built.**

- Keep the host's loopback, exact single Host, no Origin and single Authorization checks on every path. Leave generated docs, schema pages and telemetry off. Authenticate before reading a pack.
- At pairing give the program a distinct random credential through a private handoff. Keep only its verifier in Post. Use the Authorization header. Never expose credentials through addresses, logs, status or errors. Publish a separate address-only record for external programs while the host runs. Clients reread it on reconnect, require loopback and disable proxies and redirects.
- The door checks the credential appropriate to the route. Only a recognized channel method can accept channel credentials. Unknown routes and host management retain the host guard. A channel cannot stop the host, pair, change permissions, select another mailbox or access another channel's letters. The host key alone cannot act as a channel.
- Check the route and direction on every call, the paired place and sender on input, and letter ownership on output. Apply rate, count, size and storage limits per channel. Renewing or removing the credential invalidates it and closes its streams immediately. Recheck permissions before release of a pack and before committing an upload or result.
- Record pairing, rights changes, refusals and the source of each command without letter content, credentials or raw request bodies. Bound the records and aggregate repeated refusals.

A trusted channel program can misrepresent who spoke through it. A program with the same operating-system user's file access may read that user's data. Local checks cannot isolate a hostile process with those rights. Grant command permission only to a channel the owner trusts.

### Telegram

**Not built.**

Post owns the bot connection independently of sessions. One bot can serve multiple mailbox topics. Each paired topic has a single destination. Send with the explicit topic ID, including replies. Keep a separate Legion topic for service notices. For a message from the verified owner in “All”, ask “Who should take this?” and offer the paired destinations. A routing choice alone grants no command authority. Never infer the target from a running session.

Use a dedicated test bot to verify topic routing, incoming and outgoing file limits, the provider's retention window and recovery after a stop. A provider can discard updates during a long outage. Post's durability starts at acceptance. For an existing bot, stop the other reader, remove its binding and pair afresh on the computer. Never share polling with a tool plugin or inherit command permission.

## Service boundary and extension

**Built.** The Python contract and lazy singleton registration in the Post package. The host container wires the Post door for each run. The door opens its store under the host lock and closes it after its workers finish.

Keep HTTP and process lifetime in `host/`. Put the new Post rules in `services/post/`, using `core/` for shared path and launch checks. Reuse the host lock, private service folder, rotating log, FastAPI app and Uvicorn runner. Open Post under the lock before publishing readiness. During shutdown stop admitting work, allow a bounded drain and close storage before releasing the lock. An interrupted upload follows the same recovery rules as a crash.

Use the owner's `ps-dependency-injection` (`ps.di`) throughout. The host container wires constructor dependencies in one place. Shared services are singletons. Per-operation objects are transient. Legion owns FastAPI request middleware and closes request resources. There is no third lifetime. Route handlers request only what they use.

Give each class one job and its own file. Use a few cohesive named types for addresses, packs and delivery records. Use `Protocol` contracts at boundaries and named fields for data, never data tuples. Group platform differences by platform. Keep Claude, Codex and Copilot out of Post's routing and storage.

To add a channel, implement the same pack and result operations, enforce its provider limits and prove pairing, denial and replay with a test source. Keep rights checks in Post. To connect a session, let it pull its mailbox. Wake can signal that mail waits after commit. A missed notice has no effect on delivery or handling.
