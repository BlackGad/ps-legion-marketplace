# Strategy writes

Use the [strategy tag and recovery rules](read-tools.md#strategy) before writing. Send `{}` only when the write touches no existing file and no order file, such as adding a goal, a milestone or a backlog item. The first task in a milestone, or a reorder where the order file is missing, needs that order file's `none`. The schema's `action` field lists the payload for each action. `target` carries `kind` and its parent IDs for add or pick-up. A milestone needs `goalId`. A task needs `goalId`, `milestoneId` and its plan number in `target.number`. Titles are 1 to 60 characters on one line.

## Add

Send `item.title` and `item.description` for a goal, milestone or task. Write one nonblank line of 1 to 200 characters on what the item brings for someone reading the dashboard. For backlog, send `item.title`, `item.origin` and `item.reason`. For a backlog item, goal or milestone, send the [owner's shaped words](read-tools.md#owner-intent) in `intent`. Omit the ID, status, revision and parent IDs from `item`. Check the returned item and its `markdown` companion. For a task, `intent` is optional and keeps the owner's words in `tasks/<n>.md`; send it when the owner asked for the task. Legion places a new task in the order by its number. Use top-level `why` for an operation such as a drop.

For example, to create task 2.2, save the following as `.legion/temp/task.json`. Substitute the parent IDs and milestone task-order tag from `goals list` (`none` when the order file does not exist). From the main checkout in the Guardian session, call `legion mcp goals_write --input .legion/temp/task.json`.

```json
{
  "action": "add",
  "item": {"title": "Fix links", "description": "Help readers reach the setup guides."},
  "target": {"kind": "task", "goalId": "20261101-100000-a001", "milestoneId": "20261101-100200-b001", "number": "2.2"},
  "tags": {"goals/20261101-100000-a001/milestones/20261101-100200-b001/tasks/order.json": "none"}
}
```

Use `set` to add or change a description. For move, reparent or close, omit it or echo the value from the read.

## Finish

A move to `done` needs `item.result`: one or two sentences on what came out and how it was checked, up to 1000 characters. Dropping a task stores `why` as its reason, with the same limit, and keeps what it was waiting on. Legion records the time. `set` cannot change either.

## Reorder

Send the collection scope in `target` (`kind` and parent IDs) and the full replacement order as `target.order`. Use open sibling IDs and include every resident task when ordering tasks.

## Pick up

Follow the [pickup decision and receipt checks](roadmap.md#pick-up-and-extract-scope). Use `backlog_write` with the source item's ID and read revision, `target` for kind and parents, and a short `target.description` for the new work. Send the `backlog show` tags for the source item and companion, the `backlog list` tag for `backlog/order.json`, and for a task destination the `tasks/order.json` tag from `goals list`. The new companion holds the parked text, then the item's title, origin, reason, tracker and your `why`.

## Close

Send the item's ID and read revision with `why`. Goals, milestones and tasks must be `done` or `dropped`. For a goal or milestone, set `target.historyFile` to the path, relative to `state/history/`, of an existing file there. A goal or milestone dropped with `move` is already gone: there is nothing to close. Use source parent IDs in `item` to disambiguate repeated task numbers.

Every close, and every drop of a goal or milestone, writes one history file with everything inside and writes no yearly row. The stored result or drop reason stands in it; `why` fills a missing one, or else stands as a closing note. Open the file and check it; the returned tags name it.

For a backlog item, `why` says why it leaves now. The file keeps the reason it was parked apart, so do not repeat that one. A removal refuses a file Legion did not put there: move it out, or put its text into the named companion, commit and retry. A [stopped write](read-tools.md#stopped-write) has one rule.
