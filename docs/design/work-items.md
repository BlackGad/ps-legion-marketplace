# Work items and artifacts

How Legion keeps what the owner asks for, from a short question to a goal that interrupts another goal, and where the reports and evidence of that work live. This document is for people who build or change it.

**Not built.** This is a proposal the owner has not approved yet. [Coordination](coordination.md) describes how goals, milestones, tasks and the backlog work today, and [Dashboard](dashboard.md) what the page shows today.

## Why

Most work follows one goal and one milestone in it. But random ideas come all the time: a small change, research, or something as big as a milestone. They interrupt the goal or run beside it. Today they land in whatever is open, so nobody finds them later, and finished ones stay in a list that nobody cleans.

## Words

- **Work item**: a goal, a milestone, a task or a backlog item. **Kind** says which one.
- **Goal**: something big. **Milestone**: one big step. **Task**: one piece of a milestone, or a small request on its own.
- **Backlog item**: something to come back to in the future.
- **Pack**: a box of files that belong together, such as a report with its evidence.

## What happens with a request

1. **Question**: the Guardian answers. Nothing is recorded.
2. **Quick action**: the Guardian does it. Only the result stays. A decision goes into the notes.
3. **Thought for later**: a backlog item. This works today and does not change.
4. **Small change**: a task without a milestone.
5. **Research**: a task without a milestone, plus a pack with the report and evidence.
6. **Big idea**: a milestone without a goal, with the closing steps if the owner wants them.
7. **Big idea that interrupts**: the same, and the work in hand is paused.

Questions and quick actions leave no work item, so only the Guardian's state and story show them. **Now** holds a row for each window: **Working** or **Stand by**, and with the story option on, what the Guardian does and why in simple words. [Dashboard](dashboard.md) owns the state and the story.

## Work items without a parent

The folders of goals, milestones and tasks stay as they are. Legion gets one fixed goal and one fixed milestone with constant IDs. They mean "no parent".

- No goal given for a milestone: it goes to the fixed goal.
- No goal and no milestone given for a task: it goes to the fixed milestone.
- Only a goal given for a task: refused, because the tool cannot know which milestone is meant.
- The two fixed ones cannot be renamed, closed or deleted. No list shows them, but what is in them is shown openly.
- The answer of the tool says it plainly: "added as a small request, without a milestone".
- Numbers of small requests are not used twice.

The standing Side work milestones are then not needed.

## Done

A small change is done when the owner has merged it. If there is nothing to merge, it is done when the Guardian has checked that it works and told the owner. Research is done when the owner has read the answer and said what follows: nothing, later or build it.

There is one step, `done` or `dropped`, and no separate `close`. Only the direct parent counts:

- **With a parent**: the work item stays in the list, marked. An open goal shows its whole progress.
- **Without a parent**: it goes to the history at once, with everything in it.

**When something inside is still open:**

1. The Guardian calls `done`. Legion refuses and names what is open.
2. The Guardian asks the owner: drop them, keep them for later, or do not close.
3. Drop: it calls again with `force`. Keep for later: it moves them to the backlog first and needs no force.

`force` covers only what the owner saw. If something new was added in between, Legion refuses again and shows the new list. `dropped` works the same way. Open work inside is saved as dropped, finished work as done. Legion cannot check that the owner said yes. Its answer tells the Guardian to ask.

## History

One flat folder, one file for each closed work item that had no parent:

    history/20260314-1553-task-compare-three-hosts.md

The name is date and time, kind and title. Legion collects the content by itself: the owner's words, everything inside with its own date and result, the reason and the links. So one file tells the whole story. The yearly history tables go away.

## What comes next

When a work item is finished, the Guardian proposes the next step and the owner chooses:

1. It has a parent: the next open work item in that parent.
2. No parent: what was started and not finished, the newest pause first.
3. Nothing started: what is planned but untouched.
4. Nothing planned: the backlog.

Each paused work item holds one line: where it stopped and what comes next. Any Guardian can continue from it. Something that waits is shown with its reason, but is not proposed. The rule "one current goal and one current milestone" goes away.

## Artifacts

There are two places, and every project has the same ones:

- **`docs/`** belongs to the project. Legion only shows what is there and kept in git. It changes when the owner merges. Legion's tool cannot delete there.
- **`.legion/docs/`** belongs to the work. It holds the packs. It is on this computer only.

A pack is a folder with an `index.json`:

    .legion/docs/20260314-1744/
      index.json
      Answer and recommendation.md
      How it could sound.ogg

- The folder name is the ID and does not change.
- The index alone is enough. Files can come later. There are no folders inside.
- The index does not list the files. The folder is the truth.
- A file's name is what the owner sees, so it must be a good name.
- A pack survives when its work item is closed. It can also exist without one.

**The index holds:** `title` (must), `description`, `workItem`, `tags`, `pinned`. The description also says why the pack exists. When a Guardian adds a tag, the tool shows the tags in use, so that the same tag is not written in three ways.

**One new tool for agents:** create, rename, delete and list packs; add, rename and remove files. Secrets and private data do not belong in a pack.

## On the dashboard

- Small requests and milestones without a goal stand in the open, beside the goals.
- A work item shows its packs. A pack opens as a simple list of its files.
- All packs stand in one list: pinned by name, then the others by name, with their date.
- Search works while you type. Plain words look at title and description, `#research` looks at tags.
- The documents in `docs/` have their own list with their folders. They have no tags and no pins.

**What can be shown:**

