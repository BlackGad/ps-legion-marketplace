# Dashboard

The dashboard shows what Legion works on right now, for whom and why. This document says what stands on it, where each fact comes from and how it stays fresh in the browser. It is for people who build or change it.

`legion dashboard` and **Dashboard** in the Legion menu open the live dashboard in your default browser. The menu stays open. You can open the dashboard from another device using [a dashboard address and token](#from-another-address).

The dashboard is about the logical work. [Status](visual-identity.md#status) is mechanical data about Legion itself. [Visual identity](visual-identity.md#the-quiet-style-of-the-dashboard) owns colours and marks.

| Word here | Meaning |
| --- | --- |
| Project | A [sealed repository](guardians.md#who-owns-what) |
| Run | One task that a Guardian gave to a member. A roadmap task can have several runs |
| Intention | One or two sentences on why the run is needed. Every run has one |

## The dashboard pages

Choose a page from the menu. On a wide screen, details open beside the list or within the page.

| Entry in the list | Its widgets |
| --- | --- |
| All work | Needs you, Inbox when it has letters or is unavailable, Now by project, Accounts at work by Guardian, and Limits |
| Letters | All, Needs you, Waiting and in work, and Finished. Open a letter to read its text and files in the shared preview. |
| A project | Needs you, then Now and Milestones in work, with the goals in work at the bottom |
| Goals | Counted filters for All, In work, Paused and Planned. Goals come first, followed by milestones without a goal. Choose a row to read its progress, descriptions, closing steps, words and artifacts in one preview. |
| Backlog | One list from newest parked item to oldest, with counted filters for All, New this week and Older. Choose a row to see when it was parked, why, where it came from, its words and artifacts. |
| Documents | Folders and files in the last saved state. Choose a row to see its files and open one in the preview. |
| A Guardian | Needs you with its letters, Windows, Now by project, Accounts at work, and its Artifacts page |

### All work

Needs you spans the page. Each row gives its title and context, with the Guardian on the right. Inbox appears above Now when a letter needs the owner or the Inbox read failed. The left column groups Now by project and shows work without a project separately. The right column lists accounts by Guardian, with the Guardian's window accounts above its worker accounts and run counts. Quiet names share a line when the read is complete. The columns stack on a phone. Limits follows the work with one box per subscription.

### One project

```mermaid
flowchart TD
    Project["Project name"] --> Needs["Needs you"]
    Needs --> Now["Now"]
    Now --> Inbox["Inbox"]
    Project --> Goal["Goal name, description and milestones"]
    Goal --> Goals["Goals page and Without a goal"]
    Project --> Backlog["Backlog page"]
    Project --> Milestones["Milestones in work and their progress"]
```

The project page puts Needs you first. On a wide screen, Now and Inbox are on the left, and milestones and goals in work are on the right. A milestone row shows task progress and the first active task, or its waiting note. Open a milestone or goal to see its details. A phone opens those details in Goals.

When an open item disappears, the dashboard closes its details and shows its last known title. If it was in Goals or Backlog, the notice points to History.

### Details

Each goal opens its own panel with its description, milestones and their tasks. The Goals page lists every open goal and its progress, with **Without a goal** beside it for milestones without a goal. Small requests appear in Now and open in their own preview. Backlog lists every open item with its date and a preview of the reason. Open a row for the whole reason. Small request runs show the request number and its title while open, then the number alone after filing. A milestone with a record opens its own panel with the parent goal, any reason it is waiting, and every task. Each open goal lists its finished milestones from history before its recorded milestones. An empty goal says “No milestones yet”. When history is uncertain, the panel says “Earlier milestones · Not known”. Descriptions wrap in full.

### Rules of the content

- Every run that is not closed is shown. The dashboard uses [labelled signs](visual-identity.md#kinds-and-icons) for Research, Plan, Build and Check. `•` is an open conversation, a line or a letter. On All work and a project, every window that `legion` opened and that is still running makes a row. A work row uses up to three lines; a window in a project's Now is [shorter](#each-window). Its title and right-aligned state share a line, followed by the reason and the Guardian and account. Narrow cards shorten the state. Long titles and reasons end with an ellipsis, and the details show their full text. A run with no recorded kind shows Work in a neutral colour. A run with no usable title shows Untitled run.
- All work cards show `Finished`, `failed`, `lost` or `stopped` for ended runs. The project and Guardian names use their usual blue and pink.
- A window stands in each of its saved projects, or in No project. Without a title it is called "Untitled conversation".
- In the list, projects under work stand first, the one with the newest activity on top. Then come the others by name. Guardians follow the same order. Quiet names are grey. The page list shows an amber count for current Needs you lines and a cyan count for running work.
- A project has the name of its folder. When two are the same, the folder above is added, as in `work/shop`.
- Goals with a member working on a task come first, newest run first by start or request time. The first such run for a goal supplies its current milestone.
- Without a linked run, the takeover brief's choice leads. It prefers the first active goal with an active milestone, then the first active or waiting goal. The other active goals follow, then waiting goals, both in the owner's order. Within each goal the display looks for an active, waiting or paused milestone, in that order.
- The project milestone box shows every active or waiting milestone, including standalone milestones. A planned milestone or one under a paused goal shows while a linked run is under work. Milestones with a linked run under work come first, then those with ended runs. Both groups use the latest finish, start or request time. The dashboard reads the newest 100 closed runs by finish time and skips damaged closed records. Milestones without linked activity follow in roadmap order. On Goals, paused goals come newest pause first, followed by planned goals in the owner's order.
- All work project summaries use the first milestone from that same list and its parent goal, if it has one. With an empty list, the heading uses the first goal in work, if any.

## Letters

Choose **Letters** in the menu or **All letters** on All work. The list shows up to the newest 100 in each group. Needs you uses the same reasons as Inbox. The waiting group includes new and taken letters, and Finished uses the time Post keeps finished letters. A filter with no letters is hidden. A cut list points to Inbox in the Legion menu for older letters. The list shows sender, addressee, state and file count.

An Inbox row opens the same Letters preview. Back returns to the row and its reading position. In the preview the title, sender, addressee and received date come first, followed by the letter's plain text and files with sizes. Relative file names make the same folder rows as on the Artifacts page. Open a file below its row on a wide screen, or in its own detail on a phone. Large view uses the same controls as Artifacts and Documents. If the letter leaves, its preview closes and names the letter. If Post cannot be read, the preview stays open. Reading takes or finishes nothing. When the letter has files and an artifact home, **Save as artifact** appears below the files and names where it stays. After saving it reads **Open the artifact**, names the home and opens the artifact in its own preview. Back and the wide preview's × return to the letter. While saving, the row dims until the reply arrives. The row is hidden in Large view and in an open file on a phone. A read token sees **Open the artifact** after the letter is saved. See [how Post saves a copy](post.md#keeping-a-letter-as-an-artifact).

Below the files, **Give it to a Guardian** opens the other Guardians for an unfinished letter. **Put it back** appears for a letter in work. **Delete this letter** opens a red question that says which files go, whether the artifact stays and who has the letter in work. Focus goes to **Keep it** for Delete and to the first Guardian for Give. Esc closes either question from inside the letter and returns focus to its row. The page opens choices in place for a tap. Delete and the Guardian names stay dimmed and inactive for 1.1 seconds after opening. They can receive focus during the pause and keep it when they become ready. The rows are disabled while a change is pending.

Give and Put back keep the letter open and show what happened. A refresh keeps the text and files in view. A newer revision closes an open question and clears a result about an earlier revision. Delete returns to the list and focuses the next letter, or returns to the page the letter came from. A device with the read right sees how to switch on answer in Authorization.

## Needs you

Needs you shows the requests a Guardian saved under `## Needs you` in its session handoff. Letters appear in Inbox with their own count.

```markdown
## Now
Waiting for the hosted tests of pull request 615.

## Needs you
- shop: Merge pull request 612, the card form <https://example.com/shop/pull/612>
  Tests are green and the review has no open points.
  Answers: Done | Not now
- Which of the three hosts do we rent?
  I recommend the second one. It costs less and has backups.
```

- One top bullet is one line. Indented lines are the full question. `none`, plain paragraphs and code fences make no line.
- The last indented line can start with `Answers:` and give one to four different answers without backticks, each 1 to 40 characters after trimming spaces. Separate them with `|` and put the recommended answer first.
- The browser shows prepared answers as buttons in the row and details when the viewer may answer. Tab reaches them. Questions with no prepared answers say to answer in your Guardian's chat or in a channel that takes orders. Dashboard JSON includes the ordered `answers` array.
- The first answer goes to the session that asked. The row shows the answer and says Sent, with a note when the window is closed. It says the Guardian has read it upon take or finish. The row leaves when the Guardian removes the question. A handoff saved after the letter is finished can ask the same question again.
- If a send gets no reply, or gets a 5xx response from another address, the page reads again and says the result is unknown. If Post cannot read saved answers, the page shows that in place of the buttons until Post is back.
- Changing the prepared answers or their order changes the request ID. An invalid answers line stays in the question text.
- Only a heading in the first column, outside a code fence, starts or ends `## Needs you` and `## Now`. An indented one is part of the question.
- A bullet that starts with a name followed by a colon and a space stands at that project when exactly one project has that display name. The dashboard removes the matched name from the text. A bullet without a unique match keeps its whole text under All work and the Guardian. It also appears on the project's page when the session's open conversations show exactly one project.
- A word with `://` is a link, without the `<>` or `()` around it and the punctuation after it. `[words](url)` at the start of a line or after a space counts by its address, and words with `://` in them are dropped. A link must be `http` or `https` with no user name, password, query part or backslash. Its host is plain ASCII letters, digits, dots and hyphens, or an address in square brackets, with an optional port. Any other such word shows as `[link removed]`.
- The link at the end of a bullet opens from the details, exactly as checked.
- The text is shown as text, never as markup. Control characters show as codes.
- Only these bullets leave the handoff.
- A line's age is the time of the last save of its handoff, because a save confirms every bullet in it. A line not confirmed for 7 days moves to "older lines" and leaves the count.
- A line stays when its chat closes, because what it asks for still waits. It then says "chat closed". It goes with the Guardian's next save without it, or with its session. A session writes only its own handoff.
- Requests appear in order of their last save, newest first.
- The save reply counts the dashboard lines, the requests with answer buttons and any `Answers:` lines that give no buttons. The handoff still saves.

A handoff that cannot be read or decoded, or is over the size limit, gives no lines and is named on the page. The other handoffs still show.

## Each window

A window's row shows its title and **Working** or **Stand by**, as the [hooks](../../DESIGN.md) saw the turn begin and end. A wake or a cancel without a hook leaves the last known state. The browser shows the window's age and adds the state pill once a hook has reported. A closed window leaves the dashboard.

On a project, Now starts with one box per Guardian window. Its heading names the Guardian and window, and the box shows its state, account and the first line of its story. Read the whole story opens the story with its age and the decisions and runs the window is waiting for. Without a story, the box shows what the window is waiting for when known. The runs follow with their sign, title, reason, Guardian, account and time. When ten or more runs are under work, their reasons move into the details. Windows and ended runs do not count toward that threshold.

Run details start with the kind, account, requested model and state, followed by the title and full description. A chosen reasoning level follows the requested model or Default of the account after a comma. Progress lists the lifecycle. An ended run shows how long it took. If it started, the last step says its Guardian reads the result next. **Not built:** the [notice](tools.md#a-notice-from-the-output) of a finished run, such as actions that were not allowed, stands below the steps in the quiet sand colour. While the run waits for its Guardian, a second line says “River reads this next and asks you if there is something to decide.”, with the Guardian's name. Only runs under work show a progress bar and an expected end when there is an estimate. Guardian and Belongs to come below Progress, then the linked milestone and its tasks. A run leaves Now when its Guardian closes it.

Every Guardian reads five short rules about keeping the owner informed, under Keep the owner with you in its base context. Every Guardian window also gets the story tool and, in the same section, guidance on when to use it. An open chat gets the rules only. The story stays on the window’s launch receipt until the next story replaces it or the window closes.

## Under work

A project is **Under work** when at least one of these is true at the moment of reading. Nothing stores this mark.

1. It has a run that counts as starting or running in the table below.
2. An open Guardian window was active less than an hour ago and has this project in its saved list.

A conversation is open while the `legion` that started it still runs. A conversation in an open chat has no such process, so it is open while its last activity is less than an hour old. Each window counts with its own account, activity and projects. A chat without a window can still leave requests in Needs you.

Each completed project context read saves a project path in the session's `projects` folder for that conversation. A Legion window uses the tool's chat ID within the conversation, or the launch ID until the tool provides a chat ID. An open chat uses its own saved launch ID. Reopening the same chat keeps its projects. When the tool reports shortening the chat, the first completed project context read replaces its saved projects. The previous set stays visible until that read finishes, and later reads add to the new set. If the compaction event reports a changed chat ID, Legion copies the saved paths to the new ID. A fresh chat starts with none, including when Legion reuses a conversation record for a new chat ID. These paths are used for the dashboard only. Rereading and write checks still use the separate proof of reading.

A window with two saved projects marks both, because Legion does not know in which one it works. Activity is its start, its last call to Legion or its last end of a turn. So one long turn without such a call can look quiet.

On its Guardian's page, each open window shows its story and project names. On a phone, tap the story to read it in place. In the browser those names open their projects. Accounts at work starts with the distinct window accounts marked overseer. A short rule divides them from the active worker accounts and their run counts.

| Words for a run | When | Under work |
| --- | --- | --- |
| Starting | Admitted, and the time to claim it is not over | Yes |
| The kind and elapsed time, such as Build 12 min | Its watching process is alive, known by its number and start time | Yes |
| Build 31 min, planned 25 !, in sand. A run still waiting to start says Starting | It takes longer than the minutes that the Guardian expected, if any were given. The state is `overdue`. Narrow cards wrap the state and timing below the title when needed. The minutes are at least one more than planned | Yes |
| Did not start | The time to claim it is over | No |
| No watcher | The watching process is gone. The member may still work or may have finished | No |
| Finished, Failed, Stopped, Lost | It ended, and its Guardian still has to look at it | No |

The page repairs no run. The next wait or collect records what happened.

### Quiet or Not known

The page makes one decision for all its idle words. If a run, a session that could be open or an open conversation's project record is unreadable, the missing part may be work of any Guardian or project. The page says Not known where it would say Quiet or "Nothing is running." It shows the problem and the work it could read.

The dashboard skips a session when no live launch names it and none of its conversation files changed in the last hour. If it cannot check, it reads the session. Start and `legion session list` still check all sessions.

A run counts only when its record can be read. Otherwise the page names it as damaged, and it counts nowhere. The page trusts the values that Legion wrote itself. A record that somebody changed by hand can still give a wrong word. A damaged roadmap, Guardian record or entry in the list of projects hides no work, so it changes none of these words.

When a saved conversation project path becomes a link, the dashboard leaves that path out of the conversation. Other work counts still use the readable records.

A Guardian that needs repair stays in the list by name or ID. Its page points to Status in Legion. The command's JSON keeps the full problem and repair text.

## Where each fact comes from

| Fact | Source |
| --- | --- |
| Run: Guardian, title, intention, account, state, start, end | The dispatch journal in the Legion home |
| Project and roadmap task of a run | The same record. A [run without a project](members.md#a-task-without-a-repository) stands under No project |
| Conversation: title, account, last activity, projects read | The session records, the running launches and the saved project paths for each chat |
| Names of all Guardians | The list of Guardians |
| Goals, milestones, tasks, backlog | The files in `.legion/state` of the project. The read takes no [repository guard](coordination.md#the-repository-guard), follows no links and reports problems |
| Letters that need the owner | The owner's Inbox list of the service, grouped by the repository of the letter |
| Lines of [Needs you](#needs-you) | The handoff of each session, open or closed |
| Projects | [The list](#the-list-of-projects), open runs and open conversations |
| Project artifacts | The indexes and file metadata in the chosen project's main checkout. The read takes no guard and follows no links |
| Documents | Plain files under `docs/` in the last commit of the main checkout, listed only while Documents is open |

## The list of projects

The list writes itself. When a Guardian has read the whole [context of a place](guardians.md#how-the-context-is-built) and the place is sealed, Legion writes the path of its main checkout to `repos/<key>/path.txt` in the Legion home. The key is made from that path. It is the folder for the owner's [personal notes](guardians.md#where-it-is-kept) on that repository.

- Each project has its own small file, and each write replaces the whole file. So nobody waits, and there is no lock. A file that already has this path is left alone.
- The list is best effort. If a file cannot be written, the read still succeeds.
- The page adds the projects of open runs and of open conversations, so work that is going on shows even without a file. The same main checkout appears once.
- A folder without `.legion` is left out, but its file stays, so the project returns when the folder does. While it has an open run it is shown with "Folder has no .legion".
- An entry that is a link, or that does not hold the path of its project, is left out. The page names it by its place in the Legion home and says to look at it. It follows no link there.
- A project that no Guardian has read is missing. Legion does not search the disk. `--project` refuses it, and also a folder without `.legion`.

## Staying fresh

Other programs change the facts and share no signal. After each read the dashboard waits two seconds or ten times the read time, whichever is longer. Opening a project, one of its pages or a run linked to a roadmap task requests that project's details. Project, Goals, Backlog, Documents and Artifacts share the project reading, including artifact metadata for the Artifacts count. Documents adds one Git listing while its page is open. The browser searches that list locally, and Git reads a file when you open it. Opening a goal, milestone or task in Goals adds that item's companion text to the reading. Its address is `<project>/goals/<kind>:<ids>`, with goal ID, then milestone ID, then task number as applicable. Legion matches the full key against the loaded roadmap before it opens the companion. A reply for a different place is discarded before updating the page, focus or details. An open run linked to a milestone can request a project reading. Closing it restores the page's own reading. Returning to All work requests its overview. [Status](visual-identity.md#status) reads again on F5, Refresh or return from an issue action.

```mermaid
flowchart LR
    X["Timer"] --> R["Report reads"]
    F["Journal, sessions, roadmaps, Inbox"] --> R
    R --> D["Data"]
    D --> B["Browser dashboard"]
    D --> J["JSON"]
```

- For project rows it reads the order and headings of goals and milestones. It also reads tasks for projects with runs under work that name a task. The page of one project reads its full roadmap and backlog.
- Dashboard reads wait up to one second for a busy dispatch journal. Whenever it lists the Inbox, the service puts back letters taken by deleted sessions.
- If the journal is busy or a file is half written, the page shows what the current read found, with the problem and any fix. Only a failure of the whole read keeps the previous view and adds `Read failed.`. The next round tries again.

## Forms

| Form | How to get it |
| --- | --- |
| Browser | Choose **Dashboard** in the Legion menu or run `legion dashboard`. Add `--by guardian` or `--project <folder>` to the command to choose the opening view. |
| JSON | Run `legion dashboard --json` for one reading. |

The live History page sits below Artifacts. It groups the closed rows under one heading for each local day the work was finished, the newest first (using the local filing day with no time when a history file has no usable finish time, and the saved date with no time for an old table row). An open page moves "Today" to "Yesterday" at the next reading after midnight. Its read gets the closed rows, exact count, and earlier milestones in one pass. With no readable rows, a read problem gives “Not known” beside the reason. A clean empty list says “No closed items.” A project, Goals or Backlog read checks closed goals when an old table needs a parent's title. Week includes today and the previous six days. A custom range includes both dates and sorts them if entered in reverse order. In the browser, Enter or leaving the field applies a typed date. The fields swap only after focus leaves the range. The browser gets row facts and the opened entry's readable text. On a wide screen, the list shows the outcome and the preview shows the saved time. Structured history shows Result or Why it was removed, then the names, states and saved results of the parts inside. The browser shows the owner's words for the selected item. Old table rows keep their saved result alongside any note. A linked old note is checked only when it is opened. Its request names the whole path relative to the history folder, including any legacy subfolder. A failed read keeps the open details on screen. When the file is confirmed missing, its details close with a notice. The History page gives the reason when a file cannot be opened.

Dashboard roadmap problems give one line per affected project, “The roadmap has damaged files. Ask your Guardian.” The Goals page also names damaged roadmap files. Other problems keep their own wording, including damaged History files on the History page. The command's JSON keeps the file names and full diagnostics.

`--by` leaves the command’s JSON the same. `--project` adds the field `project` with the `roadmap`, the `letters`, the `backlog` count and `backlog_items` with ID, title, status and reason for every open or planned item. The roadmap includes the optional `description` of each goal, milestone and task. The ID starts with the UTC date. `goals_in_work` gives the IDs of goals in work in display order. `milestone_history` holds the `done` titles and any `problems` for each open goal by ID, from one history read. History records the parent title, so a rename can hide earlier work. A matching title shared with another open or closed goal makes that history uncertain. This is the `data` part of the [answer](commands.md#the-answer) that every command shares:

```json
{
  "read_at": "2026-05-04T10:12:00Z",
  "guardians": [{"id": "river", "name": "River", "conversations": [{"id": "5f0c", "session": "7c1e", "title": "Payment page", "account": "claude-a", "last_activity": "2026-05-04T10:11:48Z", "projects": ["/work/shop"], "window": true, "working": null, "story": null, "story_at": null, "members": []}]}],
  "projects": [{"id": "shop-1a2b3c4d5e6f", "path": "/work/shop", "name": "shop", "under_work": true, "goal": "Open the spring shop", "milestone": "Payment", "letters": 1}],
  "runs": [{"id": "card-form-1", "guardian": "river", "project": "/work/shop", "task_key": null, "title": "Build the card form", "intent": "Customers cannot pay by card. This adds the form.", "account": "codex-a", "model": "fixture-5.6", "effort": "high", "state": "running", "requested": "2026-05-04T09:59:00Z", "started": "2026-05-04T10:00:00Z", "ended": null, "expected_minutes": 30}],
  "letters": [{"id": "00000000000000000000000000000000", "project": "shop-1a2b3c4d5e6f", "guardian": null, "sender": "Stone", "saved_at": 1777881600.0, "reason": "Waiting 2 days", "first_line": "Which card brands do we accept?", "start": "Which card brands do we accept?", "more": false}],
  "needs": [{"id": "7c1e:9a41c0d2e5f7", "session": "7c1e", "guardian": "river", "project": "shop-1a2b3c4d5e6f", "text": "Merge pull request 612", "details": "Tests are green.", "link": "https://example.com/shop/pull/612", "answers": [], "confirmed": "2026-05-04T10:00:00Z", "chat_closed": false, "older": false}],
  "problems": []
}
```

`guardians` holds all Guardians and their open conversations, including chats without windows. `title` is the run's ID when the Guardian gave none, and `project` is `null` without a project.

- `window` is false for an open chat. `working` is `null` before any hook has spoken. `story` and `story_at` are `null` without a story. `members` holds the IDs of the runs under work that the window started. A need's `project` is `null` when its bullet names none, and `older` marks a line that left the count.
- `state` is `starting`, `running`, `overdue`, `not_started`, `no_watcher`, `done`, `failed`, `stopped` or `lost`. The first three count as under work.
- A letter's `sender` is who wrote it, `project` its project and `saved_at` when it was written. `first_line` is the first line of the letter. `start` is the first 600 characters of its plain text, and `more` says that the text goes on. `start` is `null` when the text cannot be read, and empty for a letter with only files.
- What cannot be read is `null`: `runs` without a readable journal, `letters` without the service. `under_work` is `null` for a project that is Not known.
- Problems reading runs or conversations can leave a Guardian's work Not known. An unreadable handoff is named on the page and leaves the work counts and Quiet as they are.
- Each item in `problems` says what it is `about`, with the `id` of the Guardian or project it stands at, a `message` and a `fix` when there is one.

## In a browser

The dashboard listens on this computer only. Another device reaches it through the owner's own tunnel or proxy and [signs in with a token](#from-another-address). A tunnel or proxy that rewrites the address to the service's own exposes the local dashboard. Whoever has the view key can read it and act as the owner by answering questions, giving, putting back or deleting letters, saving them as artifacts and pinning artifacts.

The [local door](service.md#the-local-door) serves the dashboard on this computer using the service's current port. Saving a port under Options → Service → Port restarts the service through its login entry. Open the dashboard again after a restart. A new tab needs an opening code. The command opens the default browser and ends.

```mermaid
sequenceDiagram
    participant C as legion dashboard
    participant S as Legion service
    participant B as Browser
    C->>S: POST /dashboard/code, with the service key
    S-->>C: an opening code
    C->>B: open the page, with the opening code after #
    B->>S: GET /dashboard, without any key
    S-->>B: the page with its style and script
    B->>B: clear the fragment
    B->>S: POST /dashboard/key, with the opening code in a header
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

- **Who may open it:** on the service's own address, the owner opens the dashboard with a one-use code. The service key stays in Legion. Under another host name, the shell is public and each dashboard read needs a valid token. The view includes the token's name and right. Both rights give the same access to the four read routes.
- **The place** is empty for All work, `letters` for Letters, `guardian:<id>` for a Guardian overview, a project ID for its overview, or the project ID followed by `/goals`, `/backlog`, `/documents`, `/artifacts` or `/history`. The browser sends `?place=<address>` and keeps its choice in the tab. An unknown project or Guardian, vanished folder or unsupported page address returns 404 and the tab returns to All work. Backlog accepts an exact item ID after the page name. An extra segment after Goals is accepted only when the detail starts with `goal:`, `milestone:` or `task:`. The reading opens a companion only for an exact item key. A missing item gets an unavailable notice. History accepts the relative file name described above. A failed dashboard read returns 500.
- The browser keeps the open detail addresses in order and reads the top one from the latest data. A row can leave the page while its detail is still open. When a read confirms the item has gone, the browser returns to the previous detail or the page and shows the notice once. A dashboard opening link can include `place` for a goal, milestone, task, history file, document, artifact or artifact file. Backlog links use `<project>/backlog/<item-id>` and History links use `<project>/history/<relative-file-name>`. They open the row’s preview. A History link opens the preview even outside the filtered dates. The tab keeps the preview on refresh. Click the row again or use × (Close preview) to close the list preview.
- On Goals and Backlog, a damaged file elsewhere in the same list can keep a missing item's open detail on screen until the list can be read in full.
- In the wide Goals preview, one milestone with parts opens at a time. Its tasks show below it. Milestones in work also show their closing steps. The first milestone in work opens with the goal, and a milestone or task link opens its own milestone. Refresh keeps the open milestone. Backlog rows on wide screens show the number of linked artifacts below the parked date. Links in each preview show the artifact name and file count.
- The Letters list comes from `GET /dashboard/view?place=letters` as `display.letters`. Open a retained letter by ID, dropping the row’s `letter:` prefix, through `GET /dashboard/letter`. It returns `text` and `files`, along with `keep` when the letter has an artifact home and files. `POST /dashboard/keep` returns 204 when the copy is at the given `keep.address`. The file rows contain names, sizes and addresses in the form `letters/<letter-id>/<part-id>`. A gone letter returns 404 `missing`. A damaged letter returns 503 `unavailable` with "Could not read this letter. Try again."
- Artifact lists use `<owner>/artifacts`, with a project ID or `guardian:<id>` as the owner. An artifact adds `/<artifact>` and a file in it adds `/<file>`, which may be a path with `/`. The browser reads the list at the page address and uses the file address for `GET /dashboard/file`, with one `place` parameter. It encodes the address once. Each request resolves the sealed project or the Guardian with a profile again. A Guardian that needs repair can still show its artifacts. If work still refers to a deleted Guardian, its overview remains available and its Artifacts address returns 404. The file request uses the exact listed file name or path. A wrong address or missing file returns 404.
- Selecting an artifact name in a work item's details or history clears the artifact search and opens the artifact on the Artifacts page. The arrow or browser Back returns to the work item on both widths. On a wide screen closing the preview stays on Artifacts.
- A project document uses `<project>/documents/<path below docs>`. The file route lists the last commit again, looks up the exact path and reads that blob. Its Git object ID is the version. Git has up to three seconds to list files and ten seconds to read a file. The list skips links, submodules and names it cannot decode as UTF-8.
- Project documents require a real `.git` directory with plain Git metadata. The service refuses linked metadata, a separate common Git directory, object alternates, and reftable storage. It resolves HEAD from the local metadata and reads the commit from the project's object folder using a temporary Git directory with its own settings. A partial clone can show documents when the required objects are present locally. The checks do not cover a folder changed at the moment it is being read. A linked worktree uses its main checkout's documents. If the list cannot be read during a refresh, the browser keeps the open artifact, document folder or file on screen. The browser keeps the same search field on Documents and Artifacts while refreshing the rows, including its caret and any unfinished input.
- **The view key** is made new at each start of the service. The service keeps it in memory, and the browser tab keeps a copy. It opens `/dashboard/view`, `/dashboard/limits`, `/dashboard/file`, `/dashboard/letter` and `/dashboard/diagram` across this Legion home. On the service address it also authorizes dashboard writes in the owner's name.
- **The star** uses `POST /dashboard/pin` with the artifact address and the new state in a JSON body. The service finds the artifact in its own list and changes only the pin. A repeat with the same state succeeds.
- **An answer button** uses `POST /dashboard/answer` with the question ID, the choice and the displayed timestamp in a JSON body. The [description](service.md#the-description) lists the fields and errors. The service accepts a known session and rereads its handoff. Post saves the first answer and accepts a repeat of that answer. A changed or removed question returns 404. A question asked again after its answer was finished also returns 404 if the press came from a view confirmed before that finish. A different answer returns 409 with the first answer. Post unavailable returns 503.
- **Letter actions** use `POST /dashboard/letter/change` with the ID, the Letters row's `revision`, the `action` (`give`, `put_back` or `delete`) and the Guardian ID for Give. Post applies the change only at the shown revision. It returns the Inbox sentence in `detail`, with 200 for a change, 409 for a changed or unsuitable state, and 404 for a gone letter. The `Legion-Letter-Revision` header identifies the revision produced by Give or Put back or reported by a conflict.
- A dashboard write requires a view key or a token with the answer right, one `Host` and one `Origin` matching the address, and a JSON body up to 64 KiB. The reads and diagram also take a [dashboard token](service.md#the-local-door) on the service address, for programs and Swagger. `/dashboard/file`, `/dashboard/letter` and `/dashboard/box` take each query field once, or answer 400. A foreign page has another origin and no key. Scripts in the closed HTML frame have an opaque origin and no key.
- The opening code works once, expires after 30 seconds and opens only the exchange. The service keeps up to eight codes in memory and drops the oldest when it needs space.
- Another user on the same Linux computer who reads the process list during those 30 seconds could use the code first, in which case the owner's page asks them to run the command again.
- The script clears the fragment at once and exchanges the code in the Authorization header. It keeps the view key, the chosen project or Guardian and the `--by` grouping in the tab's `sessionStorage`, never in `localStorage` or the address. A reload without an opening code restores the current list, its filter and its open row. An opening code in the address wins. A refused view key is removed from the store. A new opening code drops what the tab kept, also when the code is refused. A tab opened on its own starts with an empty store and needs an opening code. A tab that is reopened, duplicated or opened from this one can carry the key, which works while the service that made it runs.
- The service checks `Host` and `Origin` on all dashboard routes. The diagram and all writes use the exact dashboard origin. The [service door](service.md#the-local-door) lists the routes available under other host names.
- The browser asks for project details by ID when opening a project or a run with a roadmap task. The service looks this ID up in its own list and accepts no folder path from the browser. An existing folder named by a run can have an overview that says “Roadmap not available”. Project subpages require a folder with `.legion`. An unreadable project record is named on All work.
- The browser receives dashboard facts with Inbox summaries and problems that belong on the work page. It looks up goals and milestones in the roadmap by ID. The `display` fields supply the report’s labels, ages, roadmap steps, counts, and previews, omitting empty display fields. The `letters` summaries carry the first line as plain text; `project.letters` is left out. The script sets text and attributes. A nonce admits only the bundled script and style. The page may load nothing from elsewhere and may not stand inside another page.
- All work starts with Needs you and any Inbox entries. Now and Accounts at work come next, then Limits. Now groups work by project unless opened with `--by guardian`. Work without a project stands separately. Accounts at work lists window and worker accounts by Guardian, counting only active runs. On a phone the section heading counts distinct worker accounts. Runs without a Guardian say Unassigned. Quiet names share a line when the reading is complete.
- Limits in All work shows the age of the reading and a [box for each subscription](visual-identity.md#boxes-for-limits). It uses the first current reading in each subscription for the numbers. Press a box to see every account with its kind. On a wide screen it opens over its neighbours. Press it again to close. One box opens at a time, and automatic refresh keeps it open while the subscription remains. On a phone, the closed Limits section shows the lowest remaining percentage. Paid appears when its percentage or amount is known. Without accounts the widget is hidden. The JSON command output omits limits.
- An open box shows `out until` with a live countdown when an account is out. It also shows pay-per-use status or sign-in instructions when available.
- The browser requests limits when it opens and every five minutes while visible. Reset countdowns follow the page clock between readings. Returning to a tab after its next read is due requests limits at once. The service runs one limits check at a time in its own worker and shares the result across tabs for five minutes. A tab that receives 202 tries again in one second. If a check fails, the widget shows the failure and keeps the last values and their age.
- The service supplies the refresh interval and countdown units to the page. On shutdown it cancels queued limits work and stops before checking another account. The service lock is released while an in-flight probe finishes.
- The page list starts at 240 pixels and remembers its width across reloads when browser storage is available. Drag the separator or focus it and use the Left and Right keys. It stays between 130 and 480 pixels and leaves at least 300 for the page. Double-click to reset. The wide page keeps a scrollbar gutter and shows the owner's name above the page title.
- The same menu opens one project or Guardian at a time. Press the owner's name to show its pages, then press a page to navigate. The current owner and page are marked. Counts beside the project pages come from the loaded project. A signed-in device's token name and Sign out appear at the end. At 700 pixels and below, the fixed bar opens the menu, starts with the current owner and page, and forgets manual expansions when closed. The sections [fold](visual-identity.md#on-a-phone), and browser storage keeps what you opened or closed.
- The menu shows a cyan count of active runs, an amber ◆ count of current Needs you requests and the count of retained letters. A ? stands for an unknown running count. Each letter row names its destination Guardian and project when known and shows the file count when it has files. The service remembers file counts in memory once it reads the manifests. On a wide screen the project Inbox hides the destination since the page already names the project. All work's Inbox also includes unaddressed letters.
- Requests, projects in Now, stories, runs and Limits boxes open in place. Press again to close. One item per list opens at a time. A story and a run in the same Now list share that choice. A data refresh keeps the open item and section folds. The pressed title keeps its place, and the next scroll reclaims any temporary space used to hold it. A wide project overview also opens milestones and goals in work in place, with a link to Goals. On a phone those rows lead directly to Goals.
- Choose a project for its goal timelines, milestones in work, Needs you, Now and Inbox. Goals, Backlog, Documents, Artifacts and History open below the selected project. The browser puts Needs you first. On a wide screen, Milestones in work and Goals in work sit to the right of Inbox and Now. In the browser, a project in Now opens in place with its stories and runs. On a wide screen the first project with running work opens once and stays open while you read, also after its runs end. Closing it stays in effect on refresh. A refresh keeps an opened row where it is. On a wide screen, a milestone or goal in work expands in the project overview. Its last line opens the full item in Goals. The milestone link in a run takes you to the milestone in the project's overview, or to Goals if the milestone is no longer in work. On a phone, overview links open Goals directly. On both widths Back returns to the place a detail was opened from, such as the overview row of a goal or the work item that named an artifact. Choose a Guardian for its needs and letters, open windows, runs by project and worker accounts. Artifacts opens below its name. Requests and older lines open in Needs you on both screens. An open request shows its link and answer buttons, and the link opens in a new tab. The browser uses Tab to move focus and Enter or Space to activate a focused button. List details open beside the list on a wide screen and have a × button. On a phone, the detail fills the space below the bar. A detail opened from a list keeps the list title in the bar. A milestone and details opened from an overview show their kind. The arrow and browser Back return to the previous detail or page and its scroll position. Focus returns to the opener or the selected page.
- On a phone, swipe the list filters sideways. The active filter comes into view and the strip keeps its horizontal position on refresh. Artifact tags follow the artifact filters in the same strip, and the custom History dates sit below the strip. History row states align at the right edge. Milestone details use the goal timeline's task and closing rows, followed by artifacts and a final **Part of the goal** link. Back from that goal restores the milestone at the same scroll position.
- On a wide screen, **Large view** on an opened file in Artifacts or Documents fills the window with its name, location (the artifact's name or the full folder path) and contents. Double-click the file's row to switch views. The file heading stays in sight while the text scrolls. **Back to the list** and Esc restore the list with the file open at the current reading position. Esc works from inside an HTML file. The preview keeps its open file during a refresh and leaves Large view if the file is removed. At 700 pixels and below, opening a file fills the space below the phone bar.
- The Goals preview shows the goal's milestones in order. On a wide screen, one milestone with parts opens at a time, starting with one in work. A direct link to a task opens its milestone and reads the task's own words. A state and its count can wrap at spaces. Work shows account, Guardian, task and related runs. Only active or ended runs show elapsed time and an expected end. Times use the local 24-hour clock with a date outside today. Browser stories show their title, state, age and first line. Longer stories and runs open in place. On a wide screen a press on an opened story's text leaves it open. The Guardian's stories appear under Windows and its runs appear under Now. Open task details include the number and milestone name, and small requests show their number. Inbox shows the first line, sender, project and waiting time, which a wide screen gives as the age alone. Choose a row to open the letter in Letters. The letter keeps its line breaks and offers **Try again** below the service's message if the text cannot be read. Backlog shows the newest parked item first in every filter and reads the saved words only for the preview, and an account shows its work across Guardians.
- An unchanged reading leaves the page alone until the minute changes. Refresh keeps the selection, preview, focus and scroll while the entry remains available. If an entry is removed, its preview closes with an explanation. A missing project, page or Guardian returns to All work.
- A tab pauses while hidden and waits for its answer before starting the next pause. It uses the smaller of the service's read time and its own elapsed time. The service keeps one dashboard read in a separate worker. Other tabs get 202 and try again after 300 milliseconds. Each tab gets its own reading.
- Partial readings count the work found and flag problems above the widgets when they belong on the work page. A readable Backlog item still opens when another record is damaged. Empty counts for uncertain work say Not known.
- On the service's own address, a tab with no opening code and no kept view key, or with a refused opening code, asks the owner to run the command again. A refused view key most likely means that the service started again: the page says "Legion was probably restarted. Open Dashboard in Legion or run legion dashboard." and keeps the view it has. These messages sit at the top of the dashboard. Ordinary requests have a 15-second limit. Saving a letter waits for the copy to finish. When a read fails, the page marks the last view out of date and says what to do if Legion was restarted. Only Automatic takes a new port at each start. An old tab at the previous port usually gets no answer, and reloading it shows the browser's connection error.

### From another address

Under any address but the service's own, the page shows the sign-in in place of the dashboard: the mark, LEGION, one field that hides what is pasted, Sign in, the error line and a hint. It uses no opening code and ignores the part of the address after `#`.

- A valid token opens the dashboard with "Signed in with <name>" and Sign out at the top.
  - `read` opens the dashboard and its files and reads every retained letter with its files, including letters between Guardians. Under a question with prepared answers it says "This token may only read. Answer in your Guardian's chat or in a channel that takes orders." After an answer it shows that answer and whether the Guardian has read it.
  - `read and answer` also shows the buttons and the same notices as on the service address. Changing the right updates the open page on its next refresh.
- From another address the answer right authorizes prepared answers, giving, putting back and deleting letters, saving letters as artifacts and pinning artifacts. Authorization describes this right on the list and on each token. [Outside requests](service.md#the-local-door) describe the token and origin checks.
- An empty field says "Paste a token first." While the tab still keeps a token, Sign in with an empty field tries that one.
- A 401 from a dashboard request forgets the token, clears what the page shows and holds, drops replies still on their way and shows "This token does not work. Check it or make a new one in Legion." Sign out does the same without a message.
- A 503 with the header `Legion-Token-Store: unavailable` clears the page too and shows "Cannot read or save tokens. Check service folder permissions." The tab keeps the token, so a reload or Sign in with an empty field tries it again.
- A lost connection is not a sign-out, and neither is a 503 without that header, such as one from a tunnel. The page keeps its view and says the read failed. On another device it adds "Legion tries again by itself. If this stays, reload the page." Before the first view has arrived, the sign-in comes back with "Read failed. Try again." and the tab keeps the token.
- While a token is checked, the field and Sign in are disabled. The field is empty after every sign-in, refusal and Sign out.
- The tab keeps the token in `sessionStorage`, in place of the view key. That is the narrowest browser storage that lasts through a reload: one tab, gone when the tab closes. A duplicated tab gets its own copy. The token goes only into the `Authorization` header.
- At every address that is not HTTPS, `localhost` included, the sign-in warns "This page uses HTTP. Open the HTTPS address before pasting a token." and still works.

## Formatted text

The service turns Markdown into parts for headings, lists, tables, links and code. The browser builds these from a fixed list of tags and displays HTML in Markdown as text. It keeps the owner's line breaks. Only `http` and `https` links can be clicked, and they open in a new tab. A picture inside Markdown shows its description.

The renderer colours only listed languages within their individual length limits and leaves the rest plain.

The browser draws fenced `mermaid` blocks and text files ending in `.mmd` or `.mermaid`. **Source** shows the original text and **Diagram** brings back the picture. A wide picture shrinks to 86% of its original width before it scrolls sideways. When drawing fails or takes five seconds, the browser shows the source and “This diagram could not be drawn.”

Legion bundles [Mermaid 11.17.0](https://github.com/mermaid-js/mermaid/tree/mermaid%4011.17.0) under the MIT license. The first diagram uses `POST /dashboard/diagram` to open a one-use box with a separate origin and only `allow-scripts`. The box policy allows only Legion's script and inline styles. It blocks network resources, and the response has an empty `Connection-Allowlist` like an HTML file. Mermaid uses strict security and SVG labels. The renderer locks the default configuration keys and the settings for HTML labels, the HTML sanitizer, the alternate font and wrapping. Diagram syntax can still style the picture. The dashboard accepts a bounded SVG string from its own renderer window for the current request and displays it as an image. It keeps unchanged drawings, the Source or Diagram choice and keyboard focus on refresh. Identical diagrams share the choice on the next redraw.

If the request for a box address fails, the next dashboard refresh tries again. The five seconds for drawing start after the frame loads. A download that never finishes holds up later diagrams. After a drawing exceeds five seconds, the next diagram opens a fresh box. A diagram that computes for a long time can hold up the whole dashboard in a browser that runs the frame and dashboard in the same process.

All code in one file shares a one-second colouring budget. The renderer checks the deadline between tokens. A block still being coloured at the deadline and every later block stay plain. Before colouring, the renderer uses LF line endings and supplies a final line break. Inside a Markdown code example, Pygments colours Markdown syntax and treats inner code as literal text.

| Shown as Markdown | Always plain |
| --- | --- |
| “Your words” of a goal, milestone or task | Titles, descriptions, pause notes and what an item waits for |
| Parked date, full reason, origin, words and artifacts of the selected backlog item | Date and one short line of the reason in the list |
| “Your words,” “Why it was parked” and notes in history | Result, why it was removed and the other saved facts in history |
| An old history note | Rows of the old history tables |
| | The story, Needs you, Inbox, the reason of a run and problems |

Needs you and the story keep their own rules for checking and removing links.

## Files

Documents shows the top-level folders and files under `docs/`. On a wide screen, a folder row names its immediate contents. The preview shows folders first, with file counts, then files with their sizes. One folder per level stays open. The browser uses flat rows with a depth value so a refresh can keep an open file attached. Search matches names and paths, highlights matching files and opens the path to the first match inside the preview. A direct file link opens its path. A top-level document opens as soon as you select its row, including HTML in its sandboxed frame. Phone previews show a flat list of paths relative to the folder. Documents and Artifacts share the file viewer, with colours for Markdown, text, data, web files and media.

On a phone the file choices are rows with thin separators. An opened file fills the detail page under its name. Back restores the file choices and their scroll position. A wide diagram scrolls inside the file detail, with a finger-sized Source and Diagram switch. An HTML frame fits the width of the detail.

The Artifacts page for a project or Guardian shows a single list with All and, when available, Pinned. The project preview links to the work that holds the artifact under **Used by**, including finished work and History. An artifact preview shows its file count, day, description and files with their sizes. A Guardian's page shows the same list and file details, and work titles appear only in a project's artifacts. In the browser, click a tag to search for it. On a wide screen, a file opens below its row, which sticks below the artifact name while reading. Click the row again to close the file. An artifact with folders shows them on a wide screen as the [tree of Documents](#files), and search opens the folder of the first matching file and marks the name. On a phone the list stays flat and the path is the file name. Refreshes rebuild its neighbours around the attached file body, so a playing file or running HTML stays in place. The browser renders text using the parts of [Formatted text](#formatted-text).

- Files ending in `.md` or `.markdown` are shown as Markdown.
- For other text, Pygments uses the file name to choose the language. The limits above decide whether it gets colours. A damaged JSON file still shows. Logs and CSV stay plain.
- Any other file, or one that is too large, shows its name, size and the reason.
- Text previews read UTF-8, or UTF-16 or UTF-32 with its mark at the start. Up to 256 KiB is shown, never a part of a larger file.

The browser fetches a file when the owner opens it. Letters, Artifacts and Documents use the same file kinds, limits and closed boxes. For a letter the service checks its recorded attachment size before reading bytes, then checks the bytes against the closed Post pack. An HTML file from a channel opens in the box with scripting disabled. The file's name determines how it opens. A file link opens the artifact preview with that file selected. A tab reload keeps the artifact or document selected and lists its files. On a wide screen, a top-level document opens directly again, including HTML. For HTML files inside a folder or artifact, and on a phone, choose the file again to run it. Other files reopen on reload. The file worker reads files separately from the dashboard worker. A polling refresh keeps the open file and scroll position, and replaces the contents when a new version is ready. An artifact file's version depends on its size and modification time. A replacement by hand that keeps both is noticed when the file is reopened. A project document's version is its Git object ID. Git LFS pointers display as plain text. If a refresh request fails, the browser keeps what it shows and tries again on the next page reading. The service formats each opened Markdown file without putting it in the cache for dashboard words and reasons. A late reply is dropped if the owner has moved on. A removed artifact closes its preview. A removed file leaves the artifact preview open or returns the document viewer to its folder.

**Pictures, sound and video.** The script fetches the bytes with the view key and gives them to the page as a local copy. Closing or changing the selected file frees the copy. A player starts only when the owner presses play. The largest file is 100 MiB. The browser decides which codecs it can play.

HTML and SVG can each be up to 5 MiB. An authenticated file request gets an address that works once and for 30 seconds. A token's box works while that version of the token can still authorize access. The service drops expired boxes on dashboard readings and file requests. It keeps up to eight local and eight outside boxes in memory and drops the oldest in each group when it needs space. The browser opens HTML in a closed frame and loads SVG as a picture from the isolated address.

| The box | How |
| --- | --- |
| Runs inline scripts in HTML | The HTML frame and answer grant only `allow-scripts` when scripts are enabled. Channel HTML and SVG keep the full sandbox |
| Blocks forms, pop-ups, downloads and top navigation | The sandbox leaves those permissions off |
| Cannot read the dashboard, keys, tokens, cookies, local storage, disk or other files | The sandbox gives the frame an opaque origin |
| Blocks fetch, sockets and external scripts, images, styles, fonts, media and frames | The content security policy allows inline scripts and styles, plus data URLs for images, fonts and media |
| Blocks prerender, connection hints and WebRTC in Chrome and Edge 159 | The HTML response has an empty `Connection-Allowlist` |
| A link in the frame stays on the dashboard's origin | The local policy also limits the path to the box. Under another host name every protected route still checks its credential. A used, late or revoked box address shows "Open the file again." in the frame |

Use **Download** on an open file, including below the message when it cannot be shown. `GET /dashboard/file` with `download=true` uses the same file lookup and read checks, with one 100 MiB limit for downloads. It returns the stored bytes as `application/octet-stream` and an attachment. A document stored as a Git LFS pointer downloads the committed pointer. The button shows Downloading… while the dashboard receives the file, and the download continues when you leave the preview. It times out after 15 seconds without a response or more file bytes. Above the limit the message points to the letter in Inbox, the artifact folder or the committed document in the project repository.

The service reads HTML as UTF-8 or as UTF-16 or UTF-32 with a byte-order mark. It sends UTF-8 and shows a message if it cannot decode the file. A polling refresh keeps a running page in place until its file version changes.

In a browser that ignores `Connection-Allowlist`, a page can still send its own content and the browser's internet address through WebRTC, prerender or connection hints. A prerender request can carry cookies for the site it calls. After a click inside the frame, the page can take keyboard focus and ask for text. It can show what was typed or send it in a browser that ignores the header. A page's history entries can also make Back take extra steps. Use the close button to leave the preview. A link opened in a new tab with the browser's controls is an ordinary page of that site.

The JSON reading omits artifacts.

### Why files work this way

**Text.** The Markdown and colour libraries can write HTML themselves, but then the page would insert foreign HTML beside its key. Parts avoid that.

**The box.** A sandbox alone still lets a clicked link move the frame. On the local address the dashboard policy names the full box URL. Under another host name it uses the browser's own origin with `'self'`. This works with HTTP and HTTPS and uses no proxy headers.

An HTML response with scripts enabled adds a script that sends a fixed message on Esc. The dashboard checks that it came from the window of the open HTML file. The frame can send the same message on its own. Its only effect is to leave Large view.

**The star.** A second key in the same tab would offer no extra protection. The page sends no referrer, so the pin request sets `referrerPolicy: "same-origin"` to send the dashboard's own `Origin` instead of `null`.

## Shared browser styles

Page headings share `pageTitle`. Use `section-heading` for section headings that need the standard gap below them. An in-place row uses `opens`, with a button marked `opens-head` and `aria-expanded`, a label marked `opens-title`, and an optional `opens-body`. An open row has one surface with a 6-pixel gap. On hover the row and its title react together, and the open surface stays even. Page-specific styles have separate blocks in `dashboard.css`.

## Browser checks

The integration checks in `test_dashboard_script.py` use Node to start headless Chrome with a fresh profile. Chrome runs on its normal clock. The runner reads the fixture's `data-result` over Chrome's DevTools pipe and then closes the browser. This gives the checks a completion signal even when Chrome's virtual clock would stall during navigation.

## Comparing browser pictures

Run `tests/python/legion/dashboard_pictures.py` in the repository's test environment with an output directory under `.legion/temp/`. It uses Node and headless Chrome to open the overview, list, file and frame states at 390 × 844 and 1400 × 900. It saves the fixture alongside the PNGs and reports any state the browser could not reach.

Run it again with a different output directory and `--compare <first-directory>` to reuse the fixture and compare the PNGs byte for byte. Use `--page <file>` when capturing a saved `PAGE` template from an earlier checkout.

## README pictures

Run `tests/python/legion/readme_pictures.py` in the same environment, with the `host` extra, to make the `docs/images/dashboard-*.png` pictures again. It serves the real dashboard over an invented shop and takes them with Node and headless Chrome. The texts beside the pictures are in `README.md`.

## Empty and broken

| Case | What the page does |
| --- | --- |
| No runs and no open window | "Nothing is running." The list keeps the projects and Guardians |
| No projects yet | "No projects yet. A project appears when a Guardian has read its whole context or works on it." |
| The service is stopped | The menu and command explain how to start the service. An open browser tab keeps the last view and marks it out of date |
| The journal cannot be read | The current reading's problem stands on top. Today its fix stands there too. Nothing is called [Quiet](#quiet-or-not-known) |
| The whole reading fails | The last view stays with `Read failed.` until a read succeeds. |
| One run is damaged | The problem stands on top with the ID of the run. Nothing is called Quiet |
| Roadmap files are damaged | One line at the project gives the count. The rest is shown |
| A Guardian record needs repair | The Guardian stays in the list with a repair mark. Open its page for the Status guidance |
| A record of a session that could be open, or an open conversation's project path, is damaged | The overview names the Guardian when known. The relevant project and Guardian pages show the problem too. Nothing is called Quiet |
| The Guardian of a run is deleted | Its ID stands in place of the name |

## What stays out

- Starting, stopping, collecting or closing a run. The owner asks a Guardian.
- Typing an answer or marking a question done from the dashboard. The Guardian removes the question from its handoff.
- Sign-ins, workers and versions. They have their own pages.
- Pull requests and checks of a code host, run history and charts.
- The text of a task, the report and the output of a member.
