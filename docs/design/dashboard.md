# Dashboard

The dashboard shows what Legion works on right now, for whom and why. It changes while the owner looks at it. This document says what stands on it, where each fact comes from and how it stays fresh in a terminal and in a browser. It is for people who build or change it.

**Built** means the code does this. **Not built** is a proposed design. Everything here is not built, except where a line says Built.

[Console output](console.md) owns how a view is drawn. [Visual identity](visual-identity.md) owns colours and marks. [Status](visual-identity.md#status) shows whether Legion itself is healthy and holds no work.

| Word here | Meaning |
| --- | --- |
| Project | A [sealed repository](guardians.md#who-owns-what) |
| Run | One task that a Guardian gave to a member. A roadmap task can have several runs |
| Intention | One or two sentences on why the run is needed. Every run has one. **Built** |

## Two views of the same facts

`V` switches between them. Both show every run that is not closed.

### By Guardian

What is each Guardian doing? The dashboard opens with this view.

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

- A row without a mark is a session of the Guardian: its title and last activity. A Guardian that works alone has only such rows and does nothing extra for them.
- `■` is a run. `⬡` is a run that only reads a commit, which is a review. The intention stands below each run.
- Guardians with the newest activity stand first. Those with nothing to show share the line Quiet.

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

- Projects under work stand first, then the others by name. The second line is the current goal and milestone.
- A project has the name of its folder. When two are the same, the folder above is added, as in `work/shop`.

### One project

Enter on a project opens its page. The parts stand in this order, and an empty part is left out.

| Part | Shows |
| --- | --- |
| Now | Its runs with their intentions, and its sessions |
| Roadmap | Open goals, milestones and tasks with their status. A run that names its roadmap task stands below that task |
| Inbox | Letters for this project that need the owner, each with its reason, and the number of the others |
| Backlog | The number of open items |

## Under work

A project is **Under work** when at least one of these is true at the moment of reading:

1. It has a run that is starting or running, and the process that watches this run is alive.
2. An open session was active within the last hour and has read the context of this project since its conversation was last started, resumed or shortened.

Nothing stores this mark. An hour is also the time in which the session list shows an activity in green.

A session that read two projects marks both, because Legion does not know in which one it works at this moment. Activity is the last call to Legion or the last end of a turn. **Built.** So one long turn without such a call can look quiet.

A finished run that nobody closed stays on the page and does not count as under work. The words for a run:

| Words | When |
| --- | --- |
| Starting | It is admitted, and its watching process may still claim it |
| Running 12 min, or In progress for a review | The watching process is alive |
| Overdue | It runs longer than the minutes that the Guardian expected |
| Did not start, No watcher | The time to claim it is over, or the watching process is gone. The next wait or collect records what happened |
| Done, Failed, Stopped, Lost, with "not closed" | It ended, and its Guardian still has to look at it |

The page only reads. It repairs no record, so it can show such a state before anything records it.

## Where each fact comes from

| Fact | Source, **Built** | Needed for the dashboard |
| --- | --- | --- |
| Run: Guardian, title, intention, account, state, start, end, expected minutes | The dispatch journal in the Legion home | The shared read returns only some of these fields. It has to return the rest |
| Project and roadmap task of a run | The same record, as `repo` and `task_key` | The same. A run without a project becomes [possible](members.md#a-task-without-a-repository) |
| Session: title, account, last activity | The session records | Nothing |
| Projects that a session has read | The reads that each open session keeps | Nothing |
| Goals, milestones, tasks, backlog | The files in `.legion/state` of the project | The plain read. The read with tags takes the [repository guard](coordination.md#the-repository-guard) and can write to the activity log |
| Letters | The Inbox of the service | Nothing |
| Projects | – | [The list](#the-list-of-projects) |

## The list of projects

The list writes itself. When a Guardian has read the whole [context of a place](guardians.md#how-the-context-is-built) and the place is sealed, Legion writes the path of its main checkout to `repos/<key>/path.txt` in the Legion home. That folder already holds the owner's [personal notes](guardians.md#where-it-is-kept) for the same repository. The key is made from the path.

- Each project has its own small file. Two sessions that read the same project write the same text, and each write replaces the whole file. So nobody waits, and there is no lock.
- If the file already has this path, nothing is written. If it cannot be written, the read still succeeds.
- When the list is shown, a folder without `.legion` is left out. Its file stays, so the project returns when the folder does.
- A Guardian must read this context before it writes goals or notes there or starts members there. **Built.** So a project that Legion works on is in the list. A project that no Guardian has read yet is missing. Legion does not search the disk.

## Staying fresh

Other programs change the facts: chats, runs and the service. They share no signal. So an open dashboard asks again.

```mermaid
flowchart LR
    F["Journal, sessions, roadmaps, Inbox"] --> R["Dashboard report"]
    R --> D["Data"]
    D -->|changed| V["View"]
    V --> T["Terminal renderer"]
    V --> H["HTML renderer"]
    T -->|"2 seconds later"| R
    H -->|"2 seconds later"| R
    D --> J["JSON"]
```

1. The report reads in the background, so keys work during a read.
2. If the data or a shown time changed, the engine draws the whole view again. The pointer stays on the same row by its ID, and the scroll position stays.
3. The next read starts two seconds after the last one ended. Reads do not pile up.

The page takes no lock of Legion. A read that meets a busy journal gives up after a quarter of a second, keeps the last data of that part and tries again in the next round. Nothing runs when no dashboard is open.

**In the engine.** The [report and view](console.md#one-report-several-forms) stay as they are. New are one live page, which repeats read, compare and draw for any report, and the HTML renderer. Status and Inbox can use the live page later without a change to their reports. The colours, marks and lines of both renderers come from the same roles.

## Forms

| Form | How to get it |
| --- | --- |
| Live page | Dashboard in `legion`, among the Legion views |
| Text, once | `legion dashboard`, with `--by project` for the second view or `--project <folder>` for one project. `--width` and `--no-color` work as everywhere |
| JSON, once | The same command with `--json` |
| One HTML file, once | `legion dashboard --html > dashboard.html`. It has its style inside, no script and no links to load |
| Live in a browser | `legion dashboard --browser` |

JSON has the same data for both views, in the [answer](commands.md#the-answer) that every command shares. `--by` does not change it. `--project` adds the roadmap and the letters of that project.

```json
{
  "read_at": "2026-05-04T10:12:00Z",
  "guardians": [{"id": "river", "name": "River", "sessions": [{"id": "7c1e", "title": "Payment page", "account": "claude-a", "last_activity": "2026-05-04T10:11:48Z", "projects": ["/work/shop"]}]}],
  "projects": [{"path": "/work/shop", "name": "shop", "under_work": true, "goal": "Open the spring shop", "milestone": "Payment", "letters": 1}],
  "runs": [{"id": "card-form-1", "guardian": "river", "project": "/work/shop", "task_key": null, "title": "Build the card form", "intent": "Customers cannot pay by card. This adds the form.", "account": "codex-a", "review": false, "state": "running", "started": "2026-05-04T10:00:00Z"}],
  "problems": []
}
```

## In a browser

The Legion service already answers on this computer only and refuses calls from other web pages. [The local door](service.md#the-local-door) **Built.** The dashboard adds one page to it.

```mermaid
sequenceDiagram
    participant C as legion dashboard --browser
    participant F as Private file
    participant B as Browser
    participant S as Legion service
    S->>F: at its start, the address with a new view key
    C->>B: open the file
    B->>F: read the address and the key
    B->>S: GET /dashboard, without the key
    S-->>B: an empty page with a small script
    loop every 2 seconds while the tab is visible
        B->>S: GET /dashboard/view, with the view key
        S-->>B: the view as HTML, or "not changed"
    end
```

- **Who may open it:** whoever can read the private file. That is the user of this computer who owns the Legion home, the same one who can read the service's own key. The file stands beside that key and is as private as it is.
- **The view key** is made new at each start of the service. It opens only `/dashboard/view`, which only reads. It cannot stop the service, read a letter's text or act as the owner or a Guardian.
- The key travels in the part of the address after `#`, which a browser does not send. The script takes it out of the address bar and sends it as a header. There is no cookie, because a browser would also send that to other programs on this computer.
- The service draws the HTML, and the renderer escapes every value. The page may load nothing from elsewhere and may not stand inside another page.
- After a restart of the service the old page says so and asks the owner to open the dashboard again.

## Empty and broken

| Case | What the page does |
| --- | --- |
| No runs and no active session | "Nothing is running." The projects stay in the second view |
| No projects yet | "No projects yet. A project appears when a Guardian first works in it." |
| The service is stopped | The console page works. Where the letters stand it says "Not available, the Legion service is stopped". `--browser` says how to start the service |
| The journal cannot be read | The problem and its fix stand on top. No project is called Quiet, because that is not known |
| One roadmap or session record is damaged | The problem stands at that project or Guardian. The rest is shown |
| The folder of a run has no `.legion` any more | The run stands below its project with "Folder has no .legion" until the run is closed |
| The Guardian of a run is deleted | Its ID stands in place of the name |
| A narrow terminal | The [rules for width](console.md#width) |

## What stays out

- Starting, stopping, collecting or closing a run. The owner asks a Guardian.
- Limits, sign-ins, workers and versions. They have their own pages.
- Pull requests and checks of a code host, history and charts.
- The text of a task, the report and the output of a member.
- Access from another computer or a phone.

## Open

| Question | Proposal |
| --- | --- |
| Is two seconds the right pause? | Start with it and measure with many projects. If roadmaps are slow, read only those on the screen |
| Do letters that need nobody count? | Show them only on the page of the project, as a number |
