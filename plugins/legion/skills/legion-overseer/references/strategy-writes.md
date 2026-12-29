# Strategy writes

Use the [strategy tag and recovery rules](read-tools.md#strategy) before writing. Send `{}` only when the write touches no existing file and no order file, such as adding a goal, a milestone or a backlog item. The first task in a milestone, or a reorder where the order file is missing, needs that order file's `none`. The schema's `action` field lists the payload for each action. `target` carries `kind` and its parent IDs for add or pick-up. Omit `goalId` for a milestone on its own. A task in a milestone needs `milestoneId` and `target.number`, plus `goalId` if the milestone has a goal. For a small request, send `target: {"kind": "task"}` and the owner's words as `intent`. Legion returns its number and a note. Use a fresh `goals list` tag map for the number and order. Titles are 1 to 60 characters on one line.

## Add

Send `item.title` and `item.description` for a goal, milestone or task. Write one nonblank line of 1 to 200 characters on what the item brings for someone reading the dashboard. For backlog, send `item.title`, `item.origin` and `item.reason`. For a backlog item, goal or milestone, send the [owner's shaped words](read-tools.md#owner-intent) in `intent`. Omit the ID, status, revision and parent IDs from `item`. Check the returned item and its `markdown` companion. For a task in a milestone, `intent` is optional and keeps the owner's words in `tasks/<n>.md`; send it when the owner asked for the task. Legion places a new task in the order by its number. Use top-level `why` for an operation such as a drop.

For example, to create task 2.2, save the following as `.legion/temp/task.json`. Substitute the parent IDs and milestone task-order tag from `goals list` (`none` when the order file does not exist). From the main checkout in the Guardian session, call `legion mcp goals_write --input .legion/temp/task.json`.

```json
{
  "action": "add",
  "item": {"title": "Fix links", "description": "Help readers reach the setup guides."},
  "target": {"kind": "task", "goalId": "20261101-100000-a001", "milestoneId": "20261101-100200-b001", "number": "2.2"},
  "tags": {"goals/20261101-100000-a001/milestones/20261101-100200-b001/tasks/order.json": "none"}
}
```

Use `set` to add or change a description. For a move or a change of parent, omit it or echo the value from the read.

## Finish

Use `goals_write` or `backlog_write` with `action: move`, the item's ID and read revision, and `item.status` set to `done` or `dropped`. For a task, include its source `item.goalId` and `item.milestoneId`. For a milestone include its source `item.goalId`. For `done`, send `item.result` with what came out and how it was checked. For `dropped`, send top-level `why`. Each takes up to 1000 characters. After the owner's yes, a built backlog item takes `done` with where it was built. Dropping an obsolete backlog item records why it leaves now, alongside its original parking reason.

Use fresh [read tags](read-tools.md#strategy). For a retained task, retained milestone or small request, use fresh tags from the list or your last write. Before filing a milestone on its own, use its exact show to include its companion and everything inside. For a goal, use the whole map from its exact show. For a large goal, save the call in a file and use `legion mcp goals_write --input <file>`. Build the file with a script from the reads' `tags` maps instead of retyping them. For a backlog item, merge its show and list tags.

If the refusal points to `goals show <ID>`, read all its pages before asking the owner. For a goal with hidden tasks, read those milestones by exact ID. Compare their folder tags with the goal read in both directions, ignoring `none` entries for absent orders. If they differ, start with a new goal read. Show the owner the open work from the matching readings. A complete show can also supply the list for a first confirmed finish.

Follow the [owner decision](roadmap.md#finish-with-open-work). After the yes, send top-level `force: true` and `why` for the approved drops. Use the revision and whole tag map from the refusal or show used for that decision. Use that map unchanged. After any write inside the item, get a new list and ask again. Check the returned `dropped` keys and the marked milestone or goal history file.

A task in a milestone or a milestone under a goal keeps its place, number and outcome. Check the returned item. A goal, backlog item, milestone on its own or small request goes into one history file named in the returned tags. Open it to check the words and result. A goal already marked done can be filed with the same action. Send a result if it has none. Move unexpected files out of the item folder or put their text into the named companion, commit, then retry. Follow the [stopped write rule](read-tools.md#stopped-write) if the write stops.

## Reorder

Send the collection scope in `target` (`kind` and parent IDs) and the full replacement order as `target.order`. Use open sibling IDs and include every resident task when ordering tasks. Omit both parent IDs to order small requests. Omit `goalId` to order milestones on their own.

## Pick up

Follow the [pickup decision and receipt checks](roadmap.md#pick-up-and-extract-scope). Use `backlog_write` with the source item's ID and read revision, `target` for kind and parents, and a short `target.description` for the new work. Send the `backlog show` tags for the source item and companion, the `backlog list` tag for `backlog/order.json`, and for a task destination the `tasks/order.json` tag from `goals list`. For a small request, send the owner's words in `intent` and omit both parents and the number. The new companion keeps the parked text, any new intent and the item's title, origin, reason, tracker and your `why`.
