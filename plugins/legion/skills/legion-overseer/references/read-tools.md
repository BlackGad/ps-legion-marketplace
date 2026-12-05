# Status and account limits

Use the `status` and `limits` tools on the plugin's `legion` MCP server for structured results. If discovery or startup fails, use `legion status --json` or `legion limits --id <id> --json`. Report that fallback. Member sessions may use the two strategy reads below.

At takeover, start with the [takeover brief](takeover.md). Use the status read when the brief directs you to the full dispatch list or you need the wider inventory.

Status shows `accounts` and `outlanders` separately. Outlanders are the default folders of stock CLIs on PATH. Use IDs from `accounts` when choosing who runs a task or checking limits.

Status lists this repository's active dispatches and finished dispatches until you close them. Start a member with the `dispatch` MCP tool while holding the repository lease. If the call disconnects, repeat it with the same ID and inputs. Collect the result with `legion wait <id>`, then call `dispatch_close` with its ID. [Dispatch inputs and results](../../../../../AI.md#mcp-tools)

Read `legion limits` before dispatch. It shows live members per account and the age of each reading. A reading at least five minutes old or followed by a failed check shows `unknown · last seen …`. JSON and MCP return `running`, `observed_at`, `state`, and each window's `left` and `last_seen_left`. An active recorded limit shows `out until` with its date and zone. Pass an explicit, nonempty account list for JSON and MCP. For ordinary limits requests, infer the intended account scope from the request, the roster and the owner's notes so the owner can ask in plain words. Honor exclusions and ask only about scope or consent that remains unresolved.

Follow the [dispatch checklist](task-loop.md#dispatch-checklist) before using `legion limits --id <id> --ping`. Its default timeout is 120 seconds. The ping sends a real prompt in a disposable folder, consumes quota and may be billable. Legion cleans up the working folder when the probe ends. Codex leaves a session record. Foundry's explicit check runs `az account get-access-token` and tests authentication only.

## Overseer account warnings

Check at takeover and when a task finishes, and only when an hour has passed since the last automatic check recorded in the handoff (account and UTC time) or none is recorded. Owner messages and inbox nudges never trigger it; an explicit owner request for limits still checks. Record the account and UTC time in the handoff after each automatic check.

Use the launch account's saved reading from the brief at takeover. At task completion or on explicit request, read that account with the limits tool or its JSON CLI fallback. A saved reading describes usage at `observed_at`. If a reset time is known and has passed, that reading no longer describes the current window. An interactive Claude session saves no readings of its own, so when the reading is missing or more than an hour old and the owner's notes allow pinging your own account, ping just that ID (at most once an hour); otherwise ask the owner once.

For each current window under 30% left, or under the owner's threshold in notes if one is set (the margin is wide because these are samples, not a live feed), warn in the console and on every connected channel. Name the window, last percentage left, reading age and reset time (local time, or say it is unknown). Record each warning in the handoff after sending it, keyed by account, window and reset time, so it is sent once per window across tasks and takeovers. If the reset time is unknown, warn once for that account and window until a new reset is known. Drop records for windows that have reset.

If no current usage is available, say so in the takeover report. Between readings Legion has no live usage, so a window can still drain inside one long task; the check after that task catches it.

## Strategy

Call `goals(action, id?, all?, repo?)` or `backlog(action, id?, all?, repo?)` with `list` or `show`. Supply `id` for `show`. The JSON matches `legion goals list|show` and `legion backlog list|show` with `--json` and optional `--all`. Use a goal ID or a unique title fragment for `goals show`, and the item ID for `backlog show`. `list` gives IDs and order; `show` supplies the item detail. Child lists may be `null` when not loaded or `[]` when empty. Read `problems` before acting. `all=true` includes the history index, which holds archived summaries.

For changes, use `goals_write(action, item, repo?, why?, target?, intent?)` and `backlog_write(action, item, repo?, why?, target?, intent?)`. `repo` selects the checkout. `target` carries `kind` and its parent IDs for add or pick-up where needed. A milestone needs `goalId`. A task needs `goalId`, `milestoneId` and its plan number in `target.number`. Use the [strategy schemas](../../../schemas/) for item fields.

| Action | What to send and check |
| --- | --- |
| `add` | Send creation fields and the [owner's shaped words](#owner-intent) for a backlog item, goal or milestone. The tool commits the item and its quoted companion together and returns the item and `markdown` path. It assigns the ID (except for a task), revision and starting status. Tasks have no companion. |
| `set` / `move` | Send the full stored item with its read revision and the desired edit or status. Omit projected children, order and queue fields. `set` preserves status. Use `waitingOn` while waiting and supply `why` for a drop. Moving a goal or milestone to `dropped` archives it in the same write. To move or extract a milestone, pass the destination in `target.goalId` and keep the source goal ID in `item`. Its tasks move with it. The milestone leaves the old order and enters the new goal as unordered. |
| `reorder` | Send the collection scope in `target` (`kind` and parent IDs) and the full replacement order as `target.order`. Use open sibling IDs and include every resident task when ordering tasks. |
| `close` | Send the full stored item at its read revision with `why`. Goals, milestones and tasks must be `done` or `dropped`. For a goal or milestone, set `target.historyFile` to an existing file inside `state/history/`. For a task, use `target.kind: task` and keep its number and parent IDs in `item`. Closing a milestone records a receipt for every remaining dropped task before removing the folder. Each receipt uses the task's drop reason when recorded and falls back to the milestone's close reason. Check the receipt in history. |
| `pick_up` | Use `backlog_write` with the full source item at its read revision, `target` for kind and parents, and the target creation fields. Check `fromBacklog`, source removal and the history receipt. If the target has a `markdown` companion, the tool carries over any parked text. |

To create task 2.2, call `goals_write` with `action: "add"`, `item: {"title": "Fix links"}` and `target: {"kind": "task", "goalId": "20261101-100000-a001", "milestoneId": "20261101-100200-b001", "number": "2.2"}`.

To drop task 2.2, call `goals_write` with `action: "move"`, the full item from the last read with `status` changed to `"dropped"`, `target: {"kind": "task"}` and `why: "The existing links already cover this"`. Use `item.reason` for why a request is parked in the backlog and top-level `why` for the reason for an operation such as this drop.

The tools validate and lock changes, commit each effective call in the Git repository that owns `.legion/state`, and skip an identical edit. Use the file tools for Markdown companions and milestone evidence. Keep JSON, order and history indexes under the write tools. If a write refuses the lease, follow the [lease checks](takeover.md#lease-checks).

Honor one-line failures. `this repository is not orchestrated` means the selected Git repository needs Legion setup. `goal <title> has unclosed milestones; close or drop them first` means each remaining milestone must leave its own history row before the goal can close or drop. `changed since you read it; read it again` means refresh and reconsider the decision on the latest item. `strategy is busy; try again` means retry after the lock clears. For `strategy change could not be committed; retry after checking Git`, inspect Git and the affected state before retrying. `Legion members cannot write strategy items` is a role refusal. An `item <id> not found; try --all` may be archived, and `title matches several goals; use an id` calls for an ID. Correct validation errors such as `cannot move <kind> from <old> to <new>`, `waitingOn is required while waiting`, `a reason is required`, `title must be 1 to 60 characters`, or `invalid order for <collection>` before trying again.

### Owner intent

Pass `intent` in the add call. Tidy spelling, grammar and phrasing into a clear statement that preserves the owner's meaning and scope. Keep your own interpretation out of the quote. Give the backlog reason in `item.reason` and use `why` for a goal or milestone reason when there is one. The tool puts the reason after the quote. Check the returned companion before reporting the add. Use file tools for later edits.
