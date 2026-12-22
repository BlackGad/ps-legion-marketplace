# Console output

Legion shows the same things in several places: the interactive `legion` pages, plain commands, a chat and other programs. This document describes how one engine draws them all, and which forms the output has. It is for people who add or change a page or a command.

**Built** means the code does this. **Not built** is approved design. Except where a part says Built, everything here is not built.

[Commands and answers](commands.md) owns the list of commands, the JSON answer, exit codes and what goes to standard output or standard error. This document owns how things look.

## One view, four forms

A **view** is what there is to show: limits, sessions, Guardians, channels, status. It holds data and says what kind of piece each part is, such as a table or a warning. It knows nothing about colours, borders, keys or the width of the window.

```mermaid
flowchart LR
    S["Service<br/>reads the data"] --> V["View"]
    V --> E["Drawing engine"]
    V --> J["JSON"]
    E --> P["Interactive page"]
    E --> C["Text with colour"]
    E --> T["Text without colour"]
```

| Form | Who reads it | How to get it |
| --- | --- | --- |
| Interactive page | A person who chooses something | `legion` |
| Text with colour | A person who wants one answer | A command in a terminal, such as `legion limits` |
| Text without colour | A chat, a file, a log, a person who prefers it | The same command without a terminal, or with `--no-color` |
| JSON | A program | The same command with `--json` |

The first three are one drawing. An interactive page is that drawing plus a pointer, keys and actions. Text without colour is that drawing with the colours left out: the same words, signs and columns in the same places. So a table that is fixed once is fixed everywhere.

JSON does not come from the drawing. It is the data of the same view, so a value that both show is the same. The drawing may shorten a value or add a mark for the reader, such as the account of this session.

## How a view becomes output

```mermaid
sequenceDiagram
    participant W as Who asks
    participant C as Command or page
    participant S as Service
    participant E as Drawing engine
    W->>C: legion limits
    C->>S: read the limits
    S-->>C: data
    alt with --json
        C-->>W: one JSON answer
    else text
        C->>E: view, width, colour or not
        E-->>C: lines
        C-->>W: lines, then the command ends
    else page inside legion
        C->>E: view, width, colour or not
        E-->>C: lines
        C-->>W: lines, with keys and Back
    end
```

- A service returns data. It never prints and never asks.
- The engine turns a view into lines. It never reads data and never decides what is true.
- The command or page chooses the form and owns the keyboard.

With `--json` the engine is not used at all, so a program does not wait for it.

## The pieces

A view is built from a small set of pieces. A page or command does not draw its own.

