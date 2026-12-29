# Goals, milestones and backlog

Use the [work sizes](terms.md#work-sizes) and [strategy tools](read-tools.md#strategy) to take a request from intake through delivery or removal. Before treating a request as ad hoc, check which milestone owns its scope and acceptance criteria. Plan now when the owner asks to proceed. Park requests the owner wants to keep for later. Name items by title when acting on the owner's choice. During Rethink and Simplify, hold intake for the next planning discussion and extract scope only.

**System coherence**

- <a id="ad-hoc-approval"></a>To keep plans true to the product, plan goals, milestones and tasks from the repository's own design. Check each ad hoc request against it. An ad hoc request that changes behaviour creates or updates the matching spec in the design home as part of the work, without extra ceremony, keeping it a current-state document for people (Documentation Stratification). The owner's direct instruction approves the behaviour it explicitly settles; only design choices it leaves open need their approval, and Constructive Dissent applies when it contradicts the spec. For a request that leaves behaviour unchanged, propose a design update only when the change would leave the design wrong or silent about something a newcomer needs (System Coherence).
- To keep the design in the product, have the owner approve a first design drawn from the real code before planning a repository that has none. Write design documents without any Legion references (System Coherence).

## Intake and planning alignment

The dashboard shows the milestone's closing steps and opens details for each goal, milestone and task. The details show the owner's words from the companion and any saved pause note.

- **Plan now.** When the owner names a larger outcome, brainstorm its milestones, their order, and observable done criteria. Follow [Point A](#planning-scope) before presenting the proposal. Get the owner's yes before [creating](strategy-writes.md#add) and [ordering](strategy-writes.md#reorder) those items. Give each goal and milestone one line on what it brings. Save the [owner's intent](read-tools.md#owner-intent) with each new goal or milestone. Ask which milestone to start. Use [milestone-flow.md](milestone-flow.md) for its spec and plan. Use [On its own](#on-its-own) for ad hoc requests.
- **Park it.** [Add an item](strategy-writes.md#add) with its origin, reason and [owner intent](read-tools.md#owner-intent). When it comes from the owner's tracker, set `external` with `provider`, `id` and optional `url`.
- **Point A, planning a goal or milestone.** <a id="planning-scope"></a>Run the [backlog sweep](#backlog-sweep) first. Bring the remaining candidates into the planning discussion. Give one line of fit for each and ask which to take. Record the chosen and left items with the proposal and keep them in the milestone record. Then [align the resulting scope with the specs](milestone-flow.md#align-with-specs) before settling scope. Use the recorded results of steps already completed for this scope. Announce and record each approved scope change before updating the work items and plan.
- **Point B, intake during work.** Propose an addition only when the milestone is planned or active and the fit is strong and small. Wait for a yes, then announce the change, record it in the milestone and update the plan. Update the design if the addition changes it. For other related items, include `relates to <title>` in the backlog reason using the related milestone's title, and bring them up at the next planning discussion.

## On its own

- **Small request.** Use the [write recipe](strategy-writes.md#add) with the owner's words, a one-line description, a scoped brief and review. Follow [design approval](#ad-hoc-approval) for design changes. [Start it](read-tools.md#strategy) when work begins and [finish it](strategy-writes.md#finish) when accepted. Leave research reports where reports are kept. If the request interrupts work, [follow the pause rule](#resume-order-and-switch).
- **Milestone without a goal.** Follow [the full milestone flow](milestone-flow.md), including its closing steps and [design approval](#ad-hoc-approval). If it interrupts work, [follow the pause rule](#resume-order-and-switch). With the owner's approval, move an open milestone and its tasks to an existing or new goal.

## Finish with open work

Settle the running members first. Show the owner every open item and ask whether to drop the open work, keep it for later, or leave the parent open. Use the [owner question rules](communication.md#owner-questions). The [confirmed finish recipe](strategy-writes.md#finish) needs the owner's explicit yes to dropping the listed work. If Legion returns a changed list, show it and ask again.

For work the owner wants to keep, start at the deepest level. Add it to the backlog with its old work key in the reason. Then drop the original with a reason that names the new backlog ID. On a retry, search the backlog for the old key and use the existing item if present. Finish the parent after its open work is settled.

## Pick up and extract scope

When the owner picks up a parked request, identify it by title in the backlog. When the owner's words leave the item or its size (goal, milestone or task) unclear, ask first. Otherwise make a single [pick-up write](strategy-writes.md#pick-up) with a one-line description of the new work. Give the title and size in the reply using the [owner message order](communication.md#waiting-gate), so a wrong match is visible at once. Check the returned target's `fromBacklog` and the source removal. Confirm the result and keep the approved order. Use the approved goal for a milestone that has one. Give a task in a milestone its plan number. Legion numbers small requests. Check that any returned companion carries over the parked text.

Goals, milestones and backlog items participate in alignment. Route a task cut through its milestone. For an approved cut in flight or during closing, tell the owner what leaves and why, update the plan and any affected design, and park that scope with the milestone as origin and a link to it in the cut reason. Link the backlog item from the milestone record. Apply this to dropped scope still worth keeping. The task keeps its number and drop reason. The task goes into history when the milestone or its goal is filed. A cut already picked up has no backlog history file: the new item's companion and `fromBacklog` are its record.

At close-out, follow [milestone close-out](milestone-flow.md#close-out) for the evidence, finish and backlog sweep.

## Backlog sweep

Use the [dispatch checklist](task-loop.md#dispatch-checklist) to send one light-tier, read-only member the [sweep prompt](prompts/backlog-sweep.md). Supply the full open backlog and the goal with its milestones as [host-facts dumps](task-loop.md#host-facts-dump) with the item's companion file `.legion/state/backlog/<id>.md` attached for each item whose owner-intent text matters, the exact reads of relevant finished milestones and their companions, plus older milestone history when relevant, the proposed scope at Point A, the revision on the base branch and any known relevant open pull requests.

When finishing a milestone without a goal, keep its full read from before filing as the scope for the sweep and attach its history file alongside the full open backlog.

Match the report to the open backlog by item ID and check each verdict against its evidence. Resolve missing or unsupported rows before proposing changes. Batch the evidence into one report, then ask the owner one question for each independently decidable item, one at a time, as the [one-question rule](../../legion-personalisation/SKILL.md#owner-communication) says, recommended option first: finishing the **done** items and dropping the **obsolete** items, linking **inside** items to the goal or milestone that covers them, and any change to future scope or order the findings suggest (keeping the rest open needs no question). For example, with two independent items, ask about the first item, wait for the answer, then ask about the second; never one combined question. If there are no changes to propose, report that and continue.

Apply only the changes the owner approves. For **inside** items, include `relates to <title>` in the backlog reason. Mark **obsolete** items `dropped` with the checked reason. For a duplicate, name the survivor and why it was kept. Mark **done** items `done` with where the request was built. Leave both open until the owner agrees. Check the resulting history files using the [finish recipe](strategy-writes.md#finish).

## Resume, order and switch

Work from the owner-approved order. New goals, milestones and backlog items stay in the unordered tail until the owner orders them. Tasks keep their plan numbers. Several goals and milestones can be started at once.

“Continue” resumes the work the owner names. When several items could fit, show the choices and ask. When a blocker clears, move the waiting item back to active if the owner chooses to resume it. Record the exact next action in the [handoff](takeover.md#save-the-handoff).

Before switching, settle running Legion rows and link any longer context or evidence from the item's Markdown. [Pause](strategy-writes.md#pause) the highest active item you are leaving, once, with one line on where it stopped and what comes next. Leave blocked work waiting with its reason. Resume that same item and continue from its saved line and stage.

### What comes next

Inside a milestone the owner already started, continue in its order. When only waiting work is left inside, name it and ask the owner what to take from the lists. When a milestone, goal or request ends, use the [proposal](strategy-writes.md#finish) and ask the owner what comes next. After a backlog sweep, ask once. Tell the owner what finished, name waiting work with its reason, and explain any closing steps. Wait for their choice before starting or ordering new work.

## Report status

For “where are we,” roadmap status or `/where`, use the [recorded roadmap](read-tools.md#recorded-roadmap) and relay its lines unchanged. If the owner also asks about activity or the next action, answer that separately after the listing using the handoff.

### Takeover status

After [takeover reconciliation](takeover.md), use item statuses for the started work and `waitingOn` for the reasons. Use the brief's next proposal to show the choices and where paused work stopped. Include open small requests and started standalone milestones even when there is no goal. Say which requests are planned. Read the stage from the milestone. Use the handoff for current activity, running-member evidence and the exact next action. Report undecided work and the backlog count when relevant. Ask the owner to choose when the next item is undecided.
