# Console output

Legion shows the same things in several places: the interactive `legion` pages, plain commands, a chat and other programs. This document describes how one engine draws them all, and which forms the output has. It is for people who add or change a page or a command.

**Built** means the code does this. **Not built** is approved design. Except where a part says Built, everything here is not built.

[Commands and answers](commands.md) owns the list of commands, the JSON answer, exit codes and what goes to standard output or standard error. This document owns how a view is drawn. [Visual identity](visual-identity.md) owns the approved colours, shapes and marks. Where a part marked Built here looks different, it describes the current look.

## One report, several forms

A report reads typed data and makes a view from it. A view holds pieces such as tables and warnings, with roles such as account or danger. The renderer supplies colours, borders and terminal widths. A page supplies selection and keys.

```mermaid
flowchart LR
    R["Report reads data"] --> D["Typed data"]
    D --> J["JSON answer"]
    D --> V["Report makes a view"]
    V --> T["Terminal renderer + style"]
    T --> C["Command text"]
    T --> P["Interactive page"]
    V --> H["HTML page"]
    P -->|Refresh Status or timer on Dashboard| R
```

| Form | Who reads it | How to get it |
| --- | --- | --- |
| Interactive page | A person who chooses something | `legion` |
| Text with colour | A person who wants one answer | A command in a terminal, such as `legion limits` |
| Text without colour | A chat, a file, a log, a person who prefers it | The same command without a terminal, or with `--no-color` |
| JSON | A program | The same command with `--json` |
| HTML | A person in a browser | `legion dashboard --html` for one file or `legion dashboard` for the [live page](dashboard.md#in-a-browser) |

The first three share one view. An interactive page adds a pointer, keys and actions. A tool label identifies its account when the terminal uses no colour or the tool has no usable colour for it. In a table with a Tool column, that column identifies the account.

JSON does not come from the drawing. It is the data of the same view, so a value that both show is the same. The drawing may shorten a value or add a mark for the reader, such as the account of this session.

**Built** in colour and plain text for status, limits, account, Guardian and session lists, and the goals and backlog reads. The [dashboard](dashboard.md) has colour, plain text, JSON and HTML. JSON uses the reports and rows directly.

## How a view becomes output

- A report in `reports/` reads the service, returns typed data and diagnostics, and builds a view from that data. It turns expected failures into a report error. The view calculates ages from exact timestamps.
- `cli/_report_output.py` sends data to JSON or gives the view and diagnostics to the terminal renderer. Start uses the same reports for Status, Limits, Dashboard and Guardians. Dashboard shares its widgets across the live page, printed text and saved HTML. Start reads the Status and Inbox counts in the background. Limits loads in the background. Guardians reads again after each action.
- `console/_renderer.py` measures and draws the view. `console/_style.py` holds the roles, colours, marks and borders, including the 16-colour palette. `console/_page.py` adds actions and key handling.
- A cell can carry parts with their own roles and lines below its first line. A run's intention fits on one line in a widget and ends with an ellipsis when it is too long. Its full text wraps in the details. A tool's account cell carries colour values from its descriptor. The renderer measures the visible parts in terminal columns. A page tracks the chosen item by its ID and adds details as its background reads finish.

**Built.** The saved HTML page is the drawing of the terminal with its colours. It is 100 columns wide unless `--width` is given, and `--no-color` takes the colours away.

**Built.** The live browser dashboard draws its own layout using the report's data and work labels. Saved HTML uses the terminal drawing.

### When data changes

**Built.** Status reads its report in the background when it opens, when the owner presses F5 or chooses Refresh, and after returning from an issue action. A successful read replaces the view and actions together. The page keeps the pointer by row ID and scrolls as needed to keep it visible. If an issue can no longer be chosen, the pointer uses its former place among the issues or goes to Back. After a failed opening read, the first success moves the pointer from Back to the first issue when there is one. Enter uses the action on screen.

A home repair notice appears on Start the first time it is drawn. Status shows a retired setting that is still present while keeping the rest of the settings report available. **Check again** retries that repair. Start and Status show one **Repair** row when local checks find changes that need install approval. Enter leaves the page and runs the install plan so command replacement can finish. [Checks and repairs](self-repair.md#what-the-owner-sees)

On Start, Repair appears under **Legion views**. Up from **New session** still selects **Exit** after the Status read completes.

The keys keep working while Status shows `Loading…` in muted text. Repeated refreshes during a read use that same read. Returning from an issue action keeps the last good view and starts a fresh read right away. A failure keeps that view and shows `Read failed.` until the next success. A retry adds `Loading…` on the same line. An earlier read can finish after its page has closed. Its result only belongs to that visit.

**Built.** Channels, one channel and one topic read their data again every two seconds and keep the pointer on its row. When a reading fails, the last view stays with `Read failed.` until the next success.

**Built.** The [dashboard](dashboard.md#staying-fresh) uses the same reload engine.

## The pieces

A view is built from a small set of pieces. A page or command does not draw its own.

| Piece | Used for | Looks like | State |
| --- | --- | --- | --- |
| Section | The name above a group | `Accounts ────────` | **Built** |
| List | Things to look through or pick from | Aligned columns without borders | **Built** |
| Lines | Text such as guidance or the roadmap | Plain lines that can wrap | **Built** |
| Table | Numbers to compare | Borders around each block, as in `legion limits`. Rows that belong together, such as accounts of one subscription, share a block and start with `↳` | **Built** |
| Box | A widget with rows and an optional count | Rounded border with a title and a mark on the right. Timeline rows share a strip when they fit. Descriptions in a widget can wrap to a set number of lines and end with an ellipsis. | **Built** |
| Facts | A few names with one value each | `Repository   Shared` | **Built** |
| Problem | What is wrong, and one fix | The problem followed by a `Fix:` line | **Built** |
| Result | How it ended | One plain last line | **Not built** |

An empty list says so. When a view already gives a next step, the empty lists leave the instructions there. A read problem can hide items, so the command may show the problem without claiming the list is empty. Pages show a blank line below headings followed by rows. The engine also leaves a blank line before facts that follow another piece and between consecutive problems.

## Text with and without colour

Colour is on only when all of these are true:

1. The output goes to a terminal that supports colour.
2. `NO_COLOR` is not set. This is the common variable that many programs follow.
3. `--no-color` is not given. It works on every command and on `legion` itself.

**Built** for status, limits, the account, Guardian and session lists, and the goals and backlog reads. Each tool supplies its account colour. Put `--no-color` before the command or after the verb that draws the view, as in `legion account list --no-color`.

There is no way to force colour into a file.

**Colour is never the only sign.** Each meaning has a word or a mark that remains without it:

| Meaning | With colour | What remains without colour |
| --- | --- | --- |
| Selected row | Highlighted | `❯` in front |
| Creates something | Light blue | `+` in front |
| Removes something | Red | The word "Delete", in its own group, and a question before it happens |
| Low or empty | Sand or red | `!` and the percentage left |
| Side action, such as Back or Test | Grey italic | Its own group with an empty row around it |
| Done, failed | Green, red | `✓`, or a line that starts with `Error:` |

`legion --no-color` is still fully interactive.

## Width

The engine gets the width and fits the drawing to it. It never cuts a value silently.

| Space | What happens |
| --- | --- |
| Enough | Quota bar and percentage with an aligned countdown and local reset below |
| Tight | Limits drops the local reset first and then the bar |
| Still too narrow | A table or list with columns becomes one short block per row. Long fields wrap |

```text
Codex codex-a
   5 hours  88%
            in  4 hrs
   Week     73%
            in  5 days
   Paid     12 credits
```

When the session columns do not fit on a page, each choice shows the short ID, shortened title and last activity on one line. A choice with several lines highlights all of them.

The width comes from the terminal. Set it by hand with `--width <columns>` after the verb, for example `legion status --width 40` for a message that is read on a phone. Heading rules extend to that width. Redirected output uses its full width by default, with rules ending at the widest line of the view.

**Built** for the default limits table in full, tight and stacked form. In a stacked block, each countdown stays below its own window and bars appear where they fit. A message about a row group appears without a column name. A message on a row of its own starts at the left edge, as with the limits block's account-wide restriction.

**Built** in all three forms. Each subscription gets one set of quota values. The tool sign, name and level when available head each block. Every account appears below the heading with a kind sign and word. In the stacked form the accounts follow the quotas. A subscription or standalone account without a reading shows only `unknown` in the quota fields. When a row shows `unknown`, a line below the table points to `legion limits --details`. That list shows each account's reason even when its subscription has a current reading.

**Built** for status, detailed limits, the account, Guardian and session lists, and the goals and backlog reads. Wide lists align their columns. Narrow lists put the first field on its own line and label the fields below it. When a value moves below its label, it is indented by three columns where space permits. The roadmap keeps its indentation, and long titles and diagnostics wrap. The engine measures terminal columns, including two-column characters such as `界`. Status displays the default Legion folder as `~/.legion` and shows the path for an alternate home. JSON keeps the original path.

The session list shows the last part of each folder path. When the full columns are too wide, it tries shorter titles marked with an ellipsis. If the compact columns still do not fit, the stacked rows show the full titles. When read problems hide every row, the text shows the diagnostics alone.

Start and All sessions show the first read warning above the list. If there are more, a single summary gives their count and the session list command for the selected home. That command shows every warning.

**Built** on the worker row in Status. A worker with an older release or a missing operating-system record gets `legion remote deploy <worker>` as the fix. Status reads the version written by deploy without connecting. It compares plain major.minor.patch versions. A missing version shows Unknown.

## JSON

`--json` gives a program the data of the view in [the answer](commands.md#the-answer) that every command shares. **Built** for the commands listed there.

- Every command that shows something has `--json`. Ordinary commands that change something print text only. The shell route to the MCP tools always answers in JSON.
- The data is the same as the matching MCP tool returns.
- It holds the values behind the drawing, including the exact reset time and its zone. Drawing marks such as `!` are only in text.
- `--no-color` and `--width` have no effect on it.
- The look of the text can change at any time. A program that reads the text instead of JSON breaks sooner or later, and this is not a fault of Legion.

Each interactive page that shows something has a command with the same view:

| Page | Command | |
| --- | --- | --- |
| Limits | `legion limits` | **Built**, with `--json` |
| Status | `legion status` | **Built**, with Legion, accounts, channels, the container engine, workers and typed issues in `--json` |
| Sessions | `legion session list` | **Built**, with `--json` |
| Guardians | `legion guardian list` | **Built**, with `--json` |
| Inbox | `legion inbox list` | **Built**, with letters needing the owner and their reasons in `--json` |
| Dashboard | `legion dashboard` | **Built**, with `--json` and [more forms](dashboard.md#forms) |

The session list includes conversations started in open chats. Their account is blank. Select the session in bare `legion` to continue it on a chosen account.

The session list shows short ID, Guardian name, title, account, folder and last activity, with pinned sessions first and each group ordered by most recent activity. When the Guardian name is unavailable, the ID stands in. Text shows the age, such as “active 20 min ago” or “active yesterday”. JSON gives the Guardian ID and name, full folder path, full title and exact timestamp. The Guardian list shows each Guardian's ID, name, up to three duties on separate lines, a count of any further duties, and newest session activity. Long duties end after a whole word when one fits. If the first word is too long, the list shows the start of it. JSON includes every full duty. A Guardian with a broken record keeps its row and a repair hint.

A page that only asks something, such as pairing a channel, has no such command and no JSON.

### Problems and their fixes

**Built.** The data of `legion status` has one list, `issues`. The page, the text and JSON all read it.

```json
{
  "code": "account.signed_out",
  "item": "claude-b",
  "message": "claude-b is signed out",
  "fix": {"command": "...", "needs_person": true}
}
```

| Kind of problem | Example | Enter on the page |
| --- | --- | --- |
| Legion can fix it | A worker has an older version | Shows what will change, asks once and does it |
| Legion can fix it | The installed command is missing from saved PATH on Windows, or the settings file is damaged | Enter on **Repair** leaves the page and opens the install plan |
| Legion can fix it | A retired setting is still present | Retries the home repair and reads Status again |
| Only a person can finish it | An account is signed out, or a file needs the owner's attention | Opens the sign-in of the tool, or shows the file and what is wrong in it |
| Only a person can finish it | A channel has a connection problem | Opens that channel's page |
| Only a person can finish it | A Guardian needs a duty | Asks for the duty and uses the name from the Guardian's profile |
| Only a person can finish it | The container engine is unavailable | Shows the reason or repair for that engine check |
| Unknown | A check failed with an unexpected error | Shows the error and checks again |

- The **Repair** row groups issues whose fix is `legion install`. Other issues appear beside their items. Use the session list for conversation activity. [Checks and repairs](self-repair.md)
- Legion reports only what a check finds. It does not guess the reason of an unknown error, so this problem has no `fix`.
- `code` keeps its meaning, so a program can rely on it. The words of `message` can change.
- The text form prints the command or repair instructions below the item when available.

## Interactive pages

An interactive page needs terminal input and output. Without them, use `legion --guardian <id> --account <id>` in any folder or `legion --session <short id>` to continue. Add `--account <id>` to choose the account. **Built.**

| Page | Shows | Keys and actions |
| --- | --- | --- |
| Start | **Built.** The Legion header, New session, Continue on another account one empty line below New session when sessions exist, recent sessions from any folder, and links to Guardians, Channels, Limits, Status, Dashboard, Inbox, Authorization and Options. Guardian names and any problem count appear after background reads. Returning keeps the previous values and any reads still in progress. Limits reads quota when opened. Inbox shows the number of letters that need the owner. Channels shows how many are connected and how many failures need the owner | Enter on a session opens its most recent conversation. Session rows offer `A` Continue on another account, `R` Rename, `P` Pin or Unpin, and `X` Delete |
| All sessions | **Built.** Every session, with the same columns and order as Start. **Not built.** [Pinned sessions as a group](visual-identity.md#sessions) | The same session actions as Start. Back or Esc returns to Start |
| Continue on another account | **Built.** Every session, newest first, with the same columns as All sessions. [The pages](visual-identity.md#sessions) | Enter (Choose account) or `A` on a session opens the account picker. Back or Esc returns to the Continue on another account entry on Start |
| Account picker | **Built.** The session and the eligible accounts, with earlier accounts first. Quota appears as it is read | Enter continues the same session on that account. Back or Esc returns to the selected session row |
| New session | First the Guardian, then the account when a choice is needed | **Built.** A Guardian can be created here. Without any accounts, the page shows the command that adds one. The command stays in the terminal after the page closes |
| Guardians | **Built.** Names, duties and newest session activity from the Guardian report | Enter opens the selected Guardian or asks for its duty if its identity record is missing. `R` renames it and `X` asks to delete it. **+ New Guardian** asks the same identity questions as New session and returns to the list |
| Limits | **Built.** The quota table, with a fixed title while loading and scrolling | Up and Down scroll. Enter or Esc goes back, including while the page is loading |
| Status | **Built.** [Legion system health](visual-identity.md#status) includes accounts, channel connections, the local container engine and workers | F5 or Refresh reads again. Enter on an item with a problem [opens its fix](#problems-and-their-fixes) |
| Dashboard | **Built.** [What is being worked on](dashboard.md), by Guardian or by project, with live updates | Arrows move through the list, widgets and rows. Left and Right also move along a goal timeline. Enter opens an entry or its details. In details with work item rows, Up and Down move between rows, Enter opens the selected item in the same panel, and Page Up and Page Down scroll. Esc goes back through the details, from Goals or Backlog to its project, or to All work |
| One Guardian | **Built.** Name and previews of character and notes, full duties, then Actions. A damaged Guardian shows the file problem and the fix below it | Enter changes the name or opens the [text page](#the-text-page). `R` also edits a duty. `X` asks to delete a duty. On the only duty it says that a Guardian needs at least one. **+ Add a duty** opens an empty editor. Actions includes **Delete this Guardian** |
| Channels | **Built** for own programs and [installed skills](post.md#a-channel-from-a-skill). Each channel shows its topics, their purpose and what needs the owner | Open a channel or a topic. Connect a channel. [The pages](visual-identity.md#connecting-a-channel) |
| One channel | **Built.** Its ID and name, its topics, [its menu](post.md#the-menu) when it has one, its state, messages and changes that failed, and the full list of its [capabilities](post.md#capabilities) | Change its name, add a topic, add or open a menu item, switch the mode when the channel has both, send a test message to one place, edit a skill channel's [Options](post.md#changing-a-skill-channels-options), change the key of an own program, delete it |
| One menu item | **Built.** Its command, description, action and, for Message, the prepared text | Enter changes one of them. The text opens on [the text page](#the-text-page). [The page](visual-identity.md#connecting-a-channel) |
| One topic | **Built.** Its name first, then what it is used for and the settings of that purpose | See [what a topic is for](post.md#what-a-topic-is-for) |
| Inbox | **Built.** The [letters that need the owner](post.md#letters-that-need-the-owner) first, each with the reason. Show all adds the other new and taken letters, with who took them. Finished letters lists the [time they are kept](post.md#looking-back), filtered by days, Guardian and repository | Give it to a Guardian, put it back or delete it. Delete all finished letters. [The pages](visual-identity.md#inbox). See [the life of a letter](post.md#the-life-of-a-letter) |
| Authorization | **Built.** Start shows the token count after Inbox. The list and token details refresh while open. The new token page shows the current right and clears the token text on first sign-in or when the page closes | Enter opens a token or New token. Read is fixed, and answer can be switched. Copy the token uses the computer’s clipboard command when available. The token also appears on its own unindented line for manual selection. Changing or revoking a token requires `yes`. Esc goes back |
| Options | **Built.** The [options of each tool](tool-roles.md#options), grouped by role, [how long finished letters are kept](post.md#looking-back), and the [service port](service.md#the-local-door). The option help lines share one starting column. The Port row shows the saved choice. [The page](visual-identity.md#options) | Enter changes the value. For Port, enter a number from 1024 to 65535 that browsers allow, or leave it empty for Automatic. Saving restarts the service through its login entry and shows the result. Esc goes back |

- **Built.** Start shows up to five sessions, pinned ones first. Earlier accounts appear under the session row. Show all opens the full list. A narrow terminal shortens the title.
- **Built** for channel topics. A repository is entered as an absolute folder. Tab completes it, and it must exist. The page shows the [repository it belongs to](guardians.md#which-repository-a-path-belongs-to) before it saves. The page offers no repositories to choose from. Legion keeps a [list of the projects](dashboard.md#the-list-of-projects) that Guardians have read, for the dashboard. It does not search the disk.
- Plain reporting commands open no page and ask no questions. [Post](post.md#connecting-a-channel) says what channel commands may change.

```mermaid
flowchart LR
    Start --> New[New session]
    Start --> Switch[Continue on another account]
    Switch -->|Back| Start
    Start --> All[All sessions]
    Start --> Reports["Limits, Status, Dashboard, Inbox"]
    Start --> Options
    Start --> Guardians
    Guardians -->|Enter| Guardian[One Guardian]
    Guardian -->|Back| Guardians
    Guardians -->|Back| Start
    Guardians -->|+ New Guardian| Identity[Name, duty and optional persona]
    Identity --> Guardians
    Guardians & Guardian --> RenameGuardian[Rename Guardian]
    Guardians & Guardian --> DeleteGuardian[Confirm Guardian deletion]
    DeleteGuardian -->|Confirmed| Guardians
    Guardian --> Text[Edit character, notes or duty]
    Text -->|Save or Discard| Guardian
    Guardian --> DeleteDuty[Confirm duty deletion]
    DeleteDuty --> Guardian
    Start & All --> Rename[Rename session]
    Start & All --> Delete[Delete confirmation]
    Start & All -->|A| Account[Choose another account]
    Switch -->|Choose account| Account
    Account -->|Back to session list| Switch
    Start & All -->|Saved account unavailable| Account
```

Pages follow the same rules everywhere:

- What acts on the whole thing of a page stands in [the section Actions](visual-identity.md#actions), the last one of the page.
- An action that adds a row stands with its list.
- Side actions form their own group, with an empty row around it. **Built.** Back or Exit stands alone at the end.
- Every deletion, a new key and the right to give orders ask in one [danger box](visual-identity.md#the-danger-box). A request to give orders names the full Guardian, repository and topic. **Built** for sessions, Guardians, duties, channels and orders. The box names what will be deleted and asks for `yes`. It accepts either case and spaces around the word. Any other answer clears the field and keeps the box open. After deletion the pointer moves to the next row, or the previous one if the deleted row was last.
- **Built.** Esc goes one step back. On the first page it asks "Leave Legion?": Enter leaves, Esc stays. Choosing Exit leaves at once.
- **Built.** The keys stay at the bottom when the list scrolls, with a rule above when there is room. Each page declares its actions in order. The selected action supplies the Enter caption and any row shortcuts. Letter shortcuts display in capitals and accept either case. The brackets and keys are grey. Only the caption for a destructive action is red.
- A long list shows the newest entries and one row that opens the rest. The command prints all of them.
- **Built.** Pages use their own screen, so any final message appears in the original terminal after the page closes.

**Built.** On the dashboard's All work page, Enter on a limits box paints it over the finished board in its own column. The board keeps its layout and colours outside that rectangle. The key line shows Close. Enter or Esc closes the box and keeps the pointer there. An arrow closes it and moves the pointer. A refresh keeps the box open for the same subscription and closes it when the subscription disappears. Enter on the Limits heading opens the full details for all subscriptions.

**Built** for Start and New session. Up and Down move the pointer, Enter chooses the highlighted row and Ctrl+C cancels the launch. The list scrolls to keep the pointer visible under the heading and question. An explicit Guardian fills the Guardian choice. Launch opens the selected folder without project setup. The takeover brief reports repository facts and project file problems from a subfolder. An explicit or sole eligible account fills the account choice. When an account list marks the last used account, the pointer starts there. Leaving the start page before making a choice leaves the configuration and session records as they were. Legion closes the page, prints launch notices and opens the tool in the same terminal. It ends when the tool exits.

Post draws the skill's pairing steps. It masks a secret while typing and asks the owner to confirm the writer and place.

### The text page

**Built** for character, notes and duties. The page shows a title and explains the field. A duty is [one line](guardians.md#who-owns-what) of up to 120 characters. New lines and tabs become spaces on save.

| Key | What it does |
| --- | --- |
| Enter | Begins a new line |
| Esc | Finishes. After a change, the save question and the choices Save, Discard and Continue editing appear below the text, with Save chosen. Without a change it goes back at once |

When there is a limit, the editor shows the character count. Save above the limit explains how much text fits and returns to the edit.

If the text changed elsewhere, the draft and all three choices stay on screen. The message says whether the next Save will replace newer text or add the draft as a duty.

## In a chat

A chat has no menus and no colours. The Guardian runs the command without a terminal and puts its text into a code block, or reads the JSON when it needs the values for a decision. For a phone it asks for a narrow width. The owner answers in words, such as a name from the list.

The Guardian does not redraw a table by hand. A copy of the drawing cannot contain a wrong number.

## What must stay true

- Text that comes from outside, such as a person's name in a channel or the title of a session, is shown as text. The engine replaces line breaks and tabs within a value with spaces and strips other control characters. It reads no markup in a value. **Built** for the commands that use the engine.
- No view contains a token or the [call ID](guardians.md#the-session-id) of a session. A new key is shown once on its page, and there is no command or JSON that shows it again.

## Libraries

**Built.** The engine uses Rich to measure terminal columns, format colour and wrap lines. The rest of Legion uses the engine's view pieces and renderer.

**Built.** Interactive pages use prompt_toolkit for keys, text entry and the alternate screen. The shared renderer draws the page content.

When a page or text editor closes normally, it passes keys already read to the next page. This includes a quick second Escape still held by the input parser. A page interrupted by Ctrl-C or closed by an error discards its buffered keys.

## Adding a view

1. Return typed data from the service. Add a report with `read()` and `view(reading)` in `reports/`.
2. Build the view from the existing pieces. Give values semantic roles and provide shorter text where it helps.
3. Give the report to the command's shared output and reference it from any page that shows it. Add page actions alongside the other actions in that page.
4. Check wide, narrow, colour, plain text and JSON output.

Change the roles' appearance in `console/_style.py`. Add a new kind of piece when two views need it.
