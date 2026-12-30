# Work items and artifacts

How Legion keeps what the owner asks for, from a short question to a goal that interrupts another goal, and where the reports and evidence of that work live. This document is for people who build or change it.

Finishing saves the result and date in one step and proposes what comes next. Work with a parent keeps its place. Goals, backlog items, small requests and milestones on their own go to history. Open descendants block the finish until settled or dropped with the owner’s approval. Several goals can be started and a pause records where work stopped. [Coordination](coordination.md) describes the current work tools, and [Dashboard](dashboard.md) describes the current page.

## Why

Most work follows one goal and one milestone in it. But random ideas come all the time: a small change, research, or something as big as a milestone. They interrupt the goal or run beside it. Small requests have their own list beside the larger work, and finished requests go to history.

## Words

- **Work item**: a goal, a milestone, a task or a backlog item. **Kind** says which one.
- **Goal**: something big. **Milestone**: one big step. **Task**: one piece of a milestone, or a small request on its own.
- **Backlog item**: something to come back to in the future.
- **Pack**: a bunch of things that belong together, with one index. For example a report, its evidence, a picture and a list of links. One link, one note or one file is something *in* a pack. A new pack can start with its index alone and fill up later.
- **Artifacts**: all the packs of a project or of a Guardian.

## What happens with a request

1. **Question**: the Guardian answers. Nothing is recorded.
2. **Quick action**: the Guardian does it. Only the result stays. A decision goes into the notes. A quick action can be undone and changes no code: anything that needs a review or a merge is at least a small change.
3. **Thought for later**: a backlog item.
4. **Small change**: a task without a milestone.
5. **Research**: a task without a milestone, plus a pack with the report and evidence.
6. **Big idea**: a milestone without a goal. It has the same closing steps as every milestone.
7. **Big idea that interrupts**: the same, and the work in hand is paused.

Questions and quick actions leave no work item, so only the Guardian's state and story show them. **Now** begins with what the Guardian does and why in simple words when the window has told its story, and then shows each window as **Working** or **Stand by**. [Dashboard](dashboard.md) owns the state and the story.

## Work items without a parent

The folders of goals, milestones and tasks stay as they are. Legion gets one fixed goal and one fixed milestone with constant IDs. They mean "no parent".

- No goal given for a milestone: it goes to the fixed goal.
- No goal and no milestone given for a task: it goes to the fixed milestone.
- Only a goal given for a task: refused, because the tool cannot know which milestone is meant.
- The two fixed ones cannot be renamed, finished or deleted. No list shows them, but what is in them is shown openly.
- The answer of the tool says it plainly: "added as a small request, without a milestone".
- Numbers of small requests are not used twice. The fixed milestone keeps the last number given.
- The two are ordinary files like every other goal and milestone, made when the first child needs them. So runs, links and Git work with them as they do today.

The dashboard shows this work and its open count under **Without a goal** on the Goals page. Takeover lists open small requests, with planned ones marked, alongside started milestones without a goal. The two fixed parents are omitted from goal and milestone counts.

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

Computers that share a project's state need compatible versions of Legion.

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

| Place | Belongs to | Who changes it |
| --- | --- | --- |
| `docs/` in a project | The project. Legion shows what the last commit of the main checkout holds | The owner, by merging. Legion's tool cannot change it |
| `.legion/docs/` in a project's main checkout | The work on that project | Any Guardian |
| `docs/` in the Guardian's folder of the Legion home | That Guardian, in every project and in none | That Guardian only |

The last two hold packs. They are on this computer only and Legion keeps no copy, so deleting is final.

A pack is a folder with an `index.json`:

    .legion/docs/20260314-174455-ab12/
      index.json
      Answer and recommendation.md
      Links.md
      How it could sound.ogg

- The folder name is the ID and does not change. The owner sees the title.
- The index alone is enough to start. Files can come later. There are no folders inside.
- The index does not list the files. The folder is the truth, so a file put there by hand shows too, also one whose name starts with a dot.
- A file's name is what the owner sees, so it must be a good name.
- Links go in a Markdown file of the pack, as many as needed, each with words that say what it is.
- A pack survives when its work item is closed. It can also exist without one.
- Plans in `.legion/docs/plans/` are not packs.

