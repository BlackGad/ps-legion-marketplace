# Coordination between overseers

**Status: planned.** Nothing on this page is built yet. Today one overseer holds the repository lease and every other session is refused (see [Lease and handoff](../../DESIGN.md#lease-and-handoff)). This page describes the replacement. Each section says which step ships it; see [What each step ships](#what-each-step-ships).

Several overseers (Guardians) can work in one repository at the same time. No one holds a lease. Each overseer changes state only through Legion's API (CLI and MCP), and each write says what the overseer last read. Legion keeps a short activity window of recent changes. A write that would overlap a change the overseer has not seen is refused with that change listed, so the overseer rereads and tells the owner, for example "codex-a already started planning milestone X".

The design keeps to a few entities and one conflict rule:

| Entity | What it is |
| --- | --- |
| Activity window | The last 1000 changes to the repository's state, newest last. Temporary, not history |
| Entry | One change: a stamp, who made it, short text and the keys it touched |
| Stamp | The time of an entry, unique and rising |
| Key | A short name for one thing that can change, such as one task or one goal's milestone order |
| `seen` | The stamp an overseer's last read returned |
| Guardian identity | The Guardian launch receipt that names this repository |

History stays where it is: every strategy write is still its own Git commit, and closed items still get receipts in the yearly history files. The window only answers "what changed since I last looked".

## The activity window

The window is the file `<code_root>/.legion/temp/activity.jsonl`. It is ignored by Git, lives beside `locks/strategy.lock` and is removed by `dismiss`. Each line is one JSON entry:

```json
{"stamp": "2026-12-17T10:00:00.123456Z", "by": "my-guardian", "what": "milestone set: 1765965600-auth stage review", "keys": ["milestone/1765965600-auth"]}
```

| Field | Meaning |
| --- | --- |
| `stamp` | UTC time with microseconds in a fixed width, so stamps compare as text |
| `by` | The writer's Guardian ID. Empty when the writer is unknown: a session without a Guardian identity, or an edit made outside Legion |
| `what` | One plain line for the overseer to show the owner |
| `keys` | Every key the change touched |

Rules:

- Every write appends under the existing `strategy.lock`, in the same locked section that rereads the item, checks it, writes the files and commits. No new lock.
- The append comes after the files change and before the commit, so a failed commit still leaves a true entry.
- The file is rewritten atomically and keeps the newest 1000 entries. The size is a constant, not a setting.
- A stamp is `max(now, last stamp + 1 µs)`, taken under the lock, so stamps keep rising even when the clock steps back.
- A write that is skipped as already done appends nothing.
- One write touching several things appends one entry with several keys.
- Readers do not take the lock. They read the file once; the atomic replace gives them the old or the new file. On Windows a replace that meets an open reader retries briefly, and a reader retries once.
- A file that cannot be read or parsed is renamed aside to `activity.jsonl.bad` and the window starts empty. Old `seen` values are then unknown, so the next write asks for a fresh read.

## Keys

A key names one thing exactly; matching is plain string equality. The order of a collection belongs to its parent's key.

| Key | Covers |
| --- | --- |
| `goals` | The order of goals |
| `backlog` | The order of backlog items |
| `goal/<id>` | One goal and the order of its milestones |
| `milestone/<id>` | One milestone, its stage and the order of its tasks |
| `task/<milestone>/<n>` | One task. Milestone IDs are unique, so the goal is not part of the key |
| `backlog/<id>` | One backlog item |
| `file/<path>` | One state file, as a POSIX path relative to `.legion/state` |
| `dispatch/<id>` | One dispatch: start, collect, close |
| `handoff/<guardian>` | One Guardian's handoff |
| `notes/<scope>` | One layer of shared notes written by `remember` |

Keys for each strategy write:

| Write | Keys |
| --- | --- |
| Add goal, milestone or backlog item | The new item |
| Add task | The new task and `milestone/<m>` (its task order changes) |
| Set, or move to another status | The item |
| Move a milestone to another goal | `milestone/<id>`, the old and new `goal/<id>`, and every task of the milestone |
| Drop or close a goal, milestone, task or backlog item | The item and its parent (`goals`, `goal/<g>`, `milestone/<m>` or `backlog`) |
| Reorder | The parent: `goals`, `backlog`, `goal/<g>` or `milestone/<m>` |
| Pick up a backlog item | `backlog/<id>`, `backlog`, the new item and, for a new task, `milestone/<m>` |

Once outside edits are tracked, every write also carries `file/<path>` for each state file it changes. History rows get no key: they are only appended.

Using the parent key for order means a stage change on a milestone also conflicts with adding a task under it. That costs one extra read now and then and saves a separate kind of key.

Per-item `revision` stays. It is stored in the item files and still refuses a write built on an old copy of that item. The window adds what revisions cannot see: new items, order changes and changes to other items the write depends on.

## Reads and writes

Reads:

- `goals` and `backlog` list and show (MCP and `--json` CLI output) and the takeover brief return a top-level `stamp`.
- A read takes the stamp **before** it reads state. A change that lands during the read then shows up as after `seen`, which is safe.
- The stamp is the newest entry's stamp, or `""` when the window is empty.

Writes:

- `goals_write` and `backlog_write` accept `seen`, the stamp from the caller's last read. It is optional while the window is introduced and becomes required once every overseer write uses it.
- The result returns the new `stamp` for display. It is **not** a new `seen`. Only reads advance `seen`. Otherwise an overseer that wrote once could skip another overseer's change it never read.

The conflict rule, checked under `strategy.lock`:

1. If `seen` is not `""` and no entry in the window has that stamp, refuse: read fresh. This covers a trimmed, deleted or reset window.
2. Take the entries after `seen`. Leave out the caller's own entries: same non-empty `by` as the caller's Guardian ID.
3. If any remaining entry shares a key with the write, refuse and list those entries.
4. Otherwise write, append the entry and commit.

An entry with an empty `by` is never the caller's own, so changes from unknown writers and outside edits always count.

Refusals (one line per listed entry):

```text
changed since you read it (seen 2026-12-17T10:00:00.123456Z):
2026-12-17T10:02:11.000004Z codex-a milestone add: 1765965600-auth [goal/1765900000-login]
```

```text
read fresh: 2026-12-17T09:00:00.000000Z is no longer in the activity window
```

What the overseer does: keep the `stamp` from its latest read and send it as `seen` with every write. On a refusal, read again, tell the owner in one line what the other overseer did, and decide with the new state whether the write still applies.

## Where overseers may write

Roadmap and other overseer state writes run only from the repository's main checkout. A linked worktree has its own `.legion/` folder, so its window and lock would not be shared; a write from there is refused with a pointer to the main checkout. Members are refused as today.

## Edits made outside Legion

Overseers change state only through the API. Legion still notices when a state file changed some other way: a hand edit, `git pull`, a checkout or a merge of a branch that touched state.

- Legion keeps a map of the state files it writes (item JSON, order files, history files) with size, modification time and content hash, beside the window in `.legion/temp/`.
- At each strategy read or write, under `strategy.lock`, Legion compares size and modification time first and hashes the file when they differ (or always for small files, since some file systems keep coarse times).
- When files differ from the map, Legion appends **one** entry with `by` empty, `what` "changed outside Legion" and a `file/<path>` key for each changed, added or removed file, then updates the map. A pull that touched twenty files is one entry.
- The read that found them returns a stamp after that entry, so the reader has seen them.
- A write whose files changed outside Legion since the caller's `seen` is refused by the ordinary rule through its `file/<path>` keys: the overseer rereads first.
- Markdown companions and milestone notes are written by agents with file tools, so they are not tracked. A Markdown file is tracked only once an API writes it, as the handoff will be.

## Dispatches, handoff, inbox and notes

Dispatches:

- A dispatch request takes an optional `task_key` such as `task/<milestone>/<n>`. Admission refuses it with `active dispatch for this task: <id>` while another dispatch for the same repository and task key has not finished. The check runs inside the dispatch admission lock and journal transaction that already serialize reservations.
- Start, collect and close append an entry with `dispatch/<id>` (and the task key, when given).
- Any overseer of the repository can collect or close a finished run. The per-dispatch settlement lock and the journal transaction already keep two collectors apart.
- The journal is per Legion home. Overseers that use different homes do not see each other's dispatches; one home per host user is expected.

Handoff:

- Each Guardian has its own handoff file and writes it through an API that takes `seen` and appends `handoff/<guardian>`. An overseer reads the other handoffs to learn what the others are doing.

Inbox and nudge:

- Each Guardian has its own inbox, and the nudge goes to that Guardian's live session. `inbox read` reads the inbox of the caller's Guardian.

Notes:

- `remember` needs a Guardian identity, appends `notes/<scope>` and keeps its existing home-level locks.

Dismiss:

- `dismiss` refuses while another Guardian launch for the repository is awake, using the Guardian registration. It keeps the repository guard in the Git directory so it cannot race a write.

## Identity

- A write needs a Guardian launch identity: a launch receipt for this repository. The receipt's Guardian ID becomes `by`.
- Members are refused, as today.
- Until the lease is removed, writes without an identity are allowed and recorded with an empty `by`. After that they are refused.
- Several Guardians may be awake on one repository; each Guardian still oversees one repository at a time.
- The launch record that today carries the lease fields stays as the launch's identity (tool, account, launch ID); the conversation binding goes.
- For Codex, the conversation's thread ID is recorded on the launch at its first Legion call, so the launcher can save it for resuming at exit.
- The context pack goes to any Guardian launch whose receipt matches the repository. A plain pack refresh command replaces taking the lease after a takeover or compaction.

## Edge cases

| Case | Answer |
| --- | --- |
| An overseer writes, then writes again using the first write's stamp as `seen` | Not allowed: only reads advance `seen`. Its own entries never conflict, so it needs no new `seen` after its own write |
| A write lands while another overseer is reading | The read took the stamp first, so that write is after `seen` and is checked |
| Two writes at the same moment | Both run under `strategy.lock`; the second sees the first's entry |
| The clock steps back | Stamps still rise by at least 1 µs |
| The window was trimmed, deleted or reset | `seen` is not found: read fresh |
| The window file is corrupt | Set aside as `.bad`, start empty, read fresh |
| An overseer reads, then is idle past 1000 changes | Read fresh |
| Two sessions of the same Guardian | They share `by` and do not protect each other. One session per Guardian |
| A Guardian without a launch identity | Recorded with empty `by` until the lease is removed, refused after |
| A member tries a write | Refused |
| A write from a linked worktree | Refused; write from the main checkout |
| `git pull` changes many state files | One "changed outside Legion" entry listing them |
| An agent edits a Markdown companion | Not tracked; companions are the agents' own text |
| A file edit keeps the same size and time | The hash catches it when the file is hashed; small files are always hashed |
| Several hosts share state in Shared mode | Each clone has its own window. Another host's changes arrive as outside edits after a pull |
| Two overseers dispatch the same task | The second is refused while the first is active |
| An overseer collects a run another overseer started | Allowed; the settlement lock keeps one collector at a time |
| Dismiss while another overseer is awake | Refused |
| A write is skipped as already done | Nothing appended; the result returns the current stamp |
| A commit fails after the files changed | The entry is already appended, so it is true about the files |

## What each step ships

| Step | Ships | Leaves for later |
| --- | --- | --- |
| Activity window | The window file and its rules; entries for every strategy write; `stamp` in reads, the takeover brief and write results; optional `seen` with the conflict rule and refusals; roadmap writes refused from linked worktrees; overseer skill keeps and sends `seen` | The lease still guards writes |
| Outside edits | The file map; "changed outside Legion" entries; `file/<path>` keys on writes, so a write over an outside edit is refused | — |
| Shared work | `task_key` and the active-dispatch refusal; window entries for dispatch, collect, close, `remember` and handoff; any overseer collects or closes; handoff, inbox and nudge per Guardian; dismiss refuses while another Guardian is awake; `seen` required | The lease still exists |
| Lease removed | No lease file, no take, status or release, no liveness checks or force, no conversation binding; writes need a Guardian identity; several Guardians awake per repository; pack refresh replaces lease take; Codex thread recorded on first call; status shows the window's last stamp and the awake Guardians | — |