| Piece | Used for | Looks like |
| --- | --- | --- |
| Section | The name above a group | `Continue ─────────` |
| List | Things to look through or pick from | Aligned columns without borders |
| Table | Numbers to compare | Borders around each block, as in `legion limits`. Rows that belong together, such as accounts of one subscription, share a block and start with `↳` |
| Facts | A few names with one value each | `Account   codex-a, 88% left` |
| Problem | What is wrong, and one fix | One line each |
| Result | How it ended | One plain last line |
| Action | Something to choose, only on interactive pages | See [Interactive pages](#interactive-pages) |

An empty list says so and names the next step. **Built** for the bordered limits table and for the borderless lists of the other commands, each with its own drawing code.

## Text with and without colour

Colour is on only when all of these are true:

1. The output goes to a terminal.
2. `NO_COLOR` is not set. This is the common variable that many programs follow.
3. `--no-color` is not given. It works on every command and on `legion` itself.

There is no way to force colour into a file. Text that is saved or sent on stays clean.

**Colour is never the only sign.** Each meaning has a word or a mark that remains without it:

| Meaning | With colour | What remains without colour |
| --- | --- | --- |
| Selected row | Highlighted | `❯` in front |
| Creates something | Green | `+` in front |
| Removes something | Red | The word "Remove" or "Delete", in its own group, and a question before it happens |
| Low or empty | Yellow or red | `❗`, or the word "empty" |
| Side action, such as Back or Test | Grey italic | Its own group with an empty row around it |
| Done, failed | Green, red | `✓`, or a line that starts with `Error:` |

Without colour nothing else changes. `legion --no-color` is still fully interactive.

## Width

The engine gets the width and fits the drawing to it. It never cuts a value silently.

| Space | What happens |
| --- | --- |
| Enough | Everything, such as `23 Dec 00:14 [in 2 hrs]` |
| Tight | Each view names what it can shorten, such as only `[in 2 hrs]` |
| Still too narrow | A table becomes one short block per row, with one name and value per line |

```text
🔵 codex-a
   5 hours   88%  [in 4 hrs]
   Week      73%  [in 5 days]
   Paid      12 credits
```

The width comes from the terminal. Without a terminal, the text has its full width, because a file has no edge. `--width <columns>` sets it by hand, for example for a message that is read on a phone.

**Built** for `legion limits`: the full and the tight form.

Some characters take two columns, such as `❗` and many Asian letters. The engine counts columns, not characters, so borders stay straight. **Built** for `legion limits`.

## JSON

`--json` gives a program the data of the view in [the answer](commands.md#the-answer) that every command shares. **Built** for the commands listed there.

- Every command that shows something has `--json`. Ordinary commands that change something print text only. The shell route to the MCP tools always answers in JSON.
- The data is the same as the matching MCP tool returns.
- It holds the values behind the drawing: a full time with its zone instead of `[in 4 hrs]`, and no marks such as `❗`.
- `--no-color` and `--width` have no effect on it.
- The look of the text can change at any time. A program that reads the text instead of JSON breaks sooner or later, and this is not a fault of Legion.

Each interactive page that shows something has a command with the same view:

| Page | Command | |
| --- | --- | --- |
| Limits | `legion limits` | **Built**, with `--json` |
| Status | `legion status` | **Built**, with `--json` |
| Channels | `legion channel list` | **Built**, with `--json`, for the current [channels](channels.md). Topics and their purposes are not built |
| Sessions | `legion session list` | Not built |
| Guardians | `legion guardian list` | Not built |
| Mail | `legion mail list` | Not built |

A page that only asks something, such as pairing a channel, has no such command and no JSON.

## Interactive pages

An interactive page needs a person at a terminal. Without one, `legion` does not wait for a key that will never come. It stops with an error that names the command to use instead.

| Page | Shows | Keys and actions |
| --- | --- | --- |
| Start | New session, selected at first. The latest sessions from any folder: short ID, Guardian, title, account, last used. Then Guardians, Channels, Mail with the number of unfinished letters, Limits, Status | Enter continues the session on its own account with its conversation. `r` rename, `p` pin, `x` delete. A separate row continues a session on another account |
| New session | First the Guardian, then the account | A Guardian can be created here. Without an account, the page shows the command that adds one |
| Guardians | Name and duties | Enter opens, `r` rename, `x` remove |
| One Guardian | Name, character, notes, remove. Then its duties | Enter changes. On a duty also `r` and `x` |
| Channels | Each channel with its topics and what they are used for | Connect a bot or an own program, in the same way |
| One channel | Its topics, its settings, the state of its key, messages that failed, and the abilities of an own program | Add, rename and remove topics, check, test, change the key |
| One topic | What it is used for first, then its name and the settings of that purpose | See [what a topic is for](post.md#what-a-topic-is-for) |
| Mail | Every unfinished letter: address, sender, age and the session that has it. A mark when its folder or Guardian is gone | Give it to a Guardian, or remove it. See [one worker per letter](post.md#one-worker-per-letter) |

- The start page shows eight sessions, pinned ones first, and a row that shows all.
- A repository is entered as an absolute folder. Tab completes it, and it must exist. The page shows the [repository it belongs to](guardians.md#which-repository-a-path-belongs-to) before it saves. There is no list of repositories and no search for them.
- Rights grow only here. A command can prepare a purpose or remove a whole topic, channel or right, but it never asks and opens no page.

Pages follow the same rules everywhere:

- Actions stand in the section of the thing they act on.
- Side actions form their own group, with an empty row around it. Back or Exit stands alone at the end.
- Actions that remove something form their own group.
- A question before a removal or a right names the exact thing, with its full Guardian, repository and topic.
- Esc goes one step back. On the first page it asks "Leave Legion?": Enter leaves, Esc stays. Choosing Exit leaves at once.
- The keys that work on the selected row are always visible at the bottom, also when the list scrolls.
- A long list shows the newest entries and one row that opens the rest. The command prints all of them.
- Pages use their own screen, so the terminal looks as before when `legion` ends.

## In a chat

A chat has no menus and no colours. The Guardian runs the command without a terminal and puts its text into a code block, or reads the JSON when it needs the values for a decision. For a phone it asks for a narrow width. The owner answers in words, such as a name from the list.

The Guardian does not redraw a table by hand. A copy of the drawing cannot contain a wrong number.

## What must stay true

- A value that several forms show is the same in all of them.
- Only the engine draws. No service, command or page builds its own borders, columns or colour codes.
- Text that comes from outside, such as a person's name in a channel or the title of a session, is shown as text. The engine reads no markup in it and removes control characters, so such a text cannot recolour or clear the terminal or fake a line.
- No form contains a token or the full [call ID](guardians.md#the-session-id) of a session. A new key is shown once on its page, and there is no command or JSON that shows it again.
- Output that is not for a terminal never contains colour codes.

## Libraries

Legion uses Rich to draw and measure, and Questionary for keys and typing. Both are hidden behind the engine and the interactive pages, so the rest of the code does not depend on them. Plain text and pages then share one drawing, and a change of library stays in one place.

## Adding a view

1. Return the data from the service as a named model.
2. Describe the view with the existing pieces. Name what may be shortened when space is tight.
3. Add the command with `--json`, and the page if a person needs to choose something there.
4. Check it wide, tight and very narrow, with and without colour, and as JSON.

A new kind of piece needs a second view that uses it. Until then, use an existing one.