**The index holds:** `title` (must), `description`, `workItem`, `tags`, `pinned`. The description also says why the pack exists. `workItem` is the ID of a goal, milestone or backlog item, or `<milestone ID>/<task number>`. Legion checks its form, not whether the item exists. When a task gets another milestone or number, the Guardian updates the pack. A Guardian's own pack has no work item, because work items belong to projects. When a Guardian sets tags, the tool shows the tags in use, so that the same tag is not written in three ways.

**One tool for agents, `artifacts`:** create, rename, delete and list packs and change their index. Add, rename, replace and remove files. Replacing swaps the whole file in one step: a reader sees the old file or the new one, and a failed replacement leaves the old one. On Windows, Legion leaves a read-only file in place when it tries to replace it. Secrets and private data do not belong in a pack.

**Two at once.** Each change takes the [repository guard](coordination.md#the-repository-guard), reads the pack again, changes only what was asked and saves. So a pin and a new title at the same moment both stay. Guardian packs use the same guard on the Legion home, and deleting a Guardian takes it too. An edit by hand does not take the guard.

A file saved by hand under the same name during an add stays in place when the last check sees it. A save in the instant between the last check and the filesystem operation can still collide, including on a rename on Linux or macOS. Outside Git, a project is identified by its `.legion/` directory. Removing that directory by hand just before a pack change takes the guard can let the guard recreate it.

**Which place.** The tool uses the project of the chat. With `scope: guardian` it uses the packs of the Guardian that calls. Legion takes that Guardian from the call ID, so there is no field for another Guardian's name.

**Another Guardian's packs.** A Guardian cannot list or change them with the tool, and cannot add a file from another Guardian's folder. It sends that Guardian a letter, with files if needed. Things for several Guardians go in a project. This keeps things in order. It is not a wall, because an agent can read the owner's files with its own tools. The owner sees all packs on the dashboard.

**Damaged packs.** A pack with a missing or unreadable index, a folder or a link inside is named as a problem. Legion reads again after a short wait before reporting a problem, so a file swap during the first read can finish. The other packs still show. Legion changes or deletes it only after the owner or the Guardian has repaired the folder.

## On the dashboard

The selected project opens its Goals, Backlog, Artifacts and History pages in the terminal and browser. Goal, milestone and task details show the owner's words and any saved pause note.

- Artifacts stands between Backlog and History below the selected project and shows its pack count. It also stands below the selected Guardian when the Guardian has a profile.
- Small requests and milestones without a goal stand in the open, beside the goals.
- A work item counts its packs as “1 artifact” or “2 artifacts” and lists their names under “Artifacts” in its details. The heading and names follow the milestones in goal details. In Backlog and History they come before the long text. A pack's name there opens it on the Artifacts page. A closed item shows its packs in its history entry, and a closed milestone also shows those of its tasks. A closed goal shows only its own packs. A dropped milestone in a goal has no count in the goal panel. Its packs stay on the Artifacts page.
- All lists the project's packs with their dates, descriptions and tags. Pinned packs come first, with each group sorted by title.
- The owner pins and unpins. In the terminal `P` switches the pin of the chosen pack. In the browser each pack has a star. A pinned star always shows. The others appear when the mouse is over the row or the keyboard is in it, and always on a touch screen. A Guardian pins when the owner says so.
- Search works while you type. Both views compare the query, title, description and tags in lowercase NFC. Plain words look at title and description, and `#res` looks for tags starting with `res`. Every word must match. An open pack stays visible until you close it. When a search finds no pack, the page says “Nothing found.”
- The Project documents box groups committed files by their top-level folder. The `docs` row holds files directly in `docs/`, and the `docs/docs` row holds files from the folder called `docs` inside it. Each row shows its file count. Project documents have no tags or pins.

**What can be shown**

| Kind | Browser | Terminal |
| --- | --- | --- |
| Markdown | Formatted | As plain text |
| Any other readable text: program code, JSON, YAML, XML, TOML, INI, scripts, diffs, logs, CSV | Supported languages get colours within their [length and time limits](dashboard.md#formatted-text). Logs and CSV are plain | As plain text |
| Pictures, SVG | Shown | Enter opens the browser at the file |
| Sound, video | A player that waits for play | Enter opens the browser at the file |
| HTML | Its HTML and CSS, in a closed box | Enter opens the browser at the file |
| Anything else, or too large | Name, size and the reason | The same for text. Pictures, sound, video and pages give the reason in the browser |

Files are read when the owner opens them. The pack details list file names and sizes.

An HTML page runs no scripts and gets no data from Legion, because an agent wrote it and it may hold text from the internet. [Dashboard](dashboard.md#files) says what the box keeps out and what it cannot.

## How it looks

The clickable drawing is [demo/work-items.html](demo/work-items.html). Open it in a browser to see every page in both views and to try search, pins and the kinds of files. The names are examples.

### The menu

The chosen project unfolds **Goals**, **Backlog**, **Artifacts** and **History** in the list on the left. History shows its count of readable rows, including zero, once the page loads. The number stays blank when History has problems and no readable row. The other projects stay one line each, so the list stays short.

### A project

The project's own page shows the first three active or waiting goals as timelines. Every further goal in work has a row in **Also in work**. Without a goal in work the page counts paused and planned goals. **Current milestone** shows a milestone in work with or without a goal, and counts any others. See [how the dashboard chooses it](dashboard.md#rules-of-the-content). The last line under the goals shows the backlog count when there are items and opens the full Goals page. When the backlog is the only planned work it opens Backlog. The list keeps the owner’s order and the preview shows why the selected item was parked. **Needs you**, **Now** and **Inbox** follow the goals. Letters appear in **Inbox**. **Needs you** holds only what a Guardian asks the owner, one short question each, such as what comes next or whether to finish with open work. Its choices, such as the paused goals, stand in the details that open from the row. The owner answers the Guardian in its window or on the phone.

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
                   │ │ 3 backlog items · Also paused: Old shop · Without a goal · 1 open                           │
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
                   │ │ ■ Build the card form                 Build 12 min │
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

1. **The story**, shown in full, from the Guardian that told one last. Read it in place. This block appears when a window has a story.
2. **The state** of each open window: Working or Stand by, and what it waits for.
3. **The tasks** that members work on.

The row of a window opens its details with its own whole story: what was done, why, where the work stopped, and what the Guardian waits for. After an interruption the story names the paused work item and its next step, so the owner can follow the way back.

### Goals

Every open goal stands here, with its description, progress and where it stopped. The goals in work come first, then paused goals with the newest pause first, then planned goals in the owner's order. **Without a goal** holds milestones without a goal and small requests.

A milestone's **closing steps** follow the tasks.

| Step | Description |
| --- | --- |
| Rethink | Do we need all of it, and does it fit together? |
| Simplify | Remove what is not needed. |
| Judge | Fresh eyes decide if the result is good and complete. |
| Reflect | What did we learn for next time? |
| Close-out | Write down what came out. |

While active, waiting, paused or planned tasks are open, the steps take one line, *after the tasks*. An empty milestone shows that line until it reaches a closing step. Each step then shows done, now or to come. A done milestone shows five done steps. A dropped milestone shows its outcome. Paused and waiting milestones keep their state beside the stored closing step. Every milestone has them, with or without a goal. The fixed milestone for small requests is only a place and has none. The box Current milestone shows them the same way.

```text
 Legion            │ shop › Goals                                                           5 goals · 3 on their own
                   │
  All work       3 │ ╭─ Goals ───────────────────────────────────── 5 ─╮  ╭─ Without a goal ─────────────────── 3 ─╮
                   │ │ Open the spring shop          paused 2 days ago │  │ milestone Gift car… closing · Simplify │
  Projects         │ │ Customers order and pay online from March.      │  │ Customers give the shop as a present.  │
  shop           2 │ │ ━━━━━━━━━━━━━━━━━━━━                            │  │ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ │
❯   Goals        5 │ │ Stopped at Payment. Next step: refunds.         │  │                                        │
    Backlog      7 │ │                                                 │  │ task Compare three hosts        active │
    Artifacts    7 │ │ Release for Poland           paused 3 weeks ago │  │ Find a host with backups.              │
    History     24 │ │ The shop speaks Polish.                         │  │ River · 1 artifact                     │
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

A goal, milestone or task opens its own details. Move to a milestone or task row within those details and open it the same way. The details show the item's state and any saved note on where it stopped and what comes next. Opening an item reads its companion file and shows the owner's words as text. The browser formats them. The terminal displays each tab as one space and leaves out control characters. A missing companion takes no space. An unreadable companion is reported in the details.

### Backlog

The full list in the owner's order, with a date and up to two lines of the reason for each idea. Open a row for the whole reason.

### Artifacts

Enter or a click opens a pack in the side panel with its description, tags, open work item if known and files. Enter or a click on a file opens it in the same panel. Esc steps back to the pack. The panel starts closed.

The Guardian page shows the same pack list and file details. Work item titles appear only in project packs.

`[P]` switches the pin of the selected pack. In the browser, click its star.

Press `/` to start a search. In the browser you can also click a tag to search for it.

Open a folder in Project documents to see its files. Open a file the same way as in a pack.

```text
 Legion            │ shop › Artifacts                                                            Find: words or #tag
                   │
  All work       3 │ ╭─ All ──────────────────────────────────────────╮  ┏━ Three hosts compared ━━━━━━━━ 4 files ━┓
                   │ │ ★ Market position                       20 Dec │  ┃ Which host costs less and makes         ┃
  Projects         │ │   Who else sells this and what we do better.   │  ┃ backups.                                ┃
  shop           2 │ │   #research                                    │  ┃ For the task Compare three hosts        ┃
    Goals        5 │ │ ★ Payment design                        11 Dec │  ┃                                         ┃
    Backlog      7 │ │   How paying by card works.                    │  ┃ Answer and recommendation.md  read here ┃
    Artifacts    7 │ │   #design                                      │  ┃ Prices.json                   read here ┃
    History     24 │ │   Cart review                            9 Dec │  ┃ How the backup works.mp4        browser ┃
  blog             │ │   What the review found in the cart.           │  ┃ Speed test.html                 browser ┃
                   │ │   #review                                      │  ┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛
  Guardians        │ │   Gift card texts                       26 Dec │
  River          2 │ │   Mails and texts for gift cards.              │
  Stone          1 │ │   #design                                      │
                   │ │   Test with real cards                  15 Dec │
                   │ │   What to try before the shop opens.           │
                   │ │   #review                                      │
                   │ │❯  Three hosts compared                  28 Dec │
                   │ │   Which host costs less and makes backups.     │
                   │ │   #research                                    │
                   │ │   Voice on the phone                    24 Dec │
                   │ │   Can customers order by voice?                │
                   │ │   #research #voice                             │
                   │ ╰────────────────────────────────────────────────╯
                   │ ╭─ Project documents ───────────────────────────╮
                   │ │ docs/design                                 9 │
                   │ │ docs/guides                                  3 │
                   │ ╰────────────────────────────────────────────────╯
                   │

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
[↑↓←→] Move  [Enter] Open  [/] Find  [P] Pin  [Esc] Back
```

### History

What is finished or dropped, the newest first, in one box per local day the work was finished: Today, Yesterday, then the date. A history file without a finish time stands under the day it was filed, an old table row under its saved day. Rows give the kind, title, any outcome other than done and what was inside. An entry shows the closed work's outcome, result, words and contents in plain text. The browser formats the owner's words, the reason for parking and old notes. A legacy row keeps its stored result above a readable note. If a file is missing or damaged, its details close and the page shows the reason. Old notes keep their original text. History shows the exact count of the rows it could read.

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
