# Dashboard

The dashboard shows what Legion works on right now, for whom and why. This document says what stands on it, where each fact comes from and how it stays fresh in a terminal and in a browser. It is for people who build or change it.

**Built** means the code does this. **Not built** is approved design. Everything here is built, except where a part says Not built.

`legion` opens the live terminal page. `legion dashboard --browser` opens the live browser page. `legion dashboard` prints each view once.

The dashboard is about the logical work. [Status](visual-identity.md#status) is mechanical data about Legion itself. [Console output](console.md) owns how a view is drawn, and [Visual identity](visual-identity.md) owns colours and marks.

| Word here | Meaning |
| --- | --- |
| Project | A [sealed repository](guardians.md#who-owns-what) |
| Run | One task that a Guardian gave to a member. A roadmap task can have several runs |
| Intention | One or two sentences on why the run is needed. Every run has one |

## Two views of the same facts

Both show every run that is not closed. The drawings show the page inside `legion`, with its pointer `❯`, Back and keys. `V` switches the view using the current reading and moves the pointer to the first row. The command prints the same rows without the controls, and its columns are as wide as their values.

### By Guardian

What is each Guardian doing? This view comes first.

```text
Dashboard / by Guardian ────────────────────────────────────────────────

River ──────────────────────────────────────────────────────────────────
  Project     Work                       Account     State
❯ shop        Payment page               ● claude-a  active just now
  shop        ■ Build the card form      ● codex-a   Running 12 min
              Customers cannot pay by card. This adds the form.
  shop        ⬡ Check the login fix      ● claude-a  In progress 4 min
              Confirms that the login fix can be merged.
  No project  ■ Compare three hosts      ● codex-a   Done, not closed
              The owner chooses a host this week. This finds the facts.

Stone ──────────────────────────────────────────────────────────────────
  Project     Work                       Account     State
  blog        Write the release notes    ● claude-a  active 9 min ago

Quiet: Fern, Moss
────────────────────────────────────────────────────────────────────────
  Back
────────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Show project · [V] By project · [Esc] Back
```

- A row without a mark is an open conversation: the title of its session and its last activity. It has one row for each project it has read, or one row with No project. A Guardian that works alone has only such rows and does nothing extra for them.
- `■` is a run. `⬡` is a run that only reads a commit, which is a review. The intention stands below each run. A run without a title shows its ID.
- A conversation without a title is called "Untitled conversation".
- Guardians with the newest activity stand first. The others from the list of Guardians share the line Quiet, or [Not known](#quiet-or-not-known). A Guardian with a damaged record keeps its own section.

### By project

Which projects are under work, and what is active in each?

```text
Dashboard / by project ─────────────────────────────────────────────────

Projects ───────────────────────────────────────────────────────────────
❯ shop        ■ Under work    River               1 letter needs you
              Open the spring shop › Payment
              ■ Build the card form                     Running 12 min
              Customers cannot pay by card. This adds the form.
              ⬡ Check the login fix                  In progress 4 min
              Confirms that the login fix can be merged.
  blog        ■ Under work    Stone
              Release 2 › Notes
  garden      Quiet
              Water plan › Sensors

No project ─────────────────────────────────────────────────────────────
  ■ Compare three hosts       River                   Done, not closed
    The owner chooses a host this week. This finds the facts.
────────────────────────────────────────────────────────────────────────
  Back
────────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Open · [V] By Guardian · [Esc] Back
```

- Projects under work stand first, the one with the newest activity on top. Then come the others by name. The second line is the current goal and milestone: the first active one, or else the first waiting one. The takeover brief takes the first that is either, so the two can differ.
- A project has the name of its folder. When two are the same, the folder above is added, as in `work/shop`.

### One project

Enter on a row with a project opens its live page. A row without a project has no Enter action. Page Up and Page Down scroll through a long project page. Esc returns to the same view and row. `legion dashboard --project <folder>` prints the project once. Its row from the view by project stands on top. The parts stand in this order, and an empty part is left out.

| Part | Shows |
| --- | --- |
| Now | Its runs with their intentions, and its conversations |
| Roadmap | Open goals, milestones and tasks with their status. A run that names its roadmap task stands below that task |
| Inbox | Letters for this project that need the owner, each with its reason |
| Backlog | The number of open items |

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
| Overdue, instead of the two above | It takes longer than the minutes that the Guardian expected, if any were given | Yes |
| Did not start | The time to claim it is over | No |
| No watcher | The watching process is gone. The member may still work or may have finished | No |
| Done, Failed, Stopped, Lost, with "not closed" | It ended, and its Guardian still has to look at it | No |

The page repairs no record. The next wait or collect records what happened.

### Quiet or Not known

The page makes one decision for all its idle words: could it read every run, every session that could be open and what each open conversation has read? If not, the missing part may be work of any Guardian or project. Then the page does not say "Nothing is running." or Quiet. It says Not known, and the problem stands on the page. What it did read is still shown.

The dashboard skips a session when no live launch names it and none of its conversation files changed in the last hour. If it cannot check, it reads the session. Start and `legion session list` still check all sessions.

A run counts only when its record can be read. Otherwise the page names it as damaged, and it counts nowhere. The page trusts the values that Legion wrote itself. A record that somebody changed by hand can still give a wrong word. A damaged roadmap, Guardian record or entry in the list of projects hides no work, so it changes none of these words.

## Where each fact comes from

| Fact | Source |
| --- | --- |
| Run: Guardian, title, intention, account, state, start, end | The dispatch journal in the Legion home |
| Project and roadmap task of a run | The same record. A [run without a project](members.md#a-task-without-a-repository) stands under No project |
| Conversation: title, account, last activity, projects read | The session records, the running launches and the reads of each conversation |
| Names of all Guardians | The list of Guardians |
| Goals, milestones, tasks, backlog | The files in `.legion/state` of the project. The read takes no [repository guard](coordination.md#the-repository-guard), follows no links and reports problems |
| Letters that need the owner | The owner's Inbox list of the service, grouped by the repository of the letter |
| Projects | [The list](#the-list-of-projects), open runs and open conversations |

## The list of projects

The list writes itself. When a Guardian has read the whole [context of a place](guardians.md#how-the-context-is-built) and the place is sealed, Legion writes the path of its main checkout to `repos/<key>/path.txt` in the Legion home. The key is made from that path. It is the folder for the owner's [personal notes](guardians.md#where-it-is-kept) on that repository.

- Each project has its own small file, and each write replaces the whole file. So nobody waits, and there is no lock. A file that already has this path is left alone.
- The list is best effort. If a file cannot be written, the read still succeeds.
- The page adds the projects of open runs and of open conversations, so work that is going on shows even without a file. The same main checkout appears once.
- A folder without `.legion` is left out, but its file stays, so the project returns when the folder does. While it has an open run it is shown with "Folder has no .legion".
- An entry that is a link, or that does not hold the path of its project, is left out. The page names it by its place in the Legion home and says to look at it. It follows no link there.
- A project that no Guardian has read is missing. Legion does not search the disk. `--project` refuses it, and also a folder without `.legion`.

## Staying fresh

**Built.** Other programs change the facts and share no signal. After each read the dashboard waits two seconds or ten times the read time, whichever is longer. It reads at once when the owner comes back from a project. [Status](visual-identity.md#status) reads again on F5, Refresh or return from an issue action.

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

- The report reads in the background, so keys work during a read. Each open page has one read at a time. Closing a page cancels its timer and drops the result of any read still running. Only the opening read may show `Loading…`.
- The terminal library writes only cells that differ, so an identical reading leaves the drawing steady. The pointer follows the same row ID and the page scrolls as needed to keep it in view. When the row is gone, the pointer moves to a neighbour.
- For the rows of projects it reads only the order and headings of goals and milestones. Tasks and backlog are read on the page of one project.
- These reads take no lock of Legion. The terminal gives the service at most two seconds to list letters. That Inbox call also puts back letters that a deleted session had taken.
- If the journal is busy or a file is half written, the page shows what the current read found, with the problem and any fix. Only a failure of the whole read keeps the previous view and adds `Read failed.`. The next round tries again.

## Forms

| Form | How to get it |
| --- | --- |
| Live page | Dashboard in `legion`, next to Status among the Legion views |
| Text, once | `legion dashboard`, with `--by project` for the second view or `--project <folder>` for one project. `--width` and `--no-color` work as everywhere |
| JSON, once | The same command with `--json` |
| One HTML file, once | `legion dashboard --html > dashboard.html`. It is the text form with its colours for dark. It has its style inside, no script and no links to load. It is 100 columns wide unless `--width` says otherwise |
| Live in a browser | `legion dashboard --browser`. Add `--by project` or `--project <folder>` to choose the opening view. Use `--json` and `--html` separately |

JSON has the same data for both views. `--by` does not change it. `--project` adds the field `project` with the `roadmap`, the `letters` and the number of `backlog` items of that project. This is the `data` part of the [answer](commands.md#the-answer) that every command shares:

```json
{
  "read_at": "2026-05-04T10:12:00Z",
  "guardians": [{"id": "river", "name": "River", "conversations": [{"id": "5f0c", "session": "7c1e", "title": "Payment page", "account": "claude-a", "last_activity": "2026-05-04T10:11:48Z", "projects": ["/work/shop"]}]}],
  "projects": [{"id": "shop-1a2b3c4d5e6f", "path": "/work/shop", "name": "shop", "under_work": true, "goal": "Open the spring shop", "milestone": "Payment", "letters": 1}],
  "runs": [{"id": "card-form-1", "guardian": "river", "project": "/work/shop", "task_key": null, "title": "Build the card form", "intent": "Customers cannot pay by card. This adds the form.", "account": "codex-a", "review": false, "state": "running", "started": "2026-05-04T10:00:00Z", "ended": null, "expected_minutes": 30}],
  "problems": []
}
```

`guardians` holds all Guardians, so the quiet ones have no conversations. `title` is the run's ID when the Guardian gave none, and `project` is `null` without a project.

- `state` is `starting`, `running`, `overdue`, `not_started`, `no_watcher`, `done`, `failed`, `stopped` or `lost`. The first three count as under work.
- What cannot be read is `null`: `runs` without a readable journal, `letters` without the service. `under_work` is `null` for a project that is Not known.
- A problem about `runs` or `sessions` means that a Guardian without work is Not known, not quiet.
- Each item in `problems` says what it is `about`, with the `id` of the Guardian or project it stands at, a `message` and a `fix` when there is one.

## In a browser

**Built.** The [local door](service.md#the-local-door) serves the dashboard on this computer. The command opens the default browser and ends.

```mermaid
sequenceDiagram
    participant C as legion dashboard --browser
    participant S as Legion service
    participant B as Browser
    C->>S: GET /dashboard/code, with the service key
    S-->>C: an opening code
    C->>B: open the page, with the opening code after #
    B->>S: GET /dashboard, without any key
    S-->>B: an empty page with a small script
    B->>B: clear the fragment
    B->>S: GET /dashboard/key, with the opening code in a header
    S-->>B: the view key
    loop while the tab is visible
        B->>S: GET /dashboard/view, with the view key, the view and the project ID
        S-->>B: HTML and read time, or 202 while busy
        B->>B: pause before the next read
    end
```

- **Who may open it:** whoever can read the service's own key. That is the user of this computer who owns the Legion home. The service key does not reach the browser.
- **The view key** is made new at each start of the service and is not written to a file. It opens only `/dashboard/view`, which only reads. It cannot stop the service, read a letter's text or act as the owner or a Guardian.
- The opening code works once, expires after 30 seconds and opens only the exchange. The service keeps up to eight codes in memory and drops the oldest when it needs space.
- Another user on the same Linux computer who reads the process list during those 30 seconds could use the code first, in which case the owner's page asks them to run the command again.
- The script clears the fragment at once and exchanges the code in the Authorization header. It keeps the view key in page memory and uses no cookie or browser storage.
- The service checks `Host` and `Origin` on all four routes. Only the empty page needs no key or code.
- The browser sends which view is open and, for one project, its ID from the last answer. The service looks this ID up in its own list and accepts no path.
- The service draws the HTML, and the renderer escapes every value. The script replaces the view when the HTML differs and keeps the scroll position and the focused project link if it is still present. The page may load nothing from elsewhere and may not stand inside another page.
- The By project or By Guardian button switches groups. A project link keeps the project colour and is underlined on hover or keyboard focus. Back returns to the previous group.
- A tab pauses while hidden and waits for its answer before starting the next pause. It uses the smaller of the service's read time and its own elapsed time. The service keeps one dashboard read in a separate worker. Other tabs get 202 and try again after 300 milliseconds. Each tab gets its own reading.
- The browser shows why each letter needs attention and leaves its first line in the terminal. Its Inbox read leaves the letter state alone.
- After a reload or a refused opening code or view key, the page asks the owner to run the command again. If the last good answer is more than about 15 seconds old while visible, the page says it is out of date. If the old address stops answering it also prompts the owner to run the command again.

## Empty and broken

| Case | What the page does |
| --- | --- |
| No runs and no open conversation | "Nothing is running." The projects stay in the second view |
| No projects yet | "No projects yet. A project appears when a Guardian has read its whole context or works on it." |
| The service is stopped | The console page works. The Inbox of a project, and one line below the projects, say "Not available, the Legion service is stopped". `--browser` says how to start the service. An open browser tab keeps the last view and marks it out of date |
| The journal cannot be read | The current reading's problem and its fix stand on top. Nothing is called [Quiet](#quiet-or-not-known) |
| The whole reading fails | The last view stays with `Read failed.` until a read succeeds. If the opening read fails, the title and Back stay |
| One run is damaged | The problem stands on top with the ID of the run. Nothing is called Quiet |
| One roadmap is damaged | The problem stands at that project. The rest is shown |
| A record of a session that could be open, or what an open conversation has read, is damaged | The problem stands at its Guardian, and on top in the view by project. A session record that does not tell its Guardian has its problem on top in both. Nothing is called Quiet |
| The Guardian of a run is deleted | Its ID stands in place of the name |

## What stays out

- Starting, stopping, collecting or closing a run. The owner asks a Guardian.
- Limits, sign-ins, workers and versions. They have their own pages.
- Pull requests and checks of a code host, history and charts.
- The text of a task, the report and the output of a member.
- Access from another computer or a phone.
