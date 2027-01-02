# Coordination between overseers

**Status: built.** Guardians share a repository guard and activity log. Each session has its own handoff. Post gives each Guardian and repository a mailbox.

Several overseers (Guardians) can work in one repository at the same time, and every change needs a Guardian launch receipt. State changes only through Legion's API (CLI and MCP). Legion stamps every change with a **tag**, and a state file's current tag is its version. A write sends the tags its caller saw. If a file changed since then, Legion refuses and names the file. The overseer reads the log from that tag, learns who changed what, rereads, and then retries, moves on or asks the other overseer.

| Entity | What it is |
| --- | --- |
| Tag | Legion's stamp for one change: unique, increasing, decodable to a local time |
| Head | Durable record of the last issued tag and any write in progress |
| Log | The last 1000 changes: tag, who, what, files. Temporary, not history |
| File table | Each state file's current tag and the hash of the bytes Legion last saw or wrote |

History stays in Git: every strategy write is one commit, and every removed item leaves one [history file](#history-files).

## Tags

A tag is the number of microseconds since 1970 on the local clock, in lowercase base36, such as `hp5ydxf1da`. That is 10 characters until about 2086, so tags compare correctly as text. Legion issues each tag inside its command as `max(now, last issued + 1 µs)`. Callers never make tags. All overseers of a repository run on one computer and share its clock.

A session reads and saves its own handoff with `tags.handoff.md`, the file’s text hash or `none` when missing, and a save returns the new tag.

## The repository guard

The repository guard lives in the Git directory (`overseer.lock.takeover`). Strategy reads and writes, log appends, `context_write` and `dismiss` hold it for their short critical section, and interactive callers wait up to 5 seconds to acquire it, including for dispatch admission and close. Manual and automatic collection wait up to 60 seconds. Collection holds the repository guard while publishing outputs, importing work, recording the outcome and appending the activity entry. Transfer, archive extraction and cleanup run outside it. A timeout reports that the repository is busy. I/O failures report their own error. A caller that finds the home dispatch lock held reports the wait once and waits for it. Admission holds that lock while waiting for the repository guard and recording the start, so a busy repository can delay admissions for other repositories in the same home.

Project artifact changes take the same guard. Changes to a Guardian's artifacts and deletion of a Guardian take the repository guard on the Legion home. Where there is no Git directory, the guard lives under `.legion/temp/`.

Account probes and waits stay outside the guard. Inside the guard, a call first checks that the repository is still orchestrated. Strategy calls use only the repository guard. Known limit: a new file is checked absent immediately before its atomic replace, so an editor that creates the same name in the microseconds between that check and the replace can still lose its file. Legion detects hand edits made between its calls and commits only the files it checked. A save that lands in the very instant Legion writes that same file is not protected: it may be overwritten or carried into Legion's commit.

## Head, log and file table

**Head**, `<git-dir>/legion/head.json`, holds `last` (the last issued tag) and `pending` (the write in progress, or none). It sits beside the guard in the Git directory. It is never tracked, it survives the loss of `.legion/temp` and `dismiss`, and each clone has its own. A lost log can therefore neither reuse a tag nor forget an interrupted write. While `pending` is set, reads return no tags (see [Interrupted writes](#interrupted-writes)). Roadmap writes run only in the main checkout. The takeover brief checks the main checkout's head after reading strategy, which may have repaired the record. The head check itself only reads the record. It reports null for an empty, interrupted or missing head and warns when the record is damaged or the Git marker is unreadable.

**Log and file table**, `<code_root>/.legion/temp/activity.json`, are replaced together atomically:

```json
{
  "files": {"goals/order.json": {"tag": "hp5ydxf1da", "hash": "b2:6f1c…"}},
  "entries": [{"tag": "hp5ydxf1da", "by": "claude-b", "what": "goals: reorder \"Goals\"", "files": ["goals/order.json"]}]
}
```

- `files` covers every file under `.legion/state` except `.git`, by POSIX path relative to it. `hash` is BLAKE2b (`hashlib.blake2b`, 16-byte digest) of the bytes. It only detects edits made outside Legion; the tag is the version.
- `by` is the writer's Guardian ID from the launch receipt. It is empty when there is no receipt or the scan found the change. `what` is the commit subject for a strategy write.
- The log keeps 1000 entries, a constant. The file table is never trimmed.
- When the file is missing, Legion gives every state file a new tag in one entry, "log started", so every tag a caller holds is stale. If the file cannot be parsed as an activity record, Legion moves it to `activity.json.bad` before starting the log. A busy file is retried a few times and then fails with "activity log busy; try again".

## Outside edits

At the start of each strategy call and before appending an informational entry for dispatch start, collection, abandonment, close or `context_write`, Legion hashes every state file inside the guard and compares the result with the table. Files that were added, changed or removed without a matching entry get one new entry with an empty `by` and the text "changed outside Legion". This catches hand edits, Markdown companions edited with file tools, and `git pull`. One pull gives one entry.

## Reads

Strategy reads (goals and backlog list and show, and the takeover brief) return `tags`, a map from each state file read to its tag:

- Show of a goal or milestone covers every file under its folder.
- Show of a backlog item covers the item file and its companion.
- A list covers each listed item file and each shown collection's order file.
- A file that does not exist is returned with tag `none`.
- While a write is pending, `tags` is empty and the read carries the interruption message, so nothing read during an interruption can authorize a write.

Members use attached whole JSON dumps for strategy evidence. See [the member boundary](members.md).

For paged goals, backlog and takeover reads, collect the whole [saved answer](paged-answers.md) before using its per-file tags.

Read `activity` through MCP or `legion mcp activity -p since <tag>`. It returns log entries from `since` onward, oldest first. If `since` is older than the log, it answers "read fresh". Follow `next` for a [paged answer](paged-answers.md) with the same `since` and the page's snapshot tag.

## Writes

`goals_write` and `backlog_write` require `tags`, copied from the read the change was built from. Inside the guard, after the outside-edit scan, Legion lists every file the write will create, change or remove: files under a folder it removes or moves, order files, companions and history files. Rules 1 to 4 apply to every write, and an empty map is valid only when the write touches no existing file and no order file.

1. Every existing listed file, except history files, needs a tag in the request equal to its current tag. Otherwise the answer is "read `<path>` first" or a [refusal](#refusals). A file under a removed or moved folder that the request does not name counts as changed.
2. An order file the write will create needs an explicit `none`. This covers the first task add or reorder in a collection with no order file. A guarded file sent as `none` must still be absent. Extra tags for untouched files are ignored.
3. Every file the write creates must be absent. A generated ID or task number that appeared meanwhile is refused.
4. Every file the write removes must match the state repository's last commit. Otherwise the answer is "commit or restore `<path>` first", so a finish, move or pickup never loses unsaved text.

Legion checks the item's `revision` as well as file tags. If the revision is stale and the item's supplied tag has changed, Legion gives the tag refusal for that file. Otherwise it gives the stale revision message.

| Write | Tags needed |
| --- | --- |
| Add goal, milestone or backlog item | None. A new item does not rewrite an order file |
| Add task | The milestone's `tasks/order.json` (or `none`). Also the fixed milestone record if it already exists and the task is a small request |
| Set, or move to another status | The item file |
| Reorder | The order file (or `none`) |
| Finish a goal | Every file under its folder, and `goals/order.json` if it lists the goal |
| Finish a task or milestone with a parent | The item file |
| Finish a small request or a milestone on its own | The files being filed and the order if it names the item. Use the exact milestone show for the whole milestone folder |
| Confirm a finish with open work | Every existing file under the goal or milestone, plus the parent order tag if that order is rewritten |
| Finish a backlog item | The item file, its companion if one exists, and `backlog/order.json` if it lists the item |
| Move a milestone to another goal | Every file under its folder, and the old goal's `milestones/order.json` if it lists the milestone. The new goal's order file is not rewritten |
| Pick up a backlog item | The item file, its companion if one exists, `backlog/order.json` if it lists the item, and for a new task the tags of Add task |

For a normal write the order tag is needed when the write changes that order file. A confirmed finish checks the entire folder in both directions before the revision, including companions and orders. A file missing from either the current folder or the confirmed map, or a file with a changed tag, invalidates the confirmation. Extra tags outside the folder and `none` for still-absent files are ignored.

Pickup copies the source Markdown into the new item's companion and adds the backlog item's title, origin, reason and tracker, and `why` when given. It writes no history file: the work tells the story.

## Work without a parent

The fixed goal `20000101-000000-0000` holds standalone milestones. Its fixed milestone `20000101-000001-0000` holds small requests. The parents are planned records and the first child creates any missing parents in the same commit. A small request add or pick-up uses the shared task order tag and rewrites the fixed milestone with the next `lastNumber` and revision. The order file stays when empty. A missing or damaged fixed record blocks allocation. When Git has the missing record, Legion names the commit to restore it from. That is HEAD if it holds the record, or the first parent of the deletion. From the main checkout, restore the named record with `git -c core.longpaths=true -C .legion/state restore --source=<commit> -- "<path>"`. When restoring other missing files, leave work already in history there. A missing order can be rebuilt through reorder. A small request already read can still be filed when its counter or order is missing. Keep one writer across computers that share state and sync before adding requests.

List reads hide the fixed parents and include their children. Tags always include the small request counter and order, and include the records and companions of listed requests. An absent file has tag `none`. Takeover includes open small requests and started standalone milestones. Planned requests carry `(planned)`, and the default brief shows up to 50 entries. Standalone milestone finishes use the whole folder tags from exact show. A task key uses the fixed milestone ID for small requests and remains valid after filing.

## History files

`move` to `done` needs `item.result`, what came out and how it was checked. `dropped` uses `why`. Retained tasks and milestones store the outcome and `finishedAt`. The waiting reason stays in the finished record or history file. Finishing clears the milestone stage. Roadmap and dashboard views display the reason as a blocker only while the item waits. `set` cannot change the result, finish time or pause fields. A task keeps the owner's words in `tasks/<n>.md` when `add` carried `intent`. A successful finish returns a [proposal for what comes next](work-items.md#what-comes-next).

Finishing a goal, backlog item, standalone milestone or small request creates one file, `history/<YYYYMMDD-HHMM>-<kind>[-<slug>].md` in UTC, with `-2`, `-3` for a taken name. The yearly tables and existing history files remain readable.

- The header holds `legion-history: 1` and then one JSON value per line. Readers take only marked files, read only the header and report a marked file they cannot read. Other notes in `history/` are ignored. A repeated header name takes its last value, and a companion line that already starts with `>` is not quoted again.
- The body holds the owner's words and everything inside with its facts and words. A goal may carry evidence links from its companions.
- One walk through the item's folder serves this text and the check that work moving to `done` or `dropped` has no open item inside. A removal, pick-up included, refuses a file the walk did not read and a companion that is not UTF-8.

Order of a write, all inside the guard:

1. Issue the tag and save head with `pending`: the tag, who, what, and the listed files.
2. Just before replacing or removing each file, hash it again. If it changed since the scan, stop. This leaves `pending`; see below.
3. Write the files, removals last, and commit exactly the planned files, never a folder, so a new file saved in a folder meanwhile is not swept in by the folder name.
4. Append the entry and set each changed file's tag and the hash **of the bytes Legion wrote**, computed from memory, not read back. An editor save after the write therefore shows up as an outside edit.
5. Clear `pending` in head.

The result returns the new tags of the changed files. They are safe for a follow-up write to the same files.

## Interrupted writes

If head still has `pending`, every roadmap write is refused with one message:

```text
an earlier write was interrupted: hp5ye0k2qq codex-a goals: move "Auth"
files: goals/20261217-093000-a1b2/milestones/20261217-094500-c3d4/milestone.json, …
repair these files from the state Git history, then run legion repair
```

Legion does not roll back. The overseer follows the [stopped write rule](../../plugins/legion/skills/legion-overseer/references/read-tools.md#stopped-write): the `Legion-Tag` tells whether the write was committed. Words given only in the call may be in no file yet. A removal deletes an item's own record first, so a half-removed folder cannot pass for the whole item. `legion repair` refuses while the state checkout has uncommitted changes, and then gives the listed files new tags and hashes in one entry, "repaired by hand", and clears `pending`. If the log already recorded the write, repair clears `pending`. If the log needs to start again, every file gets a new tag. Dismiss clears `pending` and keeps the last issued tag, but only after the state files are removed; a failed removal keeps the interrupted-write mark.

A clean state checkout can rebuild a missing head automatically from the log, file table and `Legion-Tag` commit trailers. With an intact or missing log, it also rebuilds a damaged head on the next guarded strategy call, using the head file's modification time plus one second as another lower bound. Each new tag is greater than the last tag in head and the newest trailer, including one pulled from another clone. If the checkout has changes, reconcile them before repairing the head. If both the head directory and temp log are lost after scan-only tags were issued, setting the clock back can let a future call reuse one of those tags.

## Refusals

An open-work refusal gives the whole list and current revision. If the full JSON would exceed 40,000 characters, it omits the tags and names the exact `goals show` read to make before showing the owner the open work. The retry uses the revision and unchanged tags of the approved list. When the confirmed folder changed and still contains open work, Legion returns this refusal again. When nothing inside remains open, Legion directs the caller to retry without force.

```text
changed since you read it:
goals/20261217-093000-a1b2/milestones/order.json (you saw hp5ydxf1da)
read the log from hp5ydxf1da
```

The overseer then:

1. reads `activity` from that tag;
2. forgets what it knew about the changed items and rereads them;
3. tells the owner in one line who did what;
4. retries, drops its change, or asks the other overseer by a Guardian-to-Guardian message.

A stale handoff tag returns the exact read call so the Guardian can join both changes and retry with the current tag, with no lock around the compare and replace.

The refusal uses the oldest real tag in the conflicting paths, or says `read fresh` when every conflict was `none` or unnamed. If the tag is older than the log, reread the affected items. The overseer skill holds this workflow.

## Worked example

1. `codex-a` shows goal Login and gets `…/milestones/order.json` → `hp5ydxf1da`.
2. `claude-b` reorders those milestones. The order file's tag becomes `hp5ye0k2qq`.
3. `codex-a` sends its own reorder with `hp5ydxf1da` and is refused.
4. `codex-a` reads the log from `hp5ydxf1da`, sees `claude-b`'s reorder, shows Login again and gets `hp5ye0k2qq`. It tells the owner "claude-b reordered Login first; keeping their order and moving my milestone to the top".
5. `codex-a` sends the adjusted order with `hp5ye0k2qq` and is accepted.

A backlog add by `claude-b` in between touches no file `codex-a` sent, so it causes no refusal.

## Dispatches, handoff, Post and notes

- **Run:** every start and resume takes `kind` and a plain one-line `task` title alongside the reason in `intent`. Any kind can use a frozen commit review.
- **Task key:** a dispatch takes an optional `task_key`, the task's ID `<milestone-id>/<n>`. Milestone IDs are unique and survive a move to another goal, so a move does not change the key. The overseer workflow must send it for roadmap tasks; unrelated work omits it.
- **Admission:** admission validates the caller's Guardian receipt before returning an exact repeat. Under the guard, admission checks the launch receipt or checks that the open-chat session still exists before reserving a new run. Then admission refuses a key held by another dispatch of the same repository that is active or awaiting settlement: `active dispatch for this task: <id>`. A resume keeps its key and skips its own row. The check runs in the journal under the existing admission lock. Protection covers only matching keys in one Legion home.
- **Linking work:** the Guardian's fresh start receipt can remind them of available project work. The reminder requires no saved state. A Guardian can add an open task's key to a dispatch in its recorded project, including after it finishes or fails. A starting or running dispatch needs the task reservation. A link already recorded for the dispatch can be repeated with the same key.
- **Collect, abandon and close:** start, collect, abandon and close add informational log entries and need no tags. Any Guardian session with current context for the run's repository can collect, abandon or close it. A plain owner shell is refused. The runner can settle after the starting Guardian exits.
- **Handoff.** The session saves its part in the Legion home through `overseer`. The base gives the session's “Now” and short summaries of its Guardian's latest other sessions. The takeover brief previews the caller's part and gives a tag when it includes the entire text. An absent part has the tag `none`. [Guardian handoff](guardians.md#remembering)
- **Post.** Guardians and repositories have mailboxes. The session reads, takes, answers, finishes and puts back letters with the [Post tools](post.md#the-life-of-a-letter).
- **Notes:** `context_write` merges or skips notes and takes no tags. It checks the file just before replacing it and merges again if it changed. In a sealed repository it logs `notes: saved to <scope>` under the saving Guardian with an empty file list while holding the repository guard.

## Launch and dismiss

- **Built.** Several Guardians may work in the same folder. Each Guardian may have several live sessions. The same short session ID can be open in several windows. Launch makes no project files.
- **Built.** Dismiss names other sessions that read the place, including sessions started elsewhere, and shows their last activity. Those reads do not prevent dismissal. It lists unfinished dispatches whose results will be lost. The owner can approve from their own shell or from a Guardian session. `--yes` applies the plan directly. Member and task sessions cannot dismiss.
- After approval, dismiss takes the repository guard. It checks for new artifacts, dispatches and lane worktrees before deleting anything and rebuilds its file steps under the guard. The preview counts artifacts and marks lane worktrees with uncommitted work. It removes lane worktrees, prunes Git worktrees, removes `.legion/temp/`, reverses external setup edits and removes `.legion/` last. A failure before the final step leaves the setup records available for a retry.
- Open sessions keep their handoff and can continue reading this place and working in other repositories. The turn-end hook asks for a reread when the place changes. Calls that require this repository's setup report `This folder has no usable .legion setup. In a Git repository, legion repository setup creates it.`

## Guardian access

The CLI and MCP look up the calling Guardian for each operation. Repair checks the folder before looking up the caller. A Legion launch uses its environment. An open chat uses its call ID. Strategy writes, repair, repository note writes, dispatch start, link, collect, abandon and close require current reads of the base and the relevant place. Global and Guardian note writes require the base. The refusal gives the exact context calls. The takeover brief uses the calling Guardian receipt and reads the selected place independently of context. For a linked worktree it includes dispatches from both the main checkout and the worktree. Generic launches and members cannot perform these operations.

The takeover brief reports the newest tag. The session pages list saved sessions and their latest activity. Turn-end reminders about runs cover the launch place and this Guardian's own runs in every repository. Reminders to read cover the launch place and the places the session has read. Each session reads its own base and each place where it works. Each conversation has its own tool chat ID. The launcher can record a chosen chat ID and matching hook events can update it. A repeated `startup` event keeps the recorded ID.

The owner's own shell commands can run alongside Guardians, subject to the dismissal rule above.
