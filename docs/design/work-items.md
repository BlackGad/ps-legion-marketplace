# Work items and artifacts

How Legion keeps what the owner asks for, from a short question to a goal that interrupts another goal, and where the reports and evidence of that work live. This document is for people who build or change it.

**Built:** steps 1 through 4 of [Order of building](#order-of-building). Finishing saves the result and date in one step and proposes what comes next. Work with a parent keeps its place. Goals, backlog items, small requests and milestones on their own go to history. Open descendants block the finish until settled or dropped with the owner’s approval. Several goals can be started and a pause records where work stopped. The owner approved this design. [Coordination](coordination.md) describes the current work tools, and [Dashboard](dashboard.md) describes the current page.

## Why

Most work follows one goal and one milestone in it. But random ideas come all the time: a small change, research, or something as big as a milestone. They interrupt the goal or run beside it. Small requests have their own list beside the larger work, and finished requests go to history.

## Words

- **Work item**: a goal, a milestone, a task or a backlog item. **Kind** says which one.
- **Goal**: something big. **Milestone**: one big step. **Task**: one piece of a milestone, or a small request on its own.
- **Backlog item**: something to come back to in the future.
- **Pack**: a box of files that belong together, such as a report with its evidence.

## What happens with a request

1. **Question**: the Guardian answers. Nothing is recorded.
2. **Quick action**: the Guardian does it. Only the result stays. A decision goes into the notes. A quick action can be undone and changes no code: anything that needs a review or a merge is at least a small change.
3. **Thought for later**: a backlog item. This works today and does not change.
4. **Small change**: a task without a milestone.
5. **Research**: a task without a milestone, plus a pack with the report and evidence.
6. **Big idea**: a milestone without a goal. It has the same closing steps as every milestone.
7. **Big idea that interrupts**: the same, and the work in hand is paused.

Questions and quick actions leave no work item, so only the Guardian's state and story show them. **Now** begins with what the Guardian does and why in simple words when the story option is on, and then shows each window as **Working** or **Stand by**. [Dashboard](dashboard.md) owns the state and the story.

## Work items without a parent

The folders of goals, milestones and tasks stay as they are. Legion gets one fixed goal and one fixed milestone with constant IDs. They mean "no parent".

- No goal given for a milestone: it goes to the fixed goal.
- No goal and no milestone given for a task: it goes to the fixed milestone.
- Only a goal given for a task: refused, because the tool cannot know which milestone is meant.
- The two fixed ones cannot be renamed, finished or deleted. No list shows them, but what is in them is shown openly.
- The answer of the tool says it plainly: "added as a small request, without a milestone".
- Numbers of small requests are not used twice. The fixed milestone keeps the last number given.
- The two are ordinary files like every other goal and milestone, made when the first child needs them. So runs, links and Git work with them as they do today.

The dashboard shows this work and its open count under **On its own** on the Goals page. Takeover lists open small requests, with planned ones marked, alongside started milestones without a goal. The two fixed parents are omitted from goal and milestone counts.

## Done

A small change is done when the owner has merged it. If there is nothing to merge, it is done when the Guardian has checked that it works and told the owner. Research is done when the owner has read the answer and said what follows: nothing, later or build it.

There is one step, `done` or `dropped`, and no separate `close`. Only the direct parent counts:

- **With a parent**: the work item stays in the list, marked. Only open milestones can move to a different goal, so a finished milestone goes into its own goal's history. An open goal shows its whole progress.
- **Without a parent**: it goes to the history at once, with everything in it.

**When something inside is still open:**

1. The Guardian calls `done`. Legion refuses and names what is open.
2. The Guardian settles running members. If the refusal lacks tags, the Guardian completes the named read first. It shows the open work from the refusal or read and asks whether to drop it, keep it for later, or leave the parent open.
3. With an explicit yes to dropping, the Guardian calls again with `force: true`, the reason in `why`, and the revision and unchanged file tags of the list the owner saw. To keep an item for later, it records it in the backlog first, then drops it here.

The refusal names every open work item inside, at every depth. `force` covers exactly that list. If anything in it changed in between, Legion refuses again and shows the new list. Work that a member still runs is settled first. `dropped` works the same way. Open work inside is saved as dropped. Finished work keeps its outcome and any waiting reason. Legion cannot check that the owner said yes. Its answer tells the Guardian to ask.

## History

One flat folder, one file for each closed work item that had no parent:

    history/20260314-1553-task-compare-three-hosts.md

The name is date and time, kind and a short form of the title that is safe as a file name. Two items closed in the same minute get different names. Legion collects what it knows: the owner's words, everything inside with its own date and outcome, the reason and the links. It cannot know what came out of the work or how it was checked, so the Guardian gives that in one or two sentences with `done`. So one file tells the whole story.

A backlog item that is dropped gets its own file too, with the owner's words and the reason. When it turns out that a backlog item is already built, it is `done`, and its file says where it was built. An item that becomes work gets none, because the work tells its story.

No new lines go into the yearly history tables. The old tables and files stay as they are, and Legion reads both.

A project read opens history files only when an old row names an open goal as parent. Files named as goals can show whether another goal had that title. Legion also checks files with no recognizable kind in their name and reports any damaged history files it finds there. A full history read counts the closed items it can verify, names damaged files and finds earlier milestones in the same pass. A file opens only when the project's current list names its full path inside the history folder. Links are refused.

## What comes next

Inside a milestone the owner already started, the Guardian goes on in its order. When a milestone, goal or request ends, the Guardian proposes the next step and the owner chooses. After a backlog sweep the Guardian asks once. Legion orders the choices this way:

1. It has a parent: open work in that parent, in order. When nothing inside is open, propose closing the parent, including the milestone closing steps when applicable.
2. No parent: what was started and not finished, the newest pause first.
3. Nothing started: what is planned but untouched.
4. Nothing planned: the backlog.

Several goals and milestones can be started at once. Pause the highest item you leave, once, and resume that same item. Each pause records when it happened and one line on where work stopped and what comes next. A goal or standalone milestone with started work inside appears once, with its newest pause line. Pauses with no recorded time follow dated pauses. Ties keep the owner's order, with goals before standalone milestones and small requests.

A proposal shows up to five choices and five waiting items with their reasons, with a count of the rest of each list. A choice must have work that can move in its branch. Waiting work and its descendants stay out of the choices. Finished work keeps its waiting reason in the record or history file. If a proposal cannot be read after a finish, the finish still succeeds. The takeover brief carries the same proposal for the whole project.

## Artifacts

There are two places, and every project has the same ones:

- **`docs/`** belongs to the project, if the project has one. Legion only shows what is there and kept in git. It changes when the owner merges. Legion's tool cannot delete there.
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

**Built.** The selected project opens its Goals, Backlog and History pages in the terminal and browser. Goal, milestone and task details show the owner's words and any saved pause note. The pack and document views below are planned.

- Goals, Backlog and History are entries below the selected project in the list on the left. Artifacts will join them.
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

The clickable drawing is [demo/work-items.html](demo/work-items.html). Open it in a browser to see every page in both views and to try search, pins and the kinds of files. The names are examples.

### The menu

The chosen project unfolds **Goals**, **Backlog** and **History** in the list on the left. History shows its count once the page loads. The other projects stay one line each, so the list stays short.

### A project

The project's own page shows the first three active or waiting goals as timelines. Every further goal in work has a row in **Also in work**. The first goal supplies **Current milestone**. The last line under the goals shows the backlog count when there are items and opens the full Goals page. When the backlog is the only planned work it opens Backlog. **Needs you**, **Now** and **Inbox** follow the goals. Letters appear in **Inbox**. **Needs you** holds only what a Guardian asks the owner, one short question each, such as what comes next or whether to finish with open work. Its choices, such as the paused goals, stand in the details that open from the row. The owner answers the Guardian in its window or on the phone; the dashboard has no buttons for it.

```text
 Legion            │ shop                                                                                1 needs you
                   │
  All work       2 │ ╭─ ❯ Open the spring shop ─────────────────────────────────────────── 0 of 2 milestones done ─╮
                   │ │ ◉ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ ○                                              │
  Projects         │ │ Payment                                      Shipping                                       │
  shop           2 │ │ now · 1 of 3                                 next                                           │
    Goals        4 │ ╰─────────────────────────────────────────────────────────────────────────────────────────────╯
    Backlog      3 │
  blog             │ ╭─ Release for Poland ─────────────────────────────────────────────── 0 of 2 milestones done ─╮
                   │ │ ◉ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ ○                                              │
  Guardians        │ │ Translate the pages                          Polish payment                                 │
  River          2 │ │ now · 1 of 3                                 next                                           │
  Stone            │ ╰─────────────────────────────────────────────────────────────────────────────────────────────╯
                   │
                   │ ╭─ Faster pages ───────────────────────────────────────────────────── 0 of 2 milestones done ─╮
                   │ │ ◉ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ ○                                              │
                   │ │ Smaller pictures                             Measure again                                  │
                   │ │ now · 1 of 3                                 next                                           │
                   │ │ 3 backlog items · Also paused: Old shop · On its own · 1 open                               │
                   │ ╰─────────────────────────────────────────────────────────────────────────────────────────────╯
                   │
                   │ ╭─ Needs you ──────────────────────────────────── 1 ─╮  ╭─ Current milestone ──────── 1 of 3 ─╮
                   │ │ • Check the payment terms.                just now │  │ Payment                             │
                   │ │   River                                            │  │ Goal · Open the spring shop         │
                   │ ╰────────────────────────────────────────────────────╯  │ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ │
                   │                                                         │                                     │
                   │ ╭─ Now ────────────────────────────────────────── 2 ─╮  │ 1 task                         done │
                   │ │ Story · River                             just now │  │ 2 Try with customers         active │
                   │ │ Customers can enter their card details. We are     │  │ 3 Prepare the release       planned │
                   │ │ testing receipts next.                             │  ╰─────────────────────────────────────╯
                   │ │ ────────────────────────────────────────────────── │
                   │ │ • Payment page · River                    Stand by │
                   │ │   Your decision                                    │
                   │ │ ────────────────────────────────────────────────── │
                   │ │ ■ Build the card form               Running 12 min │
                   │ │   Customers can pay by card.                       │
                   │ │   River · Codex codex-a                            │
                   │ ╰────────────────────────────────────────────────────╯
                   │
                   │ ╭─ Inbox ──────────────────────────────────────── 1 ─╮
                   │ │ • Letter in shop                         needs you │
                   │ ╰────────────────────────────────────────────────────╯
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
[↑↓←→] Move  [Enter] Open  [Esc] Back
```

**Now** has three blocks with a line between them:

1. **The story**, whole and without a click, from the Guardian that told one last. Without the story option this block is missing.
2. **The state** of each open window: Working or Stand by, and what it waits for.
3. **The tasks** that members work on.

The row of a window opens its details with its own whole story: what was done, why, where the work stopped, and what the Guardian waits for. After an interruption the story names the paused work item and its next step, so the owner can follow the way back.

### Goals

Every open goal stands here, with its description, progress and where it stopped. The goals in work come first, then paused goals with the newest pause first, then planned goals in the owner's order. **On its own** holds milestones without a goal and small requests.

A milestone is not finished with its last task. Its **closing steps** stand below the tasks: Rethink (anything wrong or missing?), Simplify (remove what is not needed), Judge (an independent verdict), Reflect (what did we learn?) and Close-out (write the history). While active, waiting, paused or planned tasks are open, the steps take one line, *after the tasks*. An empty milestone shows that line until it reaches a closing step. Each step then shows done, now or to come. A done milestone shows five done steps. A dropped milestone shows its outcome. Paused and waiting milestones keep their state beside the stored closing step. Every milestone has them, with or without a goal. The fixed milestone for small requests is only a place and has none. The box Current milestone shows them the same way.

```text
 Legion            │ shop › Goals                                                           5 goals · 3 on their own
                   │
  All work       3 │ ╭─ Goals ───────────────────────────────────── 5 ─╮  ╭─ On its own ─────────────────────── 3 ─╮
                   │ │ Open the spring shop          paused 2 days ago │  │ milestone Gift car… closing · Simplify │
  Projects         │ │ Customers order and pay online from March.      │  │ Customers give the shop as a present.  │
  shop           2 │ │ ━━━━━━━━━━━━━━━━━━━━                            │  │ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ │
❯   Goals        5 │ │ Stopped at Payment. Next step: refunds.         │  │                                        │
    Backlog      7 │ │                                                 │  │ task Compare three hosts        active │
    Artifacts    7 │ │ Release for Poland           paused 3 weeks ago │  │ Find a host with backups.              │
    History     24 │ │ The shop speaks Polish.                         │  │ River · 1 pack                         │
  blog             │ │ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ │  │                                        │
                   │ │ Stopped at “Translate the mails”.               │  │ task Bigger cart button     your merge │
  Guardians        │ │                                                 │  │ Customers miss the button.             │
  River          2 │ │ Old shop                          your decision │  │ Stone                                  │
  Stone          1 │ │ Take the old shop offline.                      │  ╰────────────────────────────────────────╯
                   │ │ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ │
                   │ │ 2 tasks are still open.                         │
                   │ │                                                 │
                   │ │ Sell on the phone                       planned │
                   │ │ An app for customers who come back.             │
                   │ │                                                 │
                   │ │ Second warehouse                        planned │
                   │ │ Send orders from two places.                    │
                   │ ╰─────────────────────────────────────────────────╯
                   │
                   │
                   │
                   │
                   │

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
[↑↓←→] Move  [Enter] Open  [Esc] Back
```

A goal, milestone or task opens its own details. Move to a milestone or task row within those details and open it the same way. The details show the item's state and any saved note on where it stopped and what comes next. Opening an item reads its companion file and shows the owner's words as text. The terminal displays each tab as one space and leaves out control characters. A missing companion takes no space. An unreadable companion is reported in the details.

### Backlog

The full list in the owner's order, with a date and up to two lines of the reason for each idea. Open a row for the whole reason.

### Artifacts

The packs stand on the left. The files of the chosen pack stand on the right, above the project's documents. `[/]` starts the search and `[P]` pins. The console reads Markdown, text, JSON and YAML itself and opens the rest in the browser. In the web view the tags can also be clicked, and the file opens beside the list.

```text
 Legion            │ shop › Artifacts                                                            Find: words or #tag
                   │
  All work       3 │ ╭─ Packs ──────────────────────────────────── 7 ─╮  ╭─ Three hosts compared ──────── 4 files ─╮
                   │ │ ◆ Market position                       20 Dec │  │ Which host costs less and makes         │
  Projects         │ │   Who else sells this and what we do better.   │  │ backups.                                │
  shop           2 │ │   #research                                    │  │ For the task Compare three hosts        │
    Goals        5 │ │ ◆ Payment design                        11 Dec │  │                                         │
    Backlog      7 │ │   How paying by card works.                    │  │ Answer and recommendation.md  read here │
    Artifacts    7 │ │   #design                                      │  │ Prices.json                   read here │
    History     24 │ │   Cart review                            9 Dec │  │ How the backup works.mp4        browser │
  blog             │ │   What the review found in the cart.           │  │ Speed test.html                 browser │
                   │ │   #review                                      │  ╰─────────────────────────────────────────╯
  Guardians        │ │   Gift card texts                       26 Dec │
  River          2 │ │   Mails and texts for gift cards.              │  ╭─ Project documents ──────────────── 12 ─╮
  Stone          1 │ │   #design                                      │  │ From the folder docs, as kept in Git.   │
                   │ │   Test with real cards                  15 Dec │  │                                         │
                   │ │   What to try before the shop opens.           │  │ design                                9 │
                   │ │   #review                                      │  │ guides                                3 │
                   │ │❯  Three hosts compared                  28 Dec │  ╰─────────────────────────────────────────╯
                   │ │   Which host costs less and makes backups.     │
                   │ │   #research                                    │
                   │ │   Voice on the phone                    24 Dec │
                   │ │   Can customers order by voice?                │
                   │ │   #research #voice                             │
                   │ ╰────────────────────────────────────────────────╯
                   │

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
[↑↓←→] Move  [Enter] Open  [/] Find  [P] Pin  [Esc] Back
```

### History

What is finished or dropped, the newest first, in one box per month. Rows give the kind, title, any outcome other than done and what was inside. An entry shows the closed work's outcome, result, words and contents in plain text. A legacy row keeps its stored result above its note, even if the note cannot open. Old notes keep their original text. History shows the exact count of the rows it could read.

```text
 Legion            │ shop › History                                   ┃ Milestone
                   │                                                  ┃ Newsletter
  All work       3 │ ╭─ December ─────────────────────────────────────┃ done · 28 December
                   │ │ 28 Dec  milestone Newsletter                   ┃
  Projects         │ │                   5 tasks                      ┃ Your words
  shop           2 │ │ 27 Dec  task      Smaller mail pictures        ┃ “I want a mail for customers every month.”
    Goals        5 │ │ 24 Dec  task      Voice on the phone           ┃
    Backlog      7 │ │ 21 Dec  goal      First version of the shop    ┃ What came out
    Artifacts    7 │ │                   6 milestones · 41 tasks      ┃ Customers can sign up on every page. The
    History     24 │ │ 19 Dec  task      Faster pictures              ┃ first mail went out.
  blog             │ │ 17 Dec  milestone Loyalty points               ┃
                   │ │                   5 tasks                      ┃ Tasks
  Guardians        │ │ 12 Dec  task      New logo on the start page   ┃ 1 Sign-up field      done
  River          2 │ │ 17 more                                        ┃ 2 First mail         done
  Stone          1 │ ╰────────────────────────────────────────────────┃ 3 Sign-off link      done
                   │                                                  ┃ 4 Smaller texts      done
                   │                                                  ┃ 5 Old mail list      dropped
                   │                                                  ┃
                   │                                                  ┃ Artifacts
                   │                                                  ┃ Newsletter texts
                   │                                                  ┃
                   │                                                  ┃
                   │                                                  ┃
                   │                                                  ┃

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
[↑↓] Move  [Esc] Close
```

## What it costs

- The new tool adds some text to every Guardian's session. It has to stay short.
- Tools, history, dashboard and the Guardians' instructions change together.
- An older Legion cannot read the new fields. All computers that share a project's state update together.
- The owner sorts open side work once, before the update. Finished requests go to the history.

## Order of building

1. Keep results and dates, and write a history file for each removal.
2. Finish in one step, with confirmed drops of open descendants.
3. Work items without a parent.
4. What comes next, and several started goals.
5. The dashboard menu below a project opens Goals, Backlog and History. Milestones show their closing steps, and work item details show the owner's words.
6. Packs and their tool.
7. Packs, search, pins and previews on the dashboard.
