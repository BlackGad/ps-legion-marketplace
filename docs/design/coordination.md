# Coordination between overseers

**Status: planned.** Nothing on this page is built. Today one overseer holds the repository lease. Other sessions are refused, except that strategy writes are allowed while the lease is free (see [Lease and handoff](../../DESIGN.md#lease-and-handoff)). This page describes the replacement. [What each step ships](#what-each-step-ships) says when each part arrives. Until a step ships, the current checks stay.

Several overseers (Guardians) can work in one repository at the same time without a lease. They change state only through Legion's API (CLI and MCP). Legion stamps every change with a **tag** and keeps a short **log** of recent changes. Each state file's current tag is its version. A write sends the tags its caller saw. If a file changed since then, the write is refused and the answer names the file. The overseer reads the log from that tag, learns who changed what, rereads, and then retries, moves on or talks to the other overseer.

| Entity | What it is |
| --- | --- |
| Tag | Legion's stamp for one change: unique, increasing and decodable to a local time |
| Entry | One change in the log: tag, who, what, and the files it changed |
| Log | The last 1000 entries, newest last. Temporary, not history |
| File table | Every state file's current tag and content hash |

History stays in Git. Every strategy write is still its own commit, and closed items still get rows in the yearly history files. The log only explains recent changes.

## Tags

A tag is the number of microseconds since 1970 on the local clock, written in base36 with lowercase letters, for example `hp5ydxf1da`. That is 10 characters until about 2086, so tags of the same width also compare correctly as text.

- Legion makes tags inside its commands. Callers never make tags or times.
- Under the lock, a new tag is `max(now, last tag + 1 µs)`, so tags stay unique and increasing even if the clock steps back.
- A tag decodes to a time, so a reader can show when a change happened and jump to its place in the log.
- All overseers of a repository run on the same computer, so they share one clock.

## The log and the file table

Both live in one file, `<code_root>/.legion/temp/activity.json`. It is ignored by Git and removed by `dismiss`. Legion replaces the file atomically, so the log and the table always agree.

```json
{
  "files": {
    "goals/20261217-093000-a1b2/goal.json": {"tag": "hp5ydxf1da", "hash": "sha256:4f2c…"},
    "goals/20261217-093000-a1b2/milestones/order.json": {"tag": "hp5ye0k2qq", "hash": "sha256:9b1e…"}
  },
  "entries": [
    {"tag": "hp5ye0k2qq", "by": "claude-b", "what": "goals: reorder \"Login\"", "files": ["goals/20261217-093000-a1b2/milestones/order.json"]}
  ]
}
```

| Field | Meaning |
| --- | --- |
| `files` | Every file under `.legion/state` except `.git`, keyed by its POSIX path relative to `.legion/state`, with its current tag and SHA-256 of its bytes |
| `entries[].tag` | The change's tag |
| `entries[].by` | The writer's Guardian ID. Empty for a change made outside Legion |
| `entries[].what` | One plain line, the same as the state commit subject |
| `entries[].files` | Every file the change created, changed or removed. A removed file leaves the table |
| `entries[].state` | Present only while a write is in progress: `started` |

Rules:

- Legion reads and writes this file only under the strategy lock, the same lock that already guards every strategy write. The repository guard in the Git directory stays as well, so `dismiss` cannot run in the middle of a write.
- The log keeps the newest 1000 entries, a constant. The file table is not trimmed: a file keeps its tag after the entry that set it leaves the log.
- On Windows, a replace that meets an open reader is retried a few times. If it still fails, the command fails with "activity log busy; try again", and the file is left as it was.
- If the file is missing, or its bytes are not valid JSON of this shape, Legion renames it to `activity.json.bad` and starts again. It gives every state file a new tag in one entry, "log started". Tags the callers hold then all differ, so their next write is refused with "read fresh". A sharing error or busy file is never treated as corrupt.

## Outside edits

Agents edit Markdown companions and other text with file tools, and `git pull`, checkout or merge can change any state file. At the start of every Legion strategy call (read or write), under the lock, Legion hashes every state file's bytes and compares the hashes with the table. Any file that was added, changed or removed without an entry gets one new entry with an empty `by`, the text "changed outside Legion" and those files. A pull that touched twenty files gives one entry. Hashes only detect changes; tags are the version.

Limits: Legion sees an outside edit that finished before its scan. Just before it replaces or removes each file, a write hashes it again and refuses if it changed since the scan. An editor saving in the moments between that check and the replace is not protected. History files are written only by Legion; an outside edit to one is logged but never refuses a write.

## Reads

Every strategy read (`goals` and `backlog` list and show, MCP and `--json` CLI output, and the takeover brief's strategy block) returns `tags`: a map from each state file it read to that file's current tag. The read rescans first, so the tags are current.

- Showing a goal or milestone reads every file under its folder, including tasks and companions.
- A list reads every item file it lists and the order file of each collection it shows.
- A file that does not exist has no tag.

The log has its own read, `activity` (planned name, MCP and CLI): given a tag, it returns every entry from that tag onward, oldest first. If the tag is older than the oldest entry, it answers "read fresh".

## Writes

`goals_write` and `backlog_write` take `tags`: the tags the caller saw for the files the write touches, taken from the read the change was built from. Legion works out which files the write touches. The caller only copies tags from its read.

Under the lock, after the outside-edit scan, Legion lists the files the write will create, change or remove. That includes every file under a folder it removes or moves, the order files it rewrites and the companions it removes or copies. History files are not included. The write is refused when:

1. an existing file on that list has no tag in the request: "read `<path>` first"; or
2. a file's tag in the request differs from its current tag, or the file is gone. A file under a removed folder that the caller did not send counts as changed: someone added it.

Otherwise Legion runs the write (see [Interrupted writes](#interrupted-writes)) and returns the new `tags` of the files it changed. Those tags describe Legion's own change. They are safe to use for a follow-up write to the same files, because nothing else changed them in between.

Per-item `revision` stays. It is stored in the item files and still refuses an edit built on an old copy of one item. Tags also cover what revisions cannot: order files, new children and companions.

Common writes and the files whose tags they need:

| Write | Tags needed |
| --- | --- |
| Add goal, milestone or backlog item | None. The ID is new (`20261217-100000-a1b2`), and a new item joins the end of its list without rewriting the order file |
| Add task | The milestone's `tasks/order.json`, when it exists. The task file must not exist yet |
| Set, or move to another status | The item file |
| Reorder | The order file, for example `goals/order.json` or `goals/<goal>/milestones/order.json` |
| Drop or close a goal or milestone | Every file under its folder and the parent's order file |
| Close a task or backlog item | The item file, its companion and the parent's order file |
| Move a milestone to another goal | Every file under the milestone's folder and both goals' `milestones/order.json` |
| Pick up a backlog item | The backlog item, its companion, `backlog/order.json` and, for a new task, the milestone's `tasks/order.json` |

A drop or close also refuses when a file it would remove has changes that are not committed in the state repository: "commit or restore `<path>` first". Otherwise an agent's unsaved companion text would be lost.

Roadmap writes run only from the repository's main checkout. A linked worktree has its own `.legion/` folder, so its lock and log would not be shared. Legion refuses such a write after resolving the target, before it creates any lock file. Members are refused as today.

## Refusals and what the overseer does

A refusal lists each file that changed, with the tag the caller saw:

```text
changed since you read it:
goals/20261217-093000-a1b2/milestones/order.json (you saw hp5ydxf1da)
read the log from hp5ydxf1da
```

The overseer then:

1. reads the log from the tag it saw (`activity` with that tag);
2. learns what changed and who changed it, and forgets what it knew about those items;
3. rereads those items;
4. tells the owner in one line, for example "claude-b already reordered the Login milestones", and then retries, drops its change, or asks the other overseer with a Guardian-to-Guardian message.

If the tag is older than the log's oldest entry, the answer is "read fresh": reread everything the change depends on. The overseer skill holds this workflow. The page records only what Legion returns.

## Worked example

`codex-a` and `claude-b` both oversee a repository.

1. `codex-a` shows goal Login and gets `goals/20261217-093000-a1b2/milestones/order.json` → `hp5ydxf1da`.
2. `claude-b` reorders those milestones. Legion writes the order file and logs `hp5ye0k2qq claude-b goals: reorder "Login"`. The file's tag is now `hp5ye0k2qq`.
3. `codex-a` sends its own reorder with `tags: {…/milestones/order.json: "hp5ydxf1da"}`. Legion refuses: the file changed since `hp5ydxf1da`.
4. `codex-a` reads the log from `hp5ydxf1da` and sees `claude-b`'s reorder. It shows goal Login again and gets tag `hp5ye0k2qq` and the new order. It tells the owner "claude-b reordered Login first; keeping their order and moving my milestone to the top".
5. `codex-a` sends the adjusted order with `hp5ye0k2qq`. Legion accepts it and logs `hp5ye3m9xk codex-a goals: reorder "Login"`.

An unrelated write in between, such as `claude-b` adding a backlog item, would not touch that order file and would not cause a refusal.

## Interrupted writes

A write touches several files and then commits, and a crash can stop it halfway. The narrow rule:

1. Before it touches any file, the write appends its entry with `state: started`, the files it will touch and the state repository's commit at that moment.
2. It changes the files, then commits with the tag in the commit message (`Legion-Tag: <tag>`).
3. It then drops `state`, records the new hashes and tags, and replaces the activity file once.

If any later call finds an entry still `started`, Legion refuses every write with "an earlier write was interrupted: `<tag>` `<what>`" and the listed files. Reads still work and carry the same warning. A repair step (planned) settles it from the state Git history:

- If a commit with that tag exists, the write finished. Repair drops `state` and records the files.
- Otherwise repair restores the listed files to the recorded commit, removes files the write created, and marks the entry "interrupted, undone".

Repair replaces only the listed files, so the refusal names them first. Repair never replays the write. The overseer reads fresh and makes the change again if it still applies, so an add is never made twice. A failed commit follows the same path.

## Dispatches, handoff, inbox and notes

Dispatches:

- A dispatch request takes an optional `task_key`, the roadmap task's path such as `goals/<goal>/milestones/<milestone>/tasks/<n>`. The overseer skill sends it for every roadmap task. Only requests with a key are protected.
- An exact repeat of a dispatch ID is handled first, as today. Then admission refuses a key held by another dispatch of the same repository that is active or still has settlement pending: `active dispatch for this task: <id>`. A resume carries its original key and does not count its own row. The check runs in the dispatch journal under the admission lock that already serializes reservations. The journal is per Legion home, so one home per host user is assumed.
- Start, collect and close add log entries for information only. They change no state files and need no tags.
- Automatic settlement needs no awake Guardian. An agent's collect or close needs a Guardian launch for the repository recorded in the run. The owner's own shell can always collect and close.

Handoff:

- Each Guardian has its own file, `.legion/state/handoff/<guardian>.md`, and only that Guardian edits it, with file tools. Its changes are logged as outside edits, so peers see them in the log. Peers' handoffs are the other files in that folder. The takeover brief previews the caller's own handoff and lists the peers' paths.

Inbox and nudge:

- Each Guardian has its own inbox under `<home>/.legion/inbox/<guardian>/`. A Guardian-to-Guardian send names the recipient Guardian, and Legion takes the sender from the caller's launch receipt. A send that names only a repository goes to the repository's assigned Guardian. Messages wait for a sleeping recipient. The nudge goes only to the recipient's live session, when its tool supports nudges and its thread is known.
- `inbox read` and the brief's `inbox_pending` use the caller's Guardian inbox. The owner's `--repo` override stays.

Notes:

- `remember` keeps its own locked merge and skip behaviour and does not take tags. Its changes to state files are logged under the saving Guardian.

## Launch, identity and dismiss

- Several Guardians may be awake on one repository. The repository's assigned Guardian (`.legion/guardian`) stays the default for a bare launch. An explicit launch of another Guardian is allowed without changing the assignment. Each Guardian still has at most one live launch. Tool role checks at launch and dispatch stay.
- The owner's own launch is never refused because another Guardian is awake.
- Agent writes, the takeover brief and pack refresh need a Guardian launch receipt for this repository. The receipt's Guardian ID becomes `by`. Generic account launches and members are refused. Members can still list and show goals and backlog.
- The context pack is delivered at session start, at turn end and by a plain pack refresh command to any Guardian launch whose receipt matches the repository. Hooks, conversation evidence and nudges stay optional per tool.
- Saved resume history is keyed by repository and Guardian. For Codex, the first Legion call from the launch that carries thread evidence (shell or MCP) records the thread. A later call does not change it. Tools without threads skip this.
- `dismiss` from a Guardian session is refused while another Guardian of the repository has a live registration. `dismiss` from the owner's own shell keeps its confirmation, lists the awake Guardians, stops them through the existing stop signal and waits for their registrations to end. It holds the Guardian registration lock meanwhile, so no new launch can join, and then removes the repository's Legion files. Writes after removal are refused because the repository is no longer orchestrated.

## Authority by step

| Operation | Today | After the log ships | After the lease is removed |
| --- | --- | --- | --- |
| Strategy write | Lease holder, or anyone while the lease is free | Same, plus the tag check | Guardian receipt for the repository |
| Takeover brief, pack refresh | Lease holder | Lease holder | Guardian receipt for the repository |
| Dispatch | Lease holder | Lease holder | Guardian receipt for the repository; `task_key` check |
| Agent collect or close | Lease holder | Lease holder | Guardian receipt for the run's repository |
| `remember` | Lease holder | Lease holder | Guardian receipt for the repository |
| Strategy list and show | Anyone, members included | Same | Same |
| Owner shell commands | Allowed | Allowed | Allowed; never refused because a Guardian is awake |

## Edge cases

| Case | Answer |
| --- | --- |
| The caller read other items after building its change | Tags are per file, so unrelated reads change nothing. The caller sends the tags from the read the change was built from |
| A reorder races another reorder | The order file's tag differs: refused |
| A parent is dropped while another overseer edits a child | The child file's tag differs, or a new child was never sent: refused |
| An agent has unsaved text in a companion that a close would remove | Refused until committed or restored |
| The clock steps back | `max(now, last + 1 µs)` keeps tags rising |
| The activity file is deleted or corrupt | It restarts with "log started"; every older tag gets "read fresh" |
| The tag is older than the log | "read fresh" |
| `git pull` changes many state files | One "changed outside Legion" entry |
| A hand edit keeps the same size and time | Caught, because the bytes are hashed |
| A crash or failed commit mid-write | Writes refused until repair; repair keeps or undoes it from Git history |
| Windows keeps the file busy | Bounded retries, then "activity log busy; try again" |
| Two sessions of the same Guardian | Not allowed: one live launch per Guardian |
| A write from a linked worktree | Refused; write from the main checkout |
| Two overseers dispatch the same roadmap task | The second is refused while the first is active or unsettled |
| Several hosts share state in Shared mode | Each clone has its own log. Another host's changes arrive as outside edits after a pull |
| The owner dismisses while Guardians are awake | They are stopped after the owner confirms; no new launch joins meanwhile |

## What each step ships

| Step | Ships |
| --- | --- |
| Activity log | Tags, the activity file with log and file table, outside-edit entries, `tags` in reads and the takeover brief, `tags` on strategy writes with the refusal, the `activity` read, interrupted-write refusal and repair, main-checkout-only roadmap writes, overseer skill workflow. `tags` are optional on writes here; the lease still guards them |
| Shared work | `task_key` and its refusal, log entries for dispatch and notes, collect and close by any Guardian of the repository, per-Guardian handoff, inbox and nudge, `tags` required on writes |
| Lease removed | No lease file and no take, status or release, liveness, force or conversation binding. Writes need a Guardian receipt. Several Guardians per repository and the dismiss rules above. Pack refresh replaces lease take, history is keyed by Guardian, and the Codex thread is recorded on first call. Status shows the newest tag and the awake Guardians |
