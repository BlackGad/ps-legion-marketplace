# Status and account limits

Use `status` and `limits` on the plugin's `legion` MCP server for structured results. If discovery or startup fails, report the fallback and use `legion status --json` or `legion limits --id <id> --json`.

At takeover, use the [takeover brief](takeover.md). Use the overview when the brief directs you to the full dispatch list or you need the wider inventory. Finish any [paged read](#paged-reads) before using it.

Status shows `accounts` and `outlanders` separately. Outlanders are the default folders of stock CLIs on PATH. Use IDs from `accounts` when choosing who runs a task or checking limits.

Read `problems` in the MCP overview or `data.problems` in CLI JSON status. Each item gives the problem and its fix. An empty list means the checks found no problems. Read `warnings` for notices such as stray bot-token files.

Use `data.dispatches` in CLI JSON status for this repository's active runs and finished runs awaiting closure. For recent results, `data.recent_dispatches` lists the last 24 hours of closed runs, up to 20, newest end time first. Follow [dispatch recovery](takeover.md#reconcile-running-work) after a disconnect and [settlement](task-loop.md#settle-and-close) for a finished run.

## Shell answers

Use native tool discovery for names and input schemas. The [CLI contract](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#cli) explains the JSON answer on stdout (`ok`, `data`, `warnings`, `error`), diagnostics on stderr and when to use `--input`. Check the answer before you act, including warnings and any problems inside the result. For a nested write, use the [strategy example](#strategy).

## Paged reads

For `context`, either `status` view, `goals`, `backlog` and `activity`, follow `next` with the same arguments and budget, using the original snapshot `tag` and the next page number. Keep going until `next` is empty. Join the page text in order before using it or parsing JSON. If the tag expires or the budget changes, discard the partial text and start again at page one. For `activity`, keep the original `since` cursor. The snapshot tag joins pages, while the per-file `tags` inside strategy JSON guard writes. Shell reads return the whole answer by default. Use an explicit budget only when you need pages. Keep [attachment dumps](task-loop.md#host-facts-dump) whole.

## Placement and system

To look up an account or channel name, run `legion account list --json` or `legion channel list --json`; their `data` holds those rows, the same as `data.accounts` and `data.channels` in `legion status --json`. In an account row, each account has `placement` (`local`, `container` or `ssh`) and, for SSH, the alias in `worker`. Use [legion-personalisation](../../legion-personalisation/SKILL.md) for the settings fields. Match the alias to `workers[].id` and read `workers[].os` (`windows`, `linux` or `macos`). An empty or missing `os` leaves the system unknown.

## Account limits

For an owner's limits request, infer the account scope from the request, the roster and the owner's notes. Honor exclusions and ask only when scope or consent is unresolved. Run `legion limits`, repeating `--id <id>` for a selected set, and copy the bars and legend from standard output. Use a code block on chat channels. [Owner communication](communication.md)

Use `legion limits --details` for individual windows, reset times, plans and paid amounts. The table rounds resets to the nearest minute in UTC, including the `out until` time for an account-wide block. A dash in Status means the window has no additional message. For structured results, pass an explicit nonempty `accounts` list to the MCP `limits` tool.

`pool` lists accounts that may share one subscription quota. Report matching windows once for the pool and add up `Running` across its accounts. Use each account's current windows when routing. A null `pool` means no subscription pool is reported. A successful check with subscription identity learns its pool.
Include the plan once per pool when `plan` is available.

For `unlimited` accounts, route based on the machine's load without a subscription quota constraint.

Use the quota lines from takeover and dispatch close to route work. They share a five-minute cache. Make a live check for missing windows, pool membership or running counts. Read the column header, bucket and window before reporting percent left. A reading reserves no quota. A failed check gives a short reason. If every window has unknown capacity, report capacity as unknown with the reason. [Account limits guide](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#account-limits) · [JSON and MCP fields](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#cli)

## Overseer account warnings

Read every local account's line in the takeover brief and the finished run's account line on close. The lines mark `low` below 30% left and `expiring unused` above 50% left when the window resets within 24 hours. Use a detailed live check if an owner request needs more detail.

For each current window under 30% left, or under the owner's threshold in notes if one is set, warn in the console and on every connected channel. Name the account, window, percentage left and reset time (local time, or say it is unknown). Record each warning in the handoff after sending it, keyed by account, window and reset time, so it is sent once per window across tasks and takeovers. If the reset time is unknown, warn once for that account and window until a new reset is known. Drop records for windows that have reset.

If no current usage is available, say so in the takeover report.

## Recorded roadmap

Run `legion goals list` in the target repository for the [roadmap status reply](roadmap.md#report-status). Use standard output for the listing, including any read diagnostics. If the command fails, report the failure.

## Strategy

Call `goals(action, id?, all?, repo?)` or `backlog(action, id?, all?, repo?)` with `list` or `show`. Supply `id` for `show` and finish any [pages](#paged-reads). The whole result matches `data` from `legion goals list|show` and `legion backlog list|show` with `--json` and optional `--all`. Use a goal ID or a unique title fragment for `goals show`, and the item ID for `backlog show`. `list` gives IDs and order; `show` supplies the item detail. Child lists may be `null` when not loaded or `[]` when empty. Read `problems` before acting. Keep the read's `tags`: they name the version of each file you read (`none` means it does not exist), and a write returns the new tags of the files it changed. If `interrupted` is set, `tags` is empty: show the owner the message and follow the repair steps below. `all=true` includes the history index, which holds archived summaries.

Only the overseer can fall back to those CLI commands when MCP strategy reads are unavailable. To give a member these records, redirect the CLI read to a file and attach it ([host facts dump](task-loop.md#host-facts-dump)).

To see what changed since a tag you hold, call `activity(since, repo?)` or run `legion mcp activity -p since <tag>` from the main checkout. It lists entries from that tag onward, oldest first, with `by`, `what` and `files`. Dispatch starts, collections, abandonments and closes have no files, as do note saves. An empty `by` means no Guardian was recorded, as with a hand edit or automatic collection. On `read fresh`, reread goals or backlog for current tags.

For changes, use `goals_write(action, item, repo?, why?, target?, intent?, tags)` and `backlog_write(action, item, repo?, why?, target?, intent?, tags)`. `tags` is required. Take each tag from the read that returns it: `goals list` gives the goal, milestone and task files and every order file, including `goals/order.json`; `goals show <goal>` gives every file in that goal's folder, hidden tasks included, and its order files; `backlog list` gives the item files and `backlog/order.json`; `backlog show <id>` gives the item and its companion. An order file that does not exist yet reads as `none`. Send `{}` only when the write touches no existing file and no order file, such as adding a goal, a milestone or a backlog item. The first task in a milestone, or a reorder where the order file is missing, needs that order file's `none`. A close, drop or move needs the `show` tags for the folder or companion and the `list` tags for each parent order it changes. `repo` selects the checkout. `target` carries `kind` and its parent IDs for add or pick-up where needed. A milestone needs `goalId`. A task needs `goalId`, `milestoneId` and its plan number in `target.number`. Use the [strategy schemas](../../../schemas/) for item fields. A title is at most 60 characters; the `goals_write` schema shows it as `item.properties.title.maxLength`.

| Action | What to send and check |
| --- | --- |
| `add` | Send creation fields and the [owner's shaped words](#owner-intent) for a backlog item, goal or milestone. The tool commits the item and its quoted companion together and returns the item and `markdown` path. It assigns the ID (except for a task), revision and starting status. Tasks have no companion. |
| `set` / backlog `move` | Send the full stored item with its read revision and the desired edit or status. Omit projected children, order and queue fields. `set` preserves status. For each milestone stage entry, set `item.stage` to the exact name in the [stage table](milestone-flow.md). |
| Goals `move` | Read the current item. Send only the named fields: `item.id`, its integer `revision`, the requested `status`, required `tags` and `target.kind`. Include source parent IDs only to resolve ambiguity and `item.waitingOn` when entering waiting or changing its reason. For a reparent, send the destination in `target.goalId`. Give `why` and capture milestone detail before dropping it. After reparenting, check the milestone's tasks and its place in the new goal's order. [Move contract](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#dispatch-and-strategy) |
| `reorder` | Send the collection scope in `target` (`kind` and parent IDs) and the full replacement order as `target.order`. Use open sibling IDs and include every resident task when ordering tasks. |
| `close` | Send the full stored item at its read revision with `why`. Goals, milestones and tasks must be `done` or `dropped`. For a goal or milestone, set `target.historyFile` to an existing file inside `state/history/`. For a task, use `target.kind: task` and keep its number and parent IDs in `item`. Closing a milestone records a receipt for every remaining dropped task before removing the folder. Each receipt uses the task's drop reason when recorded and falls back to the milestone's close reason. Check the receipt in history. |
| `pick_up` | Use `backlog_write` with the full source item at its read revision, `target` for kind and parents, and the target creation fields. Send the `backlog show` tags for the source item and companion, the `backlog list` tag for `backlog/order.json`, and for a task destination the `tasks/order.json` tag from `goals list`. Check `fromBacklog`, source removal and the history receipt. If the target has a `markdown` companion, the tool carries over any parked text. |

For example, to create task 2.2, save the following as `.legion/temp/task.json`. Substitute the parent IDs and milestone task-order tag from `goals list` (`none` when the order file does not exist). From the main checkout in the Guardian session, call `legion mcp goals_write --input .legion/temp/task.json`.

```json
{
  "action": "add",
  "item": {"title": "Fix links"},
  "target": {"kind": "task", "goalId": "20261101-100000-a001", "milestoneId": "20261101-100200-b001", "number": "2.2"},
  "tags": {"goals/20261101-100000-a001/milestones/20261101-100200-b001/tasks/order.json": "none"}
}
```

Use `item.reason` for why a request is parked in the backlog and top-level `why` for the reason for an operation such as a drop.

The tools validate and lock changes, commit each effective call in the Git repository that owns `.legion/state`, and skip an identical edit. Use the file tools for Markdown companions and milestone evidence. Keep JSON, order and history indexes under the write tools. Writes and `legion repair` need a session opened through Legion for this repository. If a write says `open this repository through Legion: no Guardian launch for <repo>`, stop and tell the owner to open the repository through Legion; do not retry from a plain shell.

If a write says `read <path> first`, read the affected work with the read that gives that file's tag (see above). If the refusal says `read the log from <tag>`, call `activity` from that tag. Then reread the affected work. When the refusal or log says `read fresh`, go straight to rereading. A file marked `(you saw no tag)` was outside your read, so read it with `goals show` for its goal before retrying. If the log or reread confirms a change, tell the owner in one line what changed and who made the change if the log gives a name. Then retry the adjusted change with fresh tags, drop it, or ask the other overseer.

After a write, `invalid order`, `already exists` or `not found` can mean another overseer changed a file. Reread the affected work before correcting the request.

For other refusals, use [Errors and handling](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#errors-and-handling) for the exact messages. Use an orchestrated main checkout, wait for a busy guard to clear, and ask the owner to save, restore or unstage a named file when needed. Reread changed items and retry only if the change still applies. If a link blocks the write, leave it alone and ask the owner to fix the path. Close or drop remaining milestones with their own history before closing or dropping the goal. Check archived items with `--all`, use an ID for an ambiguous title, and correct validation failures before retrying.

If a write stopped partway or its commit failed, show the owner the message and reconcile the affected files in the state Git repository before running `legion repair` in the main checkout. For a damaged tag record, show the owner the reason and check the state checkout is clean before repair. Reread the affected items before retrying. For a role refusal, follow the [member boundary](../../legion-member/SKILL.md) and supply needed evidence as an attachment.

### Owner intent

Pass `intent` in the add call. Tidy spelling, grammar and phrasing into a clear statement that preserves the owner's meaning and scope. Keep your own interpretation out of the quote. Give the backlog reason in `item.reason` and use `why` for a goal or milestone reason when there is one. The tool puts the reason after the quote. Check the returned companion before reporting the add. Use file tools for later edits.