- Markdown, text, JSON and YAML: in the console and in the web view.
- Pictures, HTML, audio (ogg and others) and video (mp4 and others): in the web view.
- Anything else: name and size.

An HTML page is shown in a closed box. It cannot reach Legion or the network, because an agent wrote it and it may hold text from the internet.

## How it looks

The clickable drawing is [demo/work-items.html](demo/work-items.html). Open it in a browser to try search, pins and the kinds of files. The names are examples.

### A project

Two boxes are new: **On its own** holds milestones without a goal and small requests. **Artifacts** shows the pinned packs first. Paused goals stand in the Goal box, so they are not forgotten. The question what comes next, and the question before a forced close, stand in **Needs you**. The owner answers the Guardian in its window or on the phone; the dashboard has no buttons for it.

```text
Legion        │ shop                                                                2 need you
              │ ╭─ Goal ──────────────────────────────────────────── 2 of 5 milestones done ─╮
  All work  2 │ │ Open the spring shop                                     paused 2 days ago │
              │ │ [x] ─────── [x] ─────── [>] ─────── [ ] ─────── [ ]                        │
  Projects    │ │ Catalogue   Cart        Payment     Shipping    Spring look                │
> shop      2 │ │ Also paused: Release for Poland                                     1 more │
  blog        │ ╰────────────────────────────────────────────────────────────────────────────╯
              │ ╭─ Needs you ───────────────────── 2 ─╮ ╭─ Current milestone ────── 5 of 10 ─╮
  Guardians   │ │ • “Newsletter” is finished.         │ │ Payment                            │
  River     1 │ │   What comes next?                  │ │ 6 Card form           stopped here │
  Stone     1 │ │ • Close “Old shop”? 2 tasks open    │ │ 7 Refunds                     next │
              │ ╰─────────────────────────────────────╯ ╰────────────────────────────────────╯
              │ ╭─ Now ─────────────────────────── 3 ─╮ ╭─ Artifacts ──────────────────── 7 ─╮
              │ │ • Spring shop · River      Stand by │ │ * Market position        #research │
              │ │   We finished the newsletter. Now I │ │ * Payment design           #design │
              │ │   need to know what you want next.  │ │   Three hosts compared   #research │
              │ │ • Questions · Stone         Working │ │   4 more · 12 documents            │
              │ │   You asked why the cart is slow. I │ ╰────────────────────────────────────╯
              │ │   am looking at the pictures first. │ ╭─ Backlog ────────────────────── 7 ─╮
              │ │ ■ Compare three hosts        12 min │ │ Second language             18 Dec │
              │ │   River · for the task on its own   │ ╰────────────────────────────────────╯
              │ ╰─────────────────────────────────────╯
              │ ╭─ On its own ──────────────────── 3 ─╮
              │ │ Gift cards                milestone │
              │ │   closing steps · 4 of 4 tasks      │
              │ │ Compare three hosts            task │
              │ │   active · 1 pack                   │
              │ │ Bigger button on the cart      task │
              │ │   waits for your merge              │
              │ ╰─────────────────────────────────────╯
[Arrows] Move  [Enter] Open  [Esc] Back
```

The row of a window opens the whole story: what was done, why, where the work stopped, and what the Guardian waits for. After an interruption the story names the paused work item and its next step, so the owner can follow the way back.

### Artifacts

One page for each project: the packs on the left, the chosen pack on the right. `[/]` starts the search. The documents of `docs/` stand behind `[Tab]`.

```text
shop > Artifacts                                                         Find: #research_

╭─ Packs ─────────────────────── 3 of 7 ─╮ ╭─ Three hosts compared ─────────── 4 files ─╮
│ * Market position            #research │ │ For the task “Compare three hosts”         │
│ ────────────────────────────────────── │ │                                            │
│ > Three hosts compared       #research │ │ > Answer and recommendation.md             │
│     28 Dec                             │ │   How the backup works.mp4         browser │
│   Voice on the phone         #research │ │   Prices.json                              │
│     24 Dec                             │ │   Speed test.html                  browser │
╰────────────────────────────────────────╯ ╰────────────────────────────────────────────╯
[Arrows] Move  [Enter] Open  [/] Find  [P] Pin  [Tab] Documents  [Esc] Back
```

In the web view the tags can also be clicked, a star pins a pack, and the file opens beside the list.

### Reading a file in the console

```text
Three hosts compared > Answer and recommendation.md              1 of 4

  Take the second host.

  It costs a third less than today and makes a backup every night.
  The first one has no backups. The third one is good, but twice the price.

  What I could not check
  • How fast the support answers at the weekend.

[Up Down] Scroll  [Left Right] Other file  [B] Browser  [Esc] Back
```

### A work item

Its details show the state, the owner's words, where it stopped and what comes next, and its packs. This is the same for a goal, a milestone and a task.

## What it costs

- The new tool adds some text to every Guardian's session. It has to stay short.
- Tools, history, dashboard and the Guardians' instructions change together.
- The owner sorts open side work once, before the update. Finished requests go to the history.

## Order of building

1. Work items without a parent, and `done` in one step with `force`.
2. The history with one file for each closed work item.
3. What comes next, and several started goals.
4. The dashboard shows small requests and milestones without a goal.
5. Packs and their tool.
6. Packs, search, pins and previews on the dashboard.

## Still open

- Whether closed work from before the change keeps its files as they are or gets the new names. The proposal is to leave it and use the new form from then on.
