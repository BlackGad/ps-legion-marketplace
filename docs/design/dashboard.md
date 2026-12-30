# Dashboard

The dashboard shows what Legion works on right now, for whom and why. This document says what stands on it, where each fact comes from and how it stays fresh in a terminal and in a browser. It is for people who build or change it.

`legion` opens the live terminal page. `legion dashboard` opens the live browser page. `legion dashboard --text` prints one reading.

The dashboard is about the logical work. [Status](visual-identity.md#status) is mechanical data about Legion itself. [Console output](console.md) owns how a view is drawn, and [Visual identity](visual-identity.md) owns colours and marks.

| Word here | Meaning |
| --- | --- |
| Project | A [sealed repository](guardians.md#who-owns-what) |
| Run | One task that a Guardian gave to a member. A roadmap task can have several runs |
| Intention | One or two sentences on why the run is needed. Every run has one |

## The page in the terminal

**Built.** A list stands on the left. The widgets of the chosen entry fill the rest, and the details of a widget open from the right.

| Entry in the list | Its widgets |
| --- | --- |
| All work | Three counts: needs you, running, to close. Then Needs you, Inbox when it has letters or is unavailable, one card for each project with work, and one for work without a project |
| A project | Goals in work above Needs you, Now, Inbox and Current milestone |
| Goals | Every open goal, plus milestones and tasks on their own |
| Backlog | Every open backlog item in the owner's order |
| A Guardian | Needs you, its work by project, Inbox, its accounts |

### All work

```text
 Legion            │ ╭───────────────────────╮  ╭───────────────────────╮  ╭───────────────────────╮
                   │ │ 2                     │  │ 1                     │  │ 1                     │
❯ All work       4 │ │ needs you             │  │ running               │  │ to close              │
                   │ ╰───────────────────────╯  ╰───────────────────────╯  ╰───────────────────────╯
  Projects         │ ╭─ Needs you ──────────────────────────────────────────────────────────── 2 ─╮
  shop           2 │ │ • Which of the three hosts do we rent?                          20 min ago │
  blog           2 │ │   River                                                                    │
                   │ │ • Merge pull request 612, the card form            chat closed · yesterday │
  Guardians        │ │   shop · River                                                             │
  River          3 │ │                                                                            │
  Stone          2 │ │ 2 older lines                                                              │
  Fern             │ ╰────────────────────────────────────────────────────────────────────────────╯
                   │ ╭─ Inbox ──────────────────────────────────────────────────────────────── 1 ─╮
                   │ │ • Letter in shop                                                 needs you │
                   │ ╰────────────────────────────────────────────────────────────────────────────╯
                   │ ╭─ shop ─────────────── 1 needs you ─╮  ╭─ blog ─────────────────────────────╮
                   │ │ Open the spring shop › Payment     │  │ Release 2 › Notes                  │
                   │ │                                    │  │                                    │
                   │ │ ■ Build the card form       12 min │  │ ■ Check the links           failed │
                   │ │   Customers cannot pay by card.    │  │   Customers need it.               │
                   │ │   River · ● codex-a                │  │   Stone · ● codex-a                │
                   │ │                                    │  │                                    │
                   │ │ • Waiting for hosted…    4 min ago │  │ • Writing release notes  9 min ago │
                   │ │   River · ● claude-a               │  │   Stone · ● claude-a               │
                   │ ╰────────────────────────────────────╯  ╰────────────────────────────────────╯
                   │
                   │ Quiet  Fern
────────────────────────────────────────────────────────────────────────────────────────────────────────
[↑↓←→] Move  [Enter] Open  [Esc] Back
```

Below 80 columns the list stands above and the counts and cards stack. In a box narrower than 56 columns a line keeps only its age beside the text:

```text
╭─ Needs you ──────────────────────────────── 2 ─╮
│ • Which of the three hosts do we r… 20 min ago │
│   River                                        │
│ • Merge pull request 612, the card … yesterday │
│   shop · River · chat closed                   │
│                                                │
│ 2 older lines                                  │
╰────────────────────────────────────────────────╯
```

### One project

```text
 Legion            │ shop                                                           1 needs you
                   │ ╭─ ❯ Goal ────────────────────────────────────────── 2 of 5 milestones done ─╮
  All work       4 │ │ Open the spring shop                                                       │
                   │ │ Customers order and pay online from March.                                 │
  Projects         │ │                                                                            │
  shop           2 │ │ ● ━━━━━━━━━━━━━ ● ━━━━━━━━━━━━━ ◉ ━━━━━━━━━━━━━ ○ ━━━━━━━━━━━━━ ○          │
    Goals        1 │ │ Catalogue       Cart            Payment         Shipping        Spring look│
                   │ │ done            done            now · 5 of 10   next            later      │
    Backlog      7 │ │ 7 backlog items                                                            │
                   │ ╰────────────────────────────────────────────────────────────────────────────╯
  River          3 │ ╭─ Needs you ───────────────────────── 1 ─╮  ╭─ Current milestone ─ 5 of 10 ─╮
  Stone          2 │ │ • Merge pull request 612… yesterday     │  │ Payment                       │
                   │ │   River · chat closed                   │  │ Customers can pay by card.    │
                   │ ╰─────────────────────────────────────────╯  │                               │
                   │ ╭─ Now ─────────────────────────────── 2 ─╮  │ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ │
                   │ │ Story · River                 2 min ago │  │ 5 tasks                  done │
                   │ │ The card form is being built.           │  │ 6 Card form            active │
                   │ │ ─────────────────────────────────────── │  │   Customers enter a card.     │
                   │ │ • Payment page · River         Stand by │  │ 7 Refunds             waiting │
                   │ │   1 member                              │  │ 8 Receipts            planned │
                   │ │ ─────────────────────────────────────── │  │ 9 Bank transfer       planned │
                   │ │ ■ Build the card form            12 min │  │ 10 Test with a card   planned │
                   │ │   Customers cannot pay by card.         │  ╰───────────────────────────────╯
                   │ │   River · ● codex-a                     │
                   │ ╰─────────────────────────────────────────╯
                   │ ╭─ Inbox ───────────────────────────── 1 ─╮
                   │ │ • Letter in shop              needs you │
                   │ ╰─────────────────────────────────────────╯
```

```mermaid
flowchart TD
    Project["Project name and how many need you"] --> Goal["Goal name, description, progress and milestones"]
    Goal --> Needs["Needs you"]
    Needs --> Now["Now"]
    Now --> Inbox["Inbox"]
    Goal --> Goals["Goals page and On its own"]
    Project --> Backlog["Backlog page"]
    Goal --> Current["Current milestone name, description, progress and task preview"]
```

The first three goals in work each span the page with their own timeline. Every remaining goal in work has one row in **Also in work**, with its state or current milestone and progress. A single goal's box also shows its description. When no goal is in work, the first open goal gets its own box, or the box says **None planned**. The last line under the goals shows the backlog count when there are items and opens Goals. If only the backlog holds work, it opens Backlog.

The timeline shows archived and recorded milestones from done through now, next and later. Waiting and paused milestones keep their state. When earlier milestones are uncertain, the goal says so in place of the count. The browser wraps the timeline. The terminal turns it into a list when space is tight.

Open details follow their work item between its goal box and Also in work. If the item or its parent leaves the dashboard, the details close and a notice says the item is gone. A dropped milestone's outcome stays visible in its goal details.

Needs you, Now and Inbox stand on the left. Now has [three blocks](#each-window). The current milestone stands on the right. It groups finished tasks into one row, then shows each active, waiting or paused task with its description and any pause line and up to three planned tasks. Dropped tasks appear in details and are outside the progress count. A “more” row opens the full list. Cards stack at narrow widths. Goal, milestone and task descriptions are optional. Where shown on the page, they take up to two lines.

### The details of a widget

```text
 shop                                      ┃ Milestone
                                           ┃ Payment
 ╭─ Goal ──────────────────────────────────┃ Customers pay by card and get a receipt
 │ Open the spring shop                    ┃ by mail. Bank transfer comes later.
 │ Customers order and pay online from Marc┃
 │                                         ┃ Goal · Open the spring shop       5 of 10
 │ ● ━━━━━━━━━━ ● ━━━━━━━━━━ ◉             ┃ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 │ Catalogue    Cart         Payment       ┃ 1 Prices                             done
 │ done         done         now · 5 of 10 ┃ Prices with and without tax.
 ╰─────────────────────────────────────────┃ 2 Order number                       done
                                           ┃ Every order gets a number customers can
 ╭─ Now ───────────────────────────────────┃ quote.
```

Each goal opens its own panel with its description, milestones and their tasks. The Goals page lists every open goal and its progress, with **On its own** beside it for milestones without a goal and small requests. Backlog lists every open item with its date and a preview of the reason. Open a row for the whole reason. Small request runs show the request number and its title while open, then the number alone after filing. A milestone with a record opens its own panel with the parent goal, any reason it is waiting, and every task. Each open goal lists its finished milestones from history before its recorded milestones. An empty goal says “No milestones yet”. When history is uncertain, the panel says “Earlier milestones · Not known”. Descriptions wrap in full. In the terminal the timeline connects milestones through descriptions and task rows.

Every widget opens its details in the same place. The panel covers the widgets in place and dims the visible board when colour is on. The details hold what [the browser](#in-a-browser) shows for that widget. The terminal's Inbox details also show the first words of each letter. From the details of a [line](#needs-you) that has a link, Enter opens the link in the default browser. If that fails, a notice says so and the link stays readable.

### Keys

| Key | What it does |
| --- | --- |
| Arrows | Up and Down move through the list or widgets. From a widget row they move through its rows and continue into the next widget. Right enters the widgets or rows. From a row, Left and Right move along the Goal timeline or to the neighbouring column when there is one |
| Enter | On a list entry or a project card, show that project or Guardian. On All work in the list, move into its widgets. On a widget or a row, open its details. In the details of a line with a link, open the link |
| Esc | Close the details, then go back from Goals or Backlog to the project, then to All work, then leave the page. In the browser, after a click inside an HTML page, click outside it before pressing Esc |
| Page Up, Page Down | Scroll what is longer than the window |
| P | On a pack, switch its pin |
| / | On Artifacts, start the search |

The browser star is a button named "Pin <title>" that says pressed or not pressed. Tab reaches it, and Enter or Space switches it. The arrow keys pass over it.

The chosen entry keeps its background. The pointer marks where the arrows act in the list or widgets. The chosen widget has a bright border. A new reading keeps the entry, widget, open details and scroll position when it can still show the item. When a finished task leaves the Current milestone list, its details stay open. Closing them returns the pointer to the widget’s heading. When an item with its own details disappears, those details close and a notice stays above the widgets until the next key. A read failure is also visible above the widgets or details.

### Width

From 100 columns the widgets can stand side by side, and the details open from the right. In a narrower window the cards stack and the details cover them. The three overview counts share a row where they fit. Below 80 columns the scrollable list stands above the widgets. All projects and Guardians can be opened at every width.

### Rules of the content

- Every run that is not closed is shown. `■` is a run. `⬡` is a run that only reads a commit, which is a review. `•` is an open conversation, a line or a letter. On All work and a project, every window that `legion` opened and that is still running makes a row. An open chat stands only on its Guardian's page, which says "Open chat" on each conversation. An open conversation without a row still keeps its project under work and its Guardian out of Quiet. A work row uses up to three lines; a window in a project's Now is [shorter](#each-window). Its title and right-aligned state share a line, followed by the reason and the Guardian and account. Narrow cards shorten the state. Long titles and reasons end with an ellipsis, and the details show their full text. A run without a title shows its ID.
- All work cards show `failed`, `lost`, `stopped` or `not closed` for ended runs. The project and Guardian names use their usual blue and pink.
- A conversation stands in each project it has read, or in No project. Without a title it is called "Untitled conversation".
- In the list, projects under work stand first, the one with the newest activity on top. Then come the others by name. Guardians follow the same order. Quiet names are grey. Each group shows a work count in orange if a Guardian request needs the owner, cyan while the group is under work, or grey otherwise.
- A project has the name of its folder. When two are the same, the folder above is added, as in `work/shop`.
- Goals with a member working on a task come first, newest run first by start or request time. The first such run for a goal supplies its current milestone.
- Without a linked run, the takeover brief's choice leads. It prefers the first active goal with an active milestone, then the first active or waiting goal. The other active goals follow, then waiting goals, both in the owner's order. Within each goal the display looks for an active, waiting or paused milestone, in that order.
- The first goal supplies Current milestone and the title on the All work card. The Current milestone box and the goal and milestone details show the same closing steps. When no goal is in work, the project shows the first open goal in the owner's order. On Goals, the remaining paused goals come newest pause first, followed by planned goals in the owner's order.

### Printed once

`legion dashboard --text` prints the widgets of All work, without the list and the keys. `--by guardian` makes one card for each Guardian. `--project <folder>` prints the project page with the first three backlog items and the total. Saved HTML includes the same preview. From the project folder, `legion goals list` prints the full open roadmap and `legion backlog list` prints the backlog. Add `--all` to include closed work.

## Needs you

Needs you shows the requests a Guardian saved under `## Needs you` in its session handoff. Letters appear in Inbox with their own count.

```markdown
## Now
Waiting for the hosted tests of pull request 615.

## Needs you
- shop: Merge pull request 612, the card form <https://example.com/shop/pull/612>
  Tests are green and the review has no open points.
- Which of the three hosts do we rent?
  I recommend the second one. It costs less and has backups.
```

- One top bullet is one line. Indented lines are the full question. `none`, plain paragraphs and code fences make no line.
- Only a heading in the first column, outside a code fence, starts or ends `## Needs you` and `## Now`. An indented one is part of the question.
- A bullet that starts with a name followed by a colon and a space stands at that project when exactly one project has that display name. Otherwise the whole bullet stands under All work and the Guardian.
- A word with `://` is a link, without the `<>` or `()` around it and the punctuation after it. `[words](url)` at the start of a line or after a space counts by its address, and words with `://` in them are dropped. A link must be `http` or `https` with no user name, password, query part or backslash. Its host is plain ASCII letters, digits, dots and hyphens, or an address in square brackets, with an optional port. Any other such word shows as `[link removed]`.
- The link at the end of a bullet opens from the details, exactly as checked.
- The text is shown as text, never as markup. Control characters show as codes.
- Only these bullets leave the handoff.
- A line's age is the time of the last save of its handoff, because a save confirms every bullet in it. A line not confirmed for 7 days moves to "older lines" and leaves the count.
- A line stays when its chat closes, because what it asks for still waits. It then says "chat closed". It goes with the Guardian's next save without it, or with its session. A session writes only its own handoff.
- Requests appear in order of their last save, newest first.
- The answer to a save says how many lines the dashboard shows from it. Nothing is refused.

A handoff that cannot be read or decoded, or is over the size limit, gives no lines and is named on the page. The other handoffs still show.

## Each window

A window's row shows its title and **Working** or **Stand by**, as the [hooks](../../DESIGN.md) saw the turn begin and end: the last state Legion saw, so a wake or a cancel without a hook leaves the old one. Before any hook has spoken it shows its last activity instead. A closed window leaves the dashboard.

In a project's Now, a window on Stand by shows below its title what Legion knows: **Your decision** (the session's current [Needs you](#needs-you) lines, shared by all its windows), else the count of runs under work that this window started, else **Free**, or **Not known** when a read failed. `+N` counts what the line leaves out. A working window shows no second line there.

On a project's page Now has up to three blocks with a line between them. A block without rows has no line.

1. The story, whole and long lines wrapped: "Story · Guardian", its age, then the text. It is the newest story of the windows in this project. Read it in place or scroll through it in a small terminal. Open the window’s row for its details.
2. One row for each window: title, Guardian and state, then what it waits for.
3. The runs.

The count in the title is the number of windows and runs.

The cards of All work and a Guardian's own page have no story block. There the line below the title is the first line of the story, else what a window on Stand by waits for. The row ends with the Guardian and account, and a window's row also with an age: the story's, or the last activity without one. A Guardian's own page leaves out its own name and says "Open chat" instead.

The details of a window show the state, the whole story with its age, and every decision and run that is waited for. The text output and the static page have no details to open, so they show each window's story, its age and all reasons once, after the widgets. A story that stands in Now is not repeated there.

The story exists only for windows opened with the `guardian_story` option on. The launch receipt keeps that answer, and the tool list and the instruction both read it. The story is saved on the window's launch receipt, stays over the end of a turn until the next one replaces it, and is hidden when the option is off.

## Under work

A project is **Under work** when at least one of these is true at the moment of reading. Nothing stores this mark.

1. It has a run that counts as starting or running in the table below.
2. An open conversation was active less than an hour ago and has read the context of this project since it was last started, resumed or shortened.

A conversation is open while the `legion` that started it still runs. A conversation in an open chat has no such process, so it is open while its last activity is less than an hour old. Each conversation counts with its own account, activity and projects. A new conversation of a session does not take over the projects of the one before.

A conversation that read two projects marks both, because Legion does not know in which one it works. Activity is its start, its last call to Legion or its last end of a turn. So one long turn without such a call can look quiet.

| Words for a run | When | Under work |
| --- | --- | --- |
| Starting | Admitted, and the time to claim it is not over | Yes |
| Running 12 min, or In progress for a review | Its watching process is alive, known by its number and start time | Yes |
| Running 31 min, planned 25, in yellow. A review says In progress, and a run not yet started says Starting | It takes longer than the minutes that the Guardian expected, if any were given. The state is `overdue`. Narrow cards show "31 min, planned 25", on a line of its own when it does not fit beside the title. The minutes are at least one more than planned | Yes |
| Did not start | The time to claim it is over | No |
| No watcher | The watching process is gone. The member may still work or may have finished | No |
| Done, Failed, Stopped, Lost, with "not closed" | It ended, and its Guardian still has to look at it | No |

The page repairs no run. The next wait or collect records what happened.

### Quiet or Not known

The page makes one decision for all its idle words: could it read every run, every session that could be open and what each open conversation has read? If not, the missing part may be work of any Guardian or project. Then the page does not say "Nothing is running." or Quiet. It says Not known, and the problem stands on the page. What it did read is still shown.

The dashboard skips a session when no live launch names it and none of its conversation files changed in the last hour. If it cannot check, it reads the session. Start and `legion session list` still check all sessions.

A run counts only when its record can be read. Otherwise the page names it as damaged, and it counts nowhere. The page trusts the values that Legion wrote itself. A record that somebody changed by hand can still give a wrong word. A damaged roadmap, Guardian record or entry in the list of projects hides no work, so it changes none of these words.

A Guardian that needs repair stays in the list by name or ID. Its page points to Status in Legion, and printed views mark the Guardian where it appears. The command's JSON keeps the full problem and repair text.

## Where each fact comes from

| Fact | Source |
| --- | --- |
| Run: Guardian, title, intention, account, state, start, end | The dispatch journal in the Legion home |
| Project and roadmap task of a run | The same record. A [run without a project](members.md#a-task-without-a-repository) stands under No project |
| Conversation: title, account, last activity, projects read | The session records, the running launches and the reads of each conversation |
| Names of all Guardians | The list of Guardians |
| Goals, milestones, tasks, backlog | The files in `.legion/state` of the project. The read takes no [repository guard](coordination.md#the-repository-guard), follows no links and reports problems |
| Letters that need the owner | The owner's Inbox list of the service, grouped by the repository of the letter |
| Lines of [Needs you](#needs-you) | The handoff of each session, open or closed |
| Projects | [The list](#the-list-of-projects), open runs and open conversations |
| Project packs | The indexes and file metadata in the chosen project's main checkout. The read takes no guard and follows no links |
| Project documents | Plain files under `docs/` in the last commit of the main checkout, read only while Artifacts is open |

## The list of projects

The list writes itself. When a Guardian has read the whole [context of a place](guardians.md#how-the-context-is-built) and the place is sealed, Legion writes the path of its main checkout to `repos/<key>/path.txt` in the Legion home. The key is made from that path. It is the folder for the owner's [personal notes](guardians.md#where-it-is-kept) on that repository.

- Each project has its own small file, and each write replaces the whole file. So nobody waits, and there is no lock. A file that already has this path is left alone.
- The list is best effort. If a file cannot be written, the read still succeeds.
- The page adds the projects of open runs and of open conversations, so work that is going on shows even without a file. The same main checkout appears once.
- A folder without `.legion` is left out, but its file stays, so the project returns when the folder does. While it has an open run it is shown with "Folder has no .legion".
- An entry that is a link, or that does not hold the path of its project, is left out. The page names it by its place in the Legion home and says to look at it. It follows no link there.
- A project that no Guardian has read is missing. Legion does not search the disk. `--project` refuses it, and also a folder without `.legion`.

## Staying fresh

Other programs change the facts and share no signal. After each read the dashboard waits two seconds or ten times the read time, whichever is longer. Opening a project, one of its pages or a run linked to a roadmap task requests that project's details. Project, Goals, Backlog and Artifacts use the same reading. It includes pack metadata for the Artifacts count. A goal, milestone or task panel adds that item's companion text to the reading. Its address is `<project>/goals/<kind>:<ids>`, with goal ID, then milestone ID, then task number as applicable. Legion matches the full key against the loaded roadmap before it opens the companion. A reply for a different place is discarded before updating the page, focus or details. A linked run panel can request a project reading. Closing it restores the page's own reading. Returning to All work requests its overview. [Status](visual-identity.md#status) reads again on F5, Refresh or return from an issue action.

```mermaid
flowchart LR
    X["Timer"] --> R["Report reads"]
    F["Journal, sessions, roadmaps, Inbox"] --> R
    R --> D["Data"]
    D --> V["View"]
    V --> T["Terminal renderer"]
    V --> H["HTML renderer"]
    D --> J["JSON"]
```

- The terminal page shows `Loading…` and offers Esc from its first frame through the opening read. It shows the list and navigation hints when that read finishes. Later reads leave the page usable. Each open page has one read at a time. Closing a page cancels its timer and drops the result of any read still running.
- The terminal library writes only cells that differ, so an identical reading leaves the drawing steady. The pointer follows the same entry, widget and row IDs. Open details follow their item ID. When the selected row is gone, the pointer returns to its widget.
- For project rows it reads the order and headings of goals and milestones. It also reads tasks for projects with runs under work that name a task. The page of one project reads its full roadmap and backlog.
- The terminal and browser wait up to one second for a busy dispatch journal. The terminal gives the service at most two seconds to list letters. Whenever it lists the Inbox, the service puts back letters taken by deleted sessions.
- If the journal is busy or a file is half written, the page shows what the current read found, with the problem and any fix. Only a failure of the whole read keeps the previous view and adds `Read failed.`. The next round tries again.

## Forms

| Form | How to get it |
| --- | --- |
| Live page | Dashboard in `legion`, next to Status among the Legion views |
| Text, once | `legion dashboard --text`, with `--by guardian` for Guardian cards or `--project <folder>` for one project |
| JSON, once | `legion dashboard --json` |
| One HTML file, once | `legion dashboard --html > dashboard.html`. It is the text form with its colours for dark. It has its style inside, no script and no links to load. It is 100 columns wide unless `--width` says otherwise |
| Live in a browser | `legion dashboard`. Add `--by guardian` or `--project <folder>` to choose the opening view |

Choose at most one of `--text`, `--html` and `--json`. Use `--width` and `--no-color` with `--text` or `--html`.

The live History page sits below Artifacts. Its read gets the closed rows, exact count, and earlier milestones in one pass. With no readable rows, a read problem gives “Not known” beside the reason. A clean empty list says “No closed items.” A project, Goals or Backlog read opens files named as closed goals or with no recognizable kind only if it needs to resolve a parent's title in an old table. The browser gets row facts and the opened entry's readable text. Old table rows keep their saved result alongside any note. A linked old note is checked only when it is opened. Its request names the whole path relative to the history folder, including any legacy subfolder. If an opened file goes missing or becomes unreadable, its details close with “The item is no longer shown.” The History page gives the reason when a file cannot be opened.

In the terminal, browser and printed dashboard, roadmap problems give one line per affected project, “The roadmap has damaged files. Ask your Guardian.” Other problems keep their own wording, including damaged History files on the History page. The command's JSON keeps the file names and full diagnostics.

`--by` leaves the command’s JSON the same. `--project` adds the field `project` with the `roadmap`, the `letters`, the `backlog` count and `backlog_items` with ID, title, status and reason for every open or planned item. The roadmap includes the optional `description` of each goal, milestone and task. The ID starts with the UTC date. `goals_in_work` gives the IDs of goals in work in display order. `milestone_history` holds the `done` titles and any `problems` for each open goal by ID, from one history read. History records the parent title, so a rename can hide earlier work. A matching title shared with another open or closed goal makes that history uncertain. This is the `data` part of the [answer](commands.md#the-answer) that every command shares:

```json
{
  "read_at": "2026-05-04T10:12:00Z",
  "guardians": [{"id": "river", "name": "River", "conversations": [{"id": "5f0c", "session": "7c1e", "title": "Payment page", "account": "claude-a", "last_activity": "2026-05-04T10:11:48Z", "projects": ["/work/shop"], "window": true, "working": null, "story": null, "story_at": null, "members": []}]}],
  "projects": [{"id": "shop-1a2b3c4d5e6f", "path": "/work/shop", "name": "shop", "under_work": true, "goal": "Open the spring shop", "milestone": "Payment", "letters": 1}],
  "runs": [{"id": "card-form-1", "guardian": "river", "project": "/work/shop", "task_key": null, "title": "Build the card form", "intent": "Customers cannot pay by card. This adds the form.", "account": "codex-a", "review": false, "state": "running", "requested": "2026-05-04T09:59:00Z", "started": "2026-05-04T10:00:00Z", "ended": null, "expected_minutes": 30}],
  "letters": [{"id": "00000000000000000000000000000000", "project": "shop-1a2b3c4d5e6f", "guardian": null, "sender": "Stone", "saved_at": 1777881600.0, "reason": "Waiting 2 days"}],
  "needs": [{"id": "7c1e:9a41c0d2e5f7", "session": "7c1e", "guardian": "river", "project": "shop-1a2b3c4d5e6f", "text": "Merge pull request 612", "details": "Tests are green.", "link": "https://example.com/shop/pull/612", "confirmed": "2026-05-04T10:00:00Z", "chat_closed": false, "older": false}],
  "problems": []
}
```

`guardians` holds all Guardians, so the quiet ones have no conversations. `title` is the run's ID when the Guardian gave none, and `project` is `null` without a project.

- `window` is false for an open chat. `working` is `null` before any hook has spoken. `story` and `story_at` are `null` without a story or with the option off. `members` holds the IDs of the runs under work that the window started. A need's `project` is `null` when its bullet names none, and `older` marks a line that left the count.
- `state` is `starting`, `running`, `overdue`, `not_started`, `no_watcher`, `done`, `failed`, `stopped` or `lost`. The first three count as under work.
- What cannot be read is `null`: `runs` without a readable journal, `letters` without the service. `under_work` is `null` for a project that is Not known.
- Problems reading runs or conversations can leave a Guardian's work Not known. An unreadable handoff is named on the page and leaves the work counts and Quiet as they are.
- Each item in `problems` says what it is `about`, with the `id` of the Guardian or project it stands at, a `message` and a `fix` when there is one.

## In a browser

The dashboard is meant for this computer, not for the internet. A fixed port opened through a tunnel or a proxy can expose it, and whoever then has the view key can read project names, tasks and open questions.

The [local door](service.md#the-local-door) serves the dashboard on this computer using the service's current port. Options → Service → Port sets the preferred port for the next start. A new tab still needs an opening code. The command opens the default browser and ends.

```mermaid
sequenceDiagram
    participant C as legion dashboard
    participant S as Legion service
    participant B as Browser
    C->>S: GET /dashboard/code, with the service key
    S-->>C: an opening code
    C->>B: open the page, with the opening code after #
    B->>S: GET /dashboard, without any key
    S-->>B: the page with its style and script
    B->>B: clear the fragment
    B->>S: GET /dashboard/key, with the opening code in a header
    S-->>B: the view key
    B->>B: keep the view key and the choice for this tab
    par Read the work
        loop while the tab is visible
            B->>S: GET /dashboard/view, with the view key and optional place
            S-->>B: JSON and read time, or 202 while busy
        end
    and Read the limits
        loop on opening and every five minutes while visible
            B->>S: GET /dashboard/limits, with the view key
            S-->>B: cached limits and read time, or 202 while busy
        end
    end
```

- **Who may open it:** whoever can read the service's own key. That is the user of this computer who owns the Legion home. The service key does not reach the browser.
- **The place** is empty for All work, `guardian:<id>` for a Guardian overview, a project ID for its overview, or the project ID followed by `/goals`, `/backlog`, `/artifacts` or `/history`. Terminal and browser use the same addresses. The browser sends `?place=<address>` and keeps its choice in the tab. An unknown project or Guardian, vanished folder or unsupported page address returns 404 and the tab returns to All work. An extra segment after Backlog is unsupported. An extra segment after Goals is accepted only when the detail starts with `goal:`, `milestone:` or `task:`. The reading opens a companion only for an exact item key. A missing item gets the panel's unavailable notice. History accepts the relative file name described above. A failed dashboard read returns 500.
- Pack lists use `<owner>/artifacts`, with a project ID or `guardian:<id>` as the owner. A pack adds `/<pack>` and a file in it adds `/<file>`. The browser reads the list at the page address and uses the file address for `GET /dashboard/file`, with exactly one `place` parameter. It encodes the address once. Each request resolves the sealed project or the Guardian with a profile again. A Guardian that needs repair can still show its packs. If work still refers to a deleted Guardian, its overview remains available and its Artifacts address returns 404. The file request uses the exact listed file name. A wrong address or missing file returns 404.
- In the terminal and browser, selecting a pack name in a work item's details or history clears the pack search and opens the pack on the Artifacts page. Esc closes the pack and stays on Artifacts. To return to the work item, use the page list on the left.
- A project document uses `<project>/artifacts/docs/<path below docs>`. The file route lists the last commit again, looks up the exact path and reads that blob. Its Git object ID is the version. Git has up to three seconds to list files and ten seconds to read a file. The list skips links, submodules and names it cannot decode as UTF-8.
- Project documents require a real `.git` directory with plain Git metadata. Submodules, checkouts with a separate Git folder, clones that share objects, partial clones, and checkouts with Git config includes show no documents. A mention of `promisor`, `partialClone` or `refStorage` in `config` or `config.worktree` also stops the read. So do links or junctions at `HEAD`, `config`, `config.worktree`, `packed-refs`, `shallow`, or anywhere in `objects`, `refs` or `reftable`. The checks do not cover a folder changed at the moment it is being read. A linked worktree uses its main checkout's documents. If the list cannot be read during a refresh, the browser and terminal keep an open document or folder on screen.
- **The view key** is made new at each start of the service. The service keeps it in memory, and the browser tab keeps a copy. It opens `/dashboard/view`, `/dashboard/limits` and `/dashboard/file` across this Legion home. It cannot stop the service, read a letter's text or act as the owner or a Guardian. It can switch the pin of a pack through `POST /dashboard/pin`.
- **The star is the only write.** The request takes one pack address in `place` and `true` or `false` in `pinned`. Each appears once in the query and the body is empty. The service finds the pack in its own list and changes only the pin. A repeat with the same state succeeds.
- The pin request needs the view key, the exact `Host`, and exactly one `Origin`, which must be the dashboard's own address. A foreign page has another origin and no key. The closed box has no origin and no scripts.
- The opening code works once, expires after 30 seconds and opens only the exchange. The service keeps up to eight codes in memory and drops the oldest when it needs space.
- Another user on the same Linux computer who reads the process list during those 30 seconds could use the code first, in which case the owner's page asks them to run the command again.
- The script clears the fragment at once and exchanges the code in the Authorization header. It keeps the view key, the chosen project or Guardian and the `--by` grouping in the tab's `sessionStorage`, never in `localStorage` or the address. A reload without an opening code uses them, so the tab shows the same choice again. An opening code in the address wins. A refused view key is removed from the store. A new opening code drops what the tab kept, also when the code is refused. A tab opened on its own starts with an empty store and needs an opening code. A tab that is reopened, duplicated or opened from this one can carry the key, which works while the service that made it runs.
- The service checks `Host` and `Origin` on all seven GET routes and on `POST /dashboard/pin`. Only the pin accepts an `Origin`. The empty page needs no key or code. The box uses its one-use address.
- The browser asks for project details by ID when opening a project or a run with a roadmap task. The service looks this ID up in its own list and accepts no folder path from the browser. An existing folder named by a run can have an overview that says “Roadmap not available”. Project subpages require a folder with `.legion`. An unreadable project record is named on All work.
- The browser receives dashboard facts with letter summaries and problems that belong on the work page. It looks up goals and milestones in the roadmap by ID. The `display` fields supply the report’s labels, ages, roadmap steps, counts, and previews, omitting empty display fields. The terminal draws those same project facts. The `letters` summaries carry no letter text. The script sets text and attributes. A nonce admits only the bundled script and style. The page may load nothing from elsewhere and may not stand inside another page.
- All work counts what needs the owner, running work and runs to close, and shows Needs you and Inbox above the cards when there is something to show. Cards group work by project unless opened with `--by guardian`. Work without a project stands separately. Quiet names share a line.
- Limits sits below the three counts in All work. It shows the age of the reading and fits as many subscriptions on each row as space allows. Each subscription uses the tool's account colour and shows the available windows with their remaining capacity. Below each bar, the brighter countdown precedes the local reset time, or the window says `not started` when its reset time is missing. The widget and panel use the Limits page wording. Paid appears on one line when a percentage or amount is known. The panel also shows the other accounts sharing the subscription and reasons for unknown limits. Without accounts the widget is hidden. The terminal dashboard and the text, HTML and JSON command output omit limits.
- If an account is out, both the widget and the panel show the Limits page's `out until` line with a live countdown under the account name. This also covers budgets without a bar. The panel shows the account's pay-per-use status or its sign-in instructions when available.
- The browser requests limits when it opens and every five minutes while visible. Reset countdowns follow the page clock between readings. Returning to a tab after its next read is due requests limits at once. The service runs one limits check at a time in its own worker and shares the result across tabs for five minutes. A tab that receives 202 tries again in one second. If a check fails, the widget shows the failure and keeps the last values and their age.
- The service supplies the refresh interval and countdown units to the page. On shutdown it cancels queued limits work and stops before checking another account. The service lock is released while an in-flight probe finishes.
- The list stays on the left or above the cards at 700 pixels and below. It counts the rows of each entry. The count is cyan while the project is [under work](#under-work), or while a Guardian has a live run or was active in the last hour, and muted otherwise. Orange counts beside projects and Guardians show where a Guardian request is waiting. Each row of `letters` names its destination Guardian and project when known. All work's Inbox also includes unaddressed letters.
- Choose a project for its goal timelines, Current milestone, Needs you, Now and Inbox. Goals, Backlog, Artifacts and History open below the selected project. Now has the same [three blocks](#each-window) as in the terminal. Click a milestone to see its tasks and closing steps, or click the Goal to see the full timeline. Click a task or milestone row inside the details to open that item in the same panel. Choose a Guardian for Needs you, work by project, Inbox and accounts, with Artifacts below its name. A click on a line shows its full question, with the link opening in a new tab. Arrows and Tab move. Enter or a click opens details on the right, full width on narrow screens. Esc steps back through the open details, then closes the panel. The × button and a click outside close it from any depth. Focus returns to the opener or the selected page. With the panel closed, Esc goes back through the pages to All work.
- On wide screens drag the panel’s left edge to resize. Double-click that edge to reset. When browser storage is available, the width is kept until the Legion service restarts. The panel fits the window and fills it on narrow screens.
- The goal panel shows that goal's milestones from done to later and their tasks. It stays open when the goal moves between its timeline and Also in work. A state and its count can wrap at spaces. Work shows account, Guardian, task and related runs. Only active or ended runs show elapsed time and an expected end. Times use the local 24-hour clock with a date outside today. Conversations show their state, story, what they wait for and projects. Inbox gives each letter's reason, backlog gives dates and reasons in the order of the terminal, and an account shows its work across Guardians.
- An unchanged reading leaves the page alone until the minute changes. Refresh keeps selection, panel, focus and scroll while the entry remains available. A task preview opens that task's own details. The panel stays on the same task when the preview row goes away, and on the same milestone or task when Current milestone changes. A missing item with its own panel closes that panel with an explanation. A missing project, page or Guardian returns to All work.
- A tab pauses while hidden and waits for its answer before starting the next pause. It uses the smaller of the service's read time and its own elapsed time. The service keeps one dashboard read in a separate worker. Other tabs get 202 and try again after 300 milliseconds. Each tab gets its own reading.
- Partial readings count the work found and flag problems above the widgets when they belong on the work page. Empty counts for uncertain work say Not known.
- A tab with no opening code and no kept view key, or with a refused opening code, asks the owner to run the command again. A refused view key most likely means that the service started again: the page says "Legion was probably restarted. Open Dashboard in Legion or run legion dashboard." and keeps the view it has. These messages stay in sight while the page is scrolled and inside an open panel. Each request has a 15-second limit. When a read fails, the page marks the last view out of date and says what to do if Legion was restarted. The service takes a new port at each start, so an old tab usually gets no answer rather than a refusal, and reloading it then shows the browser's own connection error.

## Formatted text

The service turns Markdown into parts for headings, lists, tables, links and code. The browser builds these from a fixed list of tags and displays HTML in Markdown as text. It keeps the owner's line breaks. Only `http` and `https` links can be clicked, and they open in a new tab. A picture inside Markdown shows its description.

Only the languages in the renderer's table can receive colours. Diff, INI, JSON, SQL and TOML go up to 262,144 characters. YAML, Bash, PowerShell and Python go up to 32,768. The remaining listed languages, such as JavaScript, TypeScript, HTML, Go and Markdown, go up to 4,000. Text stays plain when it exceeds the limit or its language is unlisted.

All code in one file shares a one-second colouring budget. The renderer checks the deadline between tokens. A block still being coloured at the deadline and every later block stay plain. Before colouring, the renderer uses LF line endings and supplies a final line break. Inside a Markdown code example, Pygments colours Markdown syntax and treats inner code as literal text.

| Shown as Markdown | Always plain |
| --- | --- |
| “Your words” of a goal, milestone or task | Titles, descriptions, pause notes and what an item waits for |
| The reason of a backlog item, when it is opened | The two-line preview of that reason in the list |
| “Your words” and “Why it was parked” in history | What came out, why it was dropped and all other facts in history |
| An old history note | Rows of the old history tables |
| | The story, Needs you, Inbox, the reason of a run and problems |

Needs you and the story keep their own rules for checking and removing links. The terminal shows all of these as plain text.

## Files

The browser renders text from project and Guardian packs using the parts of [Formatted text](#formatted-text). The terminal shows the same text files as plain text. Open a picture, sound, video or HTML file in the terminal to jump to it in the browser.

- Files ending in `.md` or `.markdown` are shown as Markdown.
- For other text, Pygments uses the file name to choose the language. The limits above decide whether it gets colours. A damaged JSON file still shows.
- A file must be text in UTF-8, or in UTF-16 or UTF-32 with its mark at the start. Up to 256 KiB is shown, never a part of a larger file.

The browser fetches a file when the owner opens it. The file worker reads files separately from the dashboard worker. The browser keeps the open file and its scroll position through refreshes, so a video plays on. It replaces the open file when a new version is ready. A pack file's version depends on its size and modification time. A replacement by hand that keeps both is noticed when the file is reopened. A project document's version is its Git object ID. Git LFS pointers display as plain text. If a refresh request fails, the browser keeps what it shows and tries again on the next page reading. The service formats each opened Markdown file without putting it in the cache for dashboard words and reasons. A late reply is dropped if the owner has moved on. When the file disappears, the panel returns to the pack or document folder and shows “The item is no longer shown.” inside the panel.

**Pictures, sound and video.** The script fetches the bytes with the view key and gives them to the page as a local copy. Closing or changing the file panel frees the copy. A player starts only when the owner presses play. The largest file is 100 MiB. The browser decides which codecs it can play.

The closed box shows HTML up to 5 MiB. The script asks with the view key and gets an address that works once and for 30 seconds. The service drops expired boxes on dashboard readings and file requests. It keeps up to eight pending boxes in memory and drops the oldest first when it needs space. An SVG is a picture in a small page that Legion writes, so its links and scripts do nothing.

| The box | How |
| --- | --- |
| Runs no scripts, sends no forms | The frame and the answer both say `sandbox` without permissions |
| Has no key and cannot read the dashboard | It has its own empty origin |
| Loads no pictures, styles, fonts or media from elsewhere | The answer's policy allows only what is inside the page |
| A link cannot take the frame to another site or another Legion page | The dashboard's policy allows the frame only one path, the box itself. A wrong or used address there gives an empty refusal |

What the box cannot stop: a page can carry a hint that makes the browser look up or contact a named computer. That tells this computer that the page was opened, and from which network address. The page's writer can choose the computer's name, but the hint carries nothing from Legion. The owner can still open a link in a new tab, with the browser's menu, the middle button, or Ctrl or Shift and a click. That tab is an ordinary page of that site and gets nothing from Legion.

`legion dashboard --json`, `--text` and `--html` do not list packs.

### Why files work this way

**Text.** The Markdown and colour libraries can write HTML themselves, but then the page would insert foreign HTML beside its key. Parts avoid that.

| Tried on this computer | Result |
| --- | --- |
| Raw HTML and a `javascript:` link in Markdown | Stay as text |
| 256 KiB as JSON, XML, JavaScript, YAML, Python, colours only | 0.04, 0.04, 0.36, 0.37, 0.75 seconds |
| `.log`, `.csv`, `.env` | Shown as plain text |
| 256 KiB of plain text drawn by the terminal renderer | 0.1 second for each key press |

**The box: what each means prevents.**

| Means | Prevents | Does not prevent | Cost |
| --- | --- | --- | --- |
| `sandbox` and the answer's policy (in the old plan) | Scripts, forms, new windows, outside content, automatic redirects | A clicked link that moves the frame itself | Small |
| `frame-src 'self'` on the page (old plan) | A clicked link to another site | A clicked link to any Legion page: the request arrives | One word |
| **`frame-src http://<address>/dashboard/box`** (chosen) | Both. Only the box path itself can be asked, and it gives an empty refusal without a fresh address | Connection hints | One line |
| A parser with a list of allowed tags | Links and hints too | Differences between our parser and the browser's | A new library or about 150 lines, plus upkeep |

The parser buys only the last gap, which carries nothing from Legion. So the plan takes the exact path and says the gap openly. These rows follow the web standards and were not tried in a browser. Part 5 has a check that must pass before merge.

**The star's key.** A second key would sit in the same tab store as the view key, so it would protect nothing. The page sends no referrer, and by the fetch rules a `POST` then carries `Origin: null`. So this one request must set `referrerPolicy: "same-origin"`. A test in Node cannot prove it. Part 6 has a check in a real browser.

**Terminal.** Formatted text there stays out for now. The page draws again on every key and would need a memory for drawn text and colours for three palettes.

## Empty and broken

| Case | What the page does |
| --- | --- |
| No runs and no open conversation | "Nothing is running." The list keeps the projects and Guardians |
| No projects yet | "No projects yet. A project appears when a Guardian has read its whole context or works on it." |
| The service is stopped | The console page works. Guardian requests still count, and Inbox says "Not known" and the page says "Not available, the Legion service is stopped". `legion dashboard` says how to start the service and offers `legion dashboard --text`. An open browser tab keeps the last view and marks it out of date |
| The journal cannot be read | The current reading's problem stands on top. Today its fix stands there too. Nothing is called [Quiet](#quiet-or-not-known) |
| The whole reading fails | The last view stays with `Read failed.` until a read succeeds. If the opening read fails, the title and Esc stay |
| One run is damaged | The problem stands on top with the ID of the run. Nothing is called Quiet |
| Roadmap files are damaged | One line at the project gives the count. The rest is shown |
| A Guardian record needs repair | The Guardian stays in the list with a repair mark. Open its page for the Status guidance |
| A record of a session that could be open, or what an open conversation has read, is damaged | The overview names the Guardian when known. The relevant project and Guardian pages show the problem too. Nothing is called Quiet |
| The Guardian of a run is deleted | Its ID stands in place of the name |

## What stays out

- Starting, stopping, collecting or closing a run. The owner asks a Guardian.
- Answering a line or marking it done. The pin is the only thing the owner can change on this page.
- Sign-ins, workers and versions. They have their own pages.
- Pull requests and checks of a code host, run history and charts.
- The text of a task, the report and the output of a member.
- Access from another computer or a phone.
