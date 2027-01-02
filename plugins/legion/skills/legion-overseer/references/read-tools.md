# Status and account limits

Use `status` and `limits` on the plugin's `legion` MCP server for structured results. If discovery or startup fails, report the fallback and use `legion status --json` or `legion limits --id <id> --json`.

At takeover, use the [takeover brief](takeover.md). Use the overview for Legion health. For a capped list, follow the takeover brief's full-read command. Finish any [paged read](#paged-reads) before using it.

Status shows Legion health, accounts, channel connections, the container engine and workers. Use account IDs from `accounts` when choosing who runs a task or checking limits.

Read `issues` in the MCP overview or `data.issues` in CLI JSON status. Each item gives a stable code, the affected item, a message and any fix. An empty list means the checks found no problems.

Read `dispatches.items` in the takeover brief for active runs and finished runs awaiting closure. `recent_dispatches` in the same brief gives up to 20 closed runs from the last 24 hours, newest first. Follow [dispatch recovery](takeover.md#reconcile-running-work) after a disconnect and [settlement](task-loop.md#settle-and-close) for a finished run. When the owner asks what is running across all Guardians and projects, run `legion dashboard --json` yourself. It is a command for the owner and Guardians, so do not ask a member to run it. If the dashboard says the roadmap has damaged files, use this JSON reading for the file names and diagnostics. In the live dashboard, open the project's Goals or Backlog entry to find every open item, or History for finished and dropped work. Open details stay visible during a failed refresh. For plain text, read `legion goals list` or `legion backlog list` from the project. Where it reports `null` or a problem about `runs` or `sessions`, say "not known" and not "quiet".

All work starts with Needs you. Now groups work by project and Accounts at work groups it by Guardian. The live dashboard's page list shows active runs in cyan and marks current Needs you requests with `◆` and a count. A `?` means the run count is unknown. In the browser, expand an owner in the menu and choose a page. Open a run to read its description, requested model and reasoning level, and progress. Finished work stays in Now until its Guardian closes the run. A wide project overview opens a milestone in place and shows its tasks. Open Goals for closing steps and saved words. In a whole goal on a wide screen, choose one milestone at a time to see its tasks. On a phone, opening a goal or milestone from the overview goes directly to Goals, and Back restores the overview.

A Guardian window keeps its dashboard projects when the same chat is shortened or reopened. After a compaction event, your first complete project context read starts its new dashboard project list. Follow the usual reread instructions after shortening or reopening.

Letters in the dashboard shows retained letters, including waiting, taken and finished letters. An Inbox row opens its letter there with the shared file preview. Both dashboard token rights can read these files, including files in letters between Guardians. Use **Download** to save a file from Letters, Documents or Artifacts.

Under a project, Documents sits between Backlog and Artifacts. It shows the files under `docs/` from the last commit in the main checkout and reads them only while the page is open. On a wide screen, folders open as a tree and a link to a document opens the folders leading to it. Use `<project>/documents/<path below docs>` as the dashboard place.

## Shell answers

Use native tool discovery for names and input schemas. Successful `legion mcp overseer` calls print text. Other shell answers use the [JSON answer contract](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#cli) on stdout (`ok`, `data`, `warnings`, `error`) and diagnostics on stderr. Check the answer before you act. For a nested write, [send a file](strategy-writes.md#add).

## Paged reads

For `context`, either `status` view, `goals`, `backlog`, `inbox` topics and `activity`, follow `next` with the same arguments and budget, using the original snapshot `tag` and the next page number. Keep going until `next` is empty. Join the page text in order before using it or parsing JSON. If the tag expires or the budget changes, discard the partial text and start again at page one. A changed context answer or a session restart also requires a fresh read from page one. For `activity`, keep the original `since` cursor. The snapshot tag joins pages, while the per-file `tags` inside strategy JSON guard writes. Shell reads return the whole answer by default. Use an explicit budget only when you need pages. Keep [attachment dumps](task-loop.md#host-facts-dump) whole.

## Placement and system

To look up an account name, read the roster in `data` from `legion account list --json`. In an account row, each account has `placement` (`local`, `container` or `ssh`) and, for SSH, the alias in `worker`. Use [legion-personalisation](../../legion-personalisation/SKILL.md) for the settings fields. Match the alias to `workers[].id` and read `workers[].os` (`windows`, `linux` or `macos`). An empty or missing `os` leaves the system unknown.

## Account limits

For an owner's limits request, infer the account scope from the request, the roster and the owner's notes. Honor exclusions and ask only when scope or consent is unresolved. Run `legion limits`, repeating `--id <id>` for a selected set, and copy the subscription headings, account rows and read-time legend from standard output. Use `--no-color` for plain text from a terminal and `--width <columns>` to fit the reader's screen. When answering a letter, follow the channel's writing rules. For news, follow [Telling the owner's topics](inbox.md#telling-the-owners-topics). [Owner communication](communication.md)

Use `legion limits --details` for individual windows, reset times, plans and each account's reason when its check failed. The default table points to this command when a row shows `unknown`. The list rounds resets to the nearest minute in UTC, including the `out until` time for an account-wide block. Use `--width <columns>` to stack the fields for a narrow screen. A dash in Status means the window has no additional message. For structured results, pass an explicit nonempty `accounts` list to the MCP `limits` tool.

If a reading says `worker needs a deploy`, explain that the worker was set up by an older Legion and needs an update. Status lists the worker under Problems and gives `legion remote deploy <worker>` as the fix. Limits still checks the other selected accounts.

`pool` lists accounts that may share one subscription quota. Report matching windows once for the pool and add up `Running` across its accounts. Use each account's current windows when routing. A null `pool` means no subscription pool is reported. A successful check with subscription identity learns its pool.
Include the plan once per pool when `plan` is available.

For `unlimited` accounts, route based on the machine's load without a subscription quota constraint.

Use the quota lines from takeover and dispatch close to route work. They share a five-minute cache. Make a live quota check for missing windows or pool membership. Read `running` in structured Limits results for running counts. Read the column header, bucket and window before reporting percent left. A reading reserves no quota. A failed check gives a short reason. If every window has unknown capacity, report capacity as unknown with the reason. [Account limits guide](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#account-limits) · [JSON and MCP fields](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#cli)

## Overseer account warnings

Read every local account's line in the takeover brief and the finished run's account line on close. The lines mark `low` below 30% left and `expiring unused` above 50% left when the window resets within 24 hours. Use a detailed live check if an owner request needs more detail.

For each current window under 30% left, or under the owner's threshold in notes if one is set, warn where the owner is following the work and tell the topics that ask for it. Use the [channel letter rule](../../legion-personalisation/SKILL.md#channel-letters) for the window. Name the account, window, percentage left and reset time (local time, or say it is unknown). Record each warning in the handoff after sending it, keyed by account, window and reset time, so it is sent once per window across tasks and takeovers. If the reset time is unknown, warn once for that account and window until a new reset is known. Drop records for windows that have reset.

If no current usage is available, say so in the takeover report.

## Recorded roadmap

Run `legion goals list` in the target repository for the [roadmap status reply](roadmap.md#report-status). Use standard output for the listing, including any read diagnostics. If the command fails, report the failure.

## Strategy

Call `goals(action, id?, all?, repo?)` or `backlog(action, id?, all?, repo?)` with `list` or `show`. Supply `id` for `show` and finish any [pages](#paged-reads). The whole result matches `data` from `legion goals list|show` and `legion backlog list|show` with `--json` and optional `--all`. Use a goal ID, a unique goal title fragment, an exact milestone ID or a task as `<milestone ID>/<number>` for `goals show`. Use the item ID for `backlog show`. A small request's key is `20000101-000001-0000/<n>`. A show can also return `markdown`, the path of the item's notes file, and `artifacts`, each absent when there is nothing to name: references for the item and what it stands in, with each folder and file names. Open files from those paths; `missing` marks one that is gone or damaged. The list puts milestones without a goal and small requests in top-level `milestones` and `tasks`. Lists give task counts for finished milestones when all their tasks are finished. Goal show loads the tasks of every active or waiting milestone and marks each as current. Show a milestone by exact ID to get its tasks at any status. Goal reads include `description` on goals, milestones and tasks when present. Child lists may be `null` when not loaded or `[]` when empty. Read `problems` before acting. Keep the read's `tags`: they name the version of each file you read (`none` means it does not exist), and a write returns the new tags of the files it changed. If `interrupted` is set, `tags` is empty: show the owner the message and follow the repair steps below. `all=true` includes closed items; an entry's `file` names its history file, which tells the whole story. An older entry may have no `file`, or one that holds only evidence. To find a milestone filed with its goal, open the goal’s history file.

Only the overseer can fall back to those CLI commands when MCP strategy reads are unavailable. To give a member these records, redirect the CLI read to a file and attach it ([host facts dump](task-loop.md#host-facts-dump)).

To see what changed since a tag you hold, call `activity(since, repo?)` or run `legion mcp activity -p since <tag>` from the main checkout. It lists entries from that tag onward, oldest first, with `by`, `what` and `files`. Dispatch starts, collections, abandonments and closes have no files, as do note saves. An empty `by` means no Guardian was recorded, as with a hand edit or automatic collection. On `read fresh`, reread goals or backlog for current tags.

For changes, use `goals_write` or `backlog_write` and follow the fields listed for the selected `action`. Both require `tags`. Copy the whole tag map from the read used to build the change. For a [confirmed finish](strategy-writes.md#finish), an extra tag for a file inside the folder that has disappeared invalidates that approval. `goals list` gives goal and milestone files, the task files and orders for milestones whose tasks are shown, and the goal and milestone orders. It always gives the small request counter and order tags and gives task and companion tags for each listed small request. `goals show <goal>` gives every file in that goal's folder, hidden tasks included, and its order files, including `goals/order.json`. `backlog list` gives the item files and `backlog/order.json`. `backlog show <id>` gives the item and its companion. An order file that does not exist yet reads as `none`. A milestone show gives the goal record, milestone order and the whole selected milestone folder, including task companions. The takeover brief carries the goals and backlog list tags. `repo` selects the checkout.

| Routine write | What to send and check |
| --- | --- |
| `set` / backlog `move` | Send the ID and read revision with the fields to edit for `set` or the desired status for `move`. You can echo the other read fields unchanged. For each milestone stage entry, set `item.stage` to the exact name in the [stage table](milestone-flow.md#milestone-state-machine). |
| Goals `move` | Send `item.id`, its read `revision` and the requested `status`. For an ambiguous ID, use `item.goalId`, `item.milestoneId` or `target.kind` as needed. When starting a task or moving it to waiting, send back the whole item from the read with its updated status. Supply `item.waitingOn` when entering waiting or changing its reason, `item.pauseNote` when [pausing](strategy-writes.md#pause), and `item.result` when [finishing](strategy-writes.md#finish) as `done`. For a milestone reparent, send the destination in `target.goalId` and omit `item.status` to keep its status. After reparenting, check the milestone's tasks and its place in the new goal's order. [Move contract](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#dispatch-and-strategy) |

When you need to [add](strategy-writes.md#add), [reorder](strategy-writes.md#reorder), [pick up](strategy-writes.md#pick-up) or [finish](strategy-writes.md#finish) an item, open that write recipe.

Use the file tools for Markdown companions and milestone evidence. Use the write tools for JSON, order and history files. Never edit them by hand. Writes and `legion repair` need a Guardian session with current reads of the base and the place. If a tool says `no Guardian launch`, pass your call ID as `session`. If it is lost, follow the [start steps](takeover.md#launch-context) before retrying.

If a write says `read <path> first`, read the affected work with the read that gives that file's tag (see above). If the refusal says `read the log from <tag>`, call `activity` from that tag. Then reread the affected work. When the refusal or log says `read fresh`, go straight to rereading. A file marked `(you saw no tag)` was outside your read, so read it with `goals show` for its goal before retrying. If the log or reread confirms a change, tell the owner in one line what changed and who made the change if the log gives a name. Then retry the adjusted change with fresh tags, drop it, or ask the other overseer.

After a write, `invalid order`, `already exists` or `not found` can mean another overseer changed a file. Reread the affected work before correcting the request.

For other refusals, use [Errors and handling](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#errors-and-handling) for the exact messages. Use an orchestrated main checkout, wait for a busy guard to clear, and ask the owner to save, restore or unstage a named file when needed. Reread changed items and retry only if the change still applies. If a link blocks the write, leave it alone and ask the owner to fix the path. If a finish names open work, follow the [owner decision for open work](roadmap.md#finish-with-open-work). Check archived items with `--all`, use an ID for an ambiguous title, and correct validation failures before retrying.

For a damaged tag record, show the owner the reason and check the state checkout is clean before `legion repair`, then reread the affected items. For a role refusal, follow the [member boundary](../../legion-member/SKILL.md) and supply needed evidence as an attachment.

### Stopped write

A write stopped partway, or its commit failed. Keep the call you sent: its words may be in no file yet. Read goals or backlog: `interrupted` names the write's tag and its files, as paths under `.legion/state`. Show the owner the message. One write is one commit with a `Legion-Tag: <tag>` trailer; look for it with `git -c core.longpaths=true -C .legion/state log --grep="^Legion-Tag: <tag>$"`.

- **A commit is listed:** the write is done. Check its files, run `legion repair` in the main checkout and stop. Do not repeat the call.
- **No commit is listed:**
  1. Read `git -c core.longpaths=true -C .legion/state status --untracked-files=all -- .` and the differences. Save edits that are not from this call outside `.legion/state`, undo them there and put them back after the retry.
  2. Ask `git -c core.longpaths=true -C .legion/state ls-tree -r --name-only HEAD -- <listed files>` which listed files the last commit has. Move every other listed file that exists, a new file of this call, outside `.legion/state` and remove folders this leaves empty. Keep these copies until the retry is checked. For long lists, run each Git command in small batches and collect all `ls-tree` results before you move files.
  3. Restore the listed files in the index with `git -c core.longpaths=true -C .legion/state reset HEAD -- <listed files>`, then in the folder with `git -c core.longpaths=true -C .legion/state checkout HEAD -- <files ls-tree printed>` when it printed any.
  4. Run `legion repair` and read again. For a finish with `force`, first put back any saved edit inside the item, then call without `force` and take the new list to the owner. Omit `why` on that `done` call and keep it for `dropped`. For other writes, repeat the call with the same words.

### Owner intent

Pass `intent` in the add call for the companion. It is optional for a task in a milestone and required for a small request. For a goal or milestone, write a separate short `item.description` about what the item brings. Tidy spelling, grammar and phrasing into a clear statement that preserves the owner's meaning and scope. Keep your own interpretation out of the quote. Give the backlog reason in `item.reason` and use `why` for a goal or milestone reason when there is one. The tool puts the reason after the quote. Check the returned companion before reporting the add. Use file tools for later edits.
