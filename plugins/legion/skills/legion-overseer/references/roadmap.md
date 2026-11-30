# Goals, milestones and backlog

Use the [work sizes](../SKILL.md#terms-and-work-size) and [strategy tools](read-tools.md#strategy) to take a request from intake through delivery or removal. Before treating a request as ad hoc, check which milestone owns its scope and acceptance criteria. Plan now when the owner asks to proceed. Park requests the owner wants to keep for later. Name items by title when acting on the owner's choice. During Rethink and Simplify, hold intake for the next planning discussion and extract scope only.

## Intake and planning alignment

- **Plan now.** When the owner names a larger outcome, brainstorm its milestones, their order, and observable done criteria. Show the proposal and get the owner's yes before creating and ordering those items. Ask which milestone to start. Use [milestone-flow.md](milestone-flow.md) for its spec and plan. Use [Side work](#side-work) for ad hoc requests.
- **Park it.** Add an item with its origin and reason. When it comes from the owner's tracker, set `external` with `provider`, `id` and optional `url`. After an add or pick-up that returns `markdown`, use file tools to put the owner's words exactly as a Markdown quote, then the reason and links, in that file. Check that the text is there and commit it in the Git repository that owns state before saying it was recorded.
- **Point A, planning a goal or milestone.** Read the backlog and batch candidates into the planning discussion. Give one line of fit for each and ask which to take. Record the chosen and left items in the spec. Announce and record each approved scope change before updating the work items and plan.
- **Point B, intake during work.** Propose an addition only when the milestone is planned or active and the fit is strong and small. Wait for a yes, then announce and record the change in the spec and plan. For other related items, write `relates to <title>` in the backlog Markdown using the related milestone's title, and bring them up at the next planning discussion.

## Side work

For a question or status request answered in the session, answer directly and leave it untracked. For ad hoc work, look up the goal **Side work** by title and create it on first use. Order it like any goal and keep it open.

- For a small request, look up **Small requests** by title under **Side work** and create it on first use. Keep this standing milestone open. Add one numbered `planned` task with a scoped brief and review. Write a spec only when the method skill calls for one. Move the task to `active` when work starts and `done` after acceptance. After delivery, close the task with `why` and check its history receipt. If the owner drops the task, record why when moving it to `dropped` and when closing it. Closing removes the task and its order entry so the standing list stays short.
- Give a request that needs several tasks its own milestone under **Side work** and follow [milestone flow](milestone-flow.md). After owner approval, use [move](read-tools.md#strategy) to move it and its tasks into the chosen goal. To extract the milestone into its own goal, add the goal first, then move the milestone into it.

## Pick up and extract scope

When the owner picks up a parked request, identify it by title in the backlog. When the owner's words leave the item or its size (goal, milestone or task) unclear, ask first. Otherwise make a single `backlog_write` pick-up, and start the reply with the title and the size it became, so a wrong match is visible at once. Check the returned target's `fromBacklog`, the source removal, and the `taken into <title>` history receipt. Confirm the result and keep the approved order. Put a milestone under its goal and give a task its fixed plan number. If the result includes `markdown`, read that file before editing, preserve existing text, and follow the write and commit steps under **Park it**.

Goals, milestones and backlog items participate in alignment. Route a task cut through its milestone. For an approved cut in flight or during closing, tell the owner what leaves and why, update the spec and plan, and park that scope with the milestone as origin and the cut reason. Link the milestone in the backlog companion and link the backlog item from the milestone record. Apply this to dropped scope still worth keeping. Preserve the task number and drop reason in the milestone's history detail at close.

At close-out, use [close](read-tools.md#strategy) for items already marked `dropped`. Check each dropped task's receipt after closing its milestone. Review the backlog. For duplicates, keep the survivor and record why it was kept when removing the others. For obsolete items, record what shipped and why it covers the request. Ask the owner one batched question about stale items before removing them. Keep the reason in each history receipt.

## Resume, order and switch

Work from the owner-approved order. New goals, milestones and backlog items stay in the unordered tail until the owner orders them. Tasks are always in plan order and keep their numbers. Before activating a goal or milestone, check item statuses for another current one, including waiting work. Keep at most one current goal and one current milestone in the repository. Parallel tasks stay inside that milestone.

“Continue” resumes the current items. When a blocker clears, move the waiting item back to `active`. If the ordered queue is exhausted and a goal or milestone is still current, move that item to `waiting` with `waitingOn` naming the owner's choice. Save the exact next action in the handoff. With no current work, report that you're between requests. Ask what to take next when work is waiting on a choice or there are undecided items, and recommend one if you have a reason. Wait for the owner's choice before ordering or starting another item.

Before switching, settle running legion rows and save the stage, task context, evidence and exact next action from the handoff in `state/history/`. Link that resume detail from the paused item's Markdown. Move active items to `paused` as needed. When leaving a waiting item, preserve its reason and follow the legal moves through `active` to `paused`. When the owner resumes an item, restore its saved stage and next action in the handoff and move it to `active`.

## Report status

For “where are we,” list strategy items and show the current goal for milestone status and queue. Use item statuses for the current goal, milestone and task numbers (including parallel tasks in plan order) and `waitingOn` for the reasons. Include any **Small requests** task in flight. Use the handoff for stage, running-member evidence and exact next action. Report undecided work and the backlog count when relevant. If there is no current work, report that you're between requests.
