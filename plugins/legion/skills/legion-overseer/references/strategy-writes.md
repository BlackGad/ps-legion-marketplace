# Strategy writes

Use the [strategy tag and recovery rules](read-tools.md#strategy) before writing. Send `{}` only when the write touches no existing file and no order file, such as adding a goal, a milestone or a backlog item. The first task in a milestone, or a reorder where the order file is missing, needs that order file's `none`. `target` carries `kind` and its parent IDs for add or pick-up where needed. A milestone needs `goalId`. A task needs `goalId`, `milestoneId` and its plan number in `target.number`. Use the [strategy schemas](../../../schemas/) for item fields. A title is at most 60 characters; the `goals_write` schema shows it as `item.properties.title.maxLength`.

## Add

Send creation fields and the [owner's shaped words](read-tools.md#owner-intent) for a backlog item, goal or milestone. Check the returned item and its `markdown` companion. Tasks have no companion. Legion places a new task in the order by its number, so it needs no reorder. Use `item.reason` for why a request is parked in the backlog and top-level `why` for an operation such as a drop.

For example, to create task 2.2, save the following as `.legion/temp/task.json`. Substitute the parent IDs and milestone task-order tag from `goals list` (`none` when the order file does not exist). From the main checkout in the Guardian session, call `legion mcp goals_write --input .legion/temp/task.json`.

```json
{
  "action": "add",
  "item": {"title": "Fix links"},
  "target": {"kind": "task", "goalId": "20261101-100000-a001", "milestoneId": "20261101-100200-b001", "number": "2.2"},
  "tags": {"goals/20261101-100000-a001/milestones/20261101-100200-b001/tasks/order.json": "none"}
}
```

## Reorder

Send the collection scope in `target` (`kind` and parent IDs) and the full replacement order as `target.order`. Use open sibling IDs and include every resident task when ordering tasks.

## Pick up

Follow the [pickup decision and receipt checks](roadmap.md#pick-up-and-extract-scope). Use `backlog_write` with the full source item at its read revision, `target` for kind and parents, and the target creation fields. Send the `backlog show` tags for the source item and companion, the `backlog list` tag for `backlog/order.json`, and for a task destination the `tasks/order.json` tag from `goals list`.

## Close

Send the full stored item at its read revision with `why`. Goals, milestones and tasks must be `done` or `dropped`. For a goal or milestone, set `target.historyFile` to an existing file inside `state/history/`. For a task, use `target.kind: task` and keep its number and parent IDs in `item`. Closing a milestone records a receipt for every remaining dropped task before removing the folder. Each receipt uses the task's drop reason when recorded and falls back to the milestone's close reason. Check the receipt in history.
