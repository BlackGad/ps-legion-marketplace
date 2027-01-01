# Visual identity

How Legion looks: in the terminal, in diagrams and in the README. It is for people who design a page, a command's output or a picture.

**Built** means the code does this. **Not built** is approved design, unless a part says **proposed**. Except where a part says Built, everything here is not built.

[Console output](console.md) owns how a view is drawn, its width and its keys. This document owns colours, shapes and marks, and the look and placement of the dashboard pages.

![The start page of Legion in its dark look: an amber diamond, the name in cyan with a double line, a list of sessions with an amber pointer, and the keys below.](../images/identity-start.svg)

## The idea

Legion is one team that works for its owner. The owner gives direction, a Guardian keeps the work moving, members do the work, and a separate member reviews it.

So Legion looks like a precise command system: quiet when nothing needs attention, clear about what runs, and easy to notice when the owner has to decide.

The order comes from Overlord. The thin lit lines, plain shapes and dark space come from TRON. Both are influences only. Legion uses no characters, costumes, scenery or marks from them.

**Why:** the same look has to work in a terminal, a small diagram and a large picture. A few lines and shapes can do that. A character cannot.

## The mark

The mark is an amber diamond above two cyan bars. The diamond is the owner, the bars are the team. **Built** as [artwork](../images/banner.svg) and as a terminal header.

| Place | What to use |
| --- | --- |
| README, a wide header | The mark with the name |
| An icon | The mark alone |
| The first page in a terminal | `◆ L E G I O N ═══════` |
| A narrow terminal | `◆ LEGION` |

Legion has one mark. A tool may supply a simple drawing of our own for its subscriptions. Only Legion-drawn tool icons ship with the plugin.

## Colours

**Built** in the terminal with the colours for dark. A colour says what something is or how much attention it needs. Each kind of name has a colour of its own, the same on every page. Titles of work and topics are ordinary bright text, so they stand out.

| Role | On dark | On light | Used for |
| --- | --- | --- | --- |
| Name | `#00FAFE` | `#007E87` | The name in the header and its double line |
| Legion | `#00CADD` | `#006B73` | Titles of sections, arrows, work that runs, a command to run |
| Text | `#E4EAF2` | `#1B2733` | Titles of work, topics, and the time left |
| Muted | `#8C9BAE` | `#5A6877` | Keys, side actions, explanations, less important facts |
| Line | `#3B4D63` | `#B9C6D2` | Lines, borders, and the empty part of a bar |
| Column | `#5FA8B8` | `#36656F` | Column names |
| Guardian | `#E29CD2` | `#8A2F78` | Guardians |
| Channel | `#B8D86B` | `#4F6B0E` | Channels |
| ID | `#6FA8DC` | `#2B5F94` | Short IDs and repositories |
| Action | `#8EC5FF` | `#1F5FA8` | What a person can choose, and the word beside a key |
| Claude | `#E8825A` | `#A5421A` | Accounts of Claude |
| Codex | `#5B8DEF` | `#2450C8` | Accounts of Codex |
| Copilot | `#CFD6DE` | `#4A5560` | Accounts of Copilot |
| Owner | `#F5A524` | `#875000` | The current choice, a question to the owner, a right only the owner gives |
| Review | `#A79BFF` | `#5145A6` | Work that fresh eyes check |
| Success | `#58C98B` | `#1B6E42` | Something works or finished well, enough left, recent activity |
| Warning | `#A89878` | `#7A5C00` | A warning, including work past its estimate and a limit below 25% |
| Error | `#F06474` | `#B3263A` | A failure, nothing left, an action that destroys something |
| Background | `#080D18` | `#FFFFFF` | Pictures and web pages |
| Surface | `#142334` | `#E3EBF2` | The row of the current choice, a panel in a picture |
| Goal | `#E8EEF6` | – | The icon or sign of a goal |
| Milestone | `#B79CF2` | – | The icon or sign of a milestone |
| Task | `#6FB7E8` | – | The icon or sign of a task |
| Backlog item | `#D0A878` | – | The icon or sign of a backlog item |
| Heading | `#A9B6C6` | – | Titles of sections on the dashboard, a state at the right of a row |
| Reading text | `#D3DBE5` | – | Longer text in a preview |
| Quiet | `#6E7F93` | – | Unselected titles of removed work, counts, small values, the line when nothing needs you |
| Frame | `#24364B` | – | Boxes and dividing lines in the browser, the part of a progress line that is to come |
| Row line | `#182638` | – | The line between two rows in the browser |
| Done step | `#4F9C78`, its line `#3B7A5E` | – | A finished step on a progress line. Calmer than Success |
| Step to come | `#4E5F73` | – | The outline of an empty dot, the small dot of a planned task |
| Needs you | `#1F1A10`, its frame Owner at 33%, its lines Owner at 17% | – | The only tinted area. In a terminal only its frame, in `#B07A1E` |

The Goal, Milestone, Task and Backlog item colours are **built** in the browser and terminal. The browser uses Heading through Needs you, and the terminal uses the Heading and Needs you frame colours. A `–` means that no colour for light is decided.

Each tool brings its own colour with its other settings.

**The four kinds stand close to older colours:** Milestone to Review, Task to ID, Goal to Text. So the colour of a kind appears only on its icon or sign, and never on a title. Violet on `⬡` or the eye is a check. The shape or the word tells them apart.

- A role is not a result. Cyan does not mean that work succeeded, and violet does not mean that a review passed. The words say what happened.
- Success, warning and error show real results and conditions. They are not decoration.
- Text stays easy to read on its background, less important facts too.

**Colour is not the only sign.** A word or a mark carries the same meaning, so a page without colour keeps its meaning. See [text with and without colour](console.md#text-with-and-without-colour).

### In a terminal

The console keeps the background and the ordinary text colour of the terminal. The other roles use the colours for dark. Legion cannot tell in every terminal which background it has, and these colours are hard to read on a light one. `--no-color` helps there.

The row of the current choice sets its background, and the colour of text that has none of its own.

A terminal with 16 colours shows the nearest ones. For the four kinds they are not decided, and the sign carries the kind there:

| Role | 16 colours |
| --- | --- |
| Muted, Line, Column | Bright black, which is a grey |
| Name, Legion | Bright cyan |
| Guardian | Magenta |
| Channel | Green |
| Copilot | White |
| ID, Action, Codex | Bright blue |
| Claude | Red |
| Owner | Bright yellow |
| Review | Bright magenta |
| Success, Warning, Error | Bright green, yellow, bright red |
| Surface | None. The `❯` marks the row |

## Lines and shapes

Straight lines, right angles and free space. Lines are thin.

| Shape | Meaning | In a terminal |
| --- | --- | --- |
| Diamond | The owner, and a right only the owner gives | `◆` |
| Square | A member, or a piece of work | `■` |
| Hexagon outline | Work that fresh eyes check | `⬡` |
| Stacked outlines | A handoff or another saved record | `≡` |
| Line with squares | A path of work and its steps | Only in diagrams |
| Arrow | Which way messages go | `⇄` `→` `←` |
| Dot | An account, in the colour of its tool | `●` |
| Mark of a state | Where a step or a goal stands. **Built** in Goals and the overviews | [One set for each place](#marks-of-a-state) |
| Signs of the four kinds | Goal, milestone, task, backlog item. **Built** as [icons](#kinds-and-icons) in browser History and as signs in terminal History. The backlog sign appears in both Backlog views. | `◎` `⚑` `☑` `▤` |
| Star | A pinned artifact | `★` |
| Row of small bars | How much is left | `▰▰▰▰▰▰▰▱▱▱` |
| Double line | Belongs to the header only | `═══` |
| Single line | Separates groups | `───` |
| Quiet frame | One area of the dashboard, with its title in the line | `╭─ Now ─╮` |

- A shape stands beside its name, not in place of it.
- A line connects things that really are connected. A step on a path is a real step.
- The shapes need a font that has them, such as Cascadia Mono. Legion cannot tell which font a terminal uses.

Rounded corners belong to the dashboard and [the danger box](#the-danger-box). There are no circuit boards, chrome, strong gradients or realistic objects. A picture may give a line a little light. A terminal page has none.

## A page in the terminal

**Built.** Each page uses the parts it needs. A page is a tool, not a picture of a command centre. The look belongs to its header, lines, pointer and states.

```text
◆ L E G I O N ═════════════════════════════════════════════════════════

❯ + New session

  Continue on another account

Sessions ──────────────────────────────────────────────────────────────
  ID     Guardian   Title                     Account    Last activity
  7c1e   River      Fix the login page        ● claude-b active just now
                                              ↳ codex-a       2 hours ago
                                              ↳ claude-a      yesterday
  a2f0   Stone      Write the release notes   ● claude-a active 2 min ago

  Show all

Legion views ──────────────────────────────────────────────────────────
  Guardians   River, Stone
  Channels    3 connected · 1 message failed
  Limits
  Status      1 problem
  Dashboard
  Inbox       2 letters need you
  Authorization  2 tokens
  Options
───────────────────────────────────────────────────────────────────────
  Exit
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Open · [Esc] Leave
```

| Part | How it looks |
| --- | --- |
| Header | On the first page: amber diamond, cyan name, cyan double line to the edge. Other pages start with their title |
| Title of a section | Bold cyan, then a quiet line to the edge |
| List | Aligned columns without boxes, column names in italic. The dashboard has frames instead |
| Session | Blue ID, rose Guardian, bright title, `●` and account in the colour of the tool. The last activity is green within the last hour, then muted |
| Account | `●` and name in the colour of its tool. Without colour the tool's name appears before the account or in the existing Tool column |
| Warning in a number | A red `!` after it. An emoji is not equally wide in every terminal |
| Current choice | Amber `❯` and a dark blue row. Every value keeps its colour |
| Build run | Cyan `■` and the word `Build` |
| Check run | Violet `⬡` and the word `Check` |
| Handoff | Cyan `≡`, with a word such as `Saved` |
| Result | Green, sand or red word |
| Something to choose, such as `Limits` or `+ New session` | Light blue. A `+` says that it creates something |
| Words beside a view | Guardians in rose, a count in muted text, a failure in red, a warning in sand, letters that need the owner in amber |
| Side action, such as Back or Show all | Muted and italic. An empty row stands between a list and Show all, and before the next action. Leave one blank line above the rule before Back or Exit |
| Problem | Red text. `Fix:` is muted and its command is cyan |
| Question to the owner | Amber `❯` and text |
| Keys | One line above them. Keys are muted, their words are light blue, and the word of an action that destroys something is red |

### Limits

**Built.** The command and page share the quota table. The page adds its title and Back action.

```text
╭────────────────────────────┬─────────────────┬─────────────────┬─────────────────┬────────────╮
│ Subscription               │ 5 hours         │ Week            │ Month           │ Paid       │
├────────────────────────────┼─────────────────┼─────────────────┼─────────────────┼────────────┤
│ ✱ Claude Pro               │ ▰▰▰▰▰▰▰▱▱▱  70% │ ▰▰▰▱▱▱▱▱▱▱  30% │ –               │ off        │
│   ↳ ⌂ claude-a local       │ in 47 min       │ in 3 hrs        │                 │            │
│   ↳ ↗ claude-mac remote    │                 │                 │                 │            │
│   ↳ ↗ claude-remote remote │                 │                 │                 │            │
├────────────────────────────┼─────────────────┼─────────────────┼─────────────────┼────────────┤
│ ❯ Codex Business           │ –               │ ▰▰▰▰▰▰▰▰▰▱  90% │ –               │ no credits │
│   ↳ ⌂ codex-a local        │                 │ in 4 days       │                 │            │
│   ↳ ▣ codex-box container  │                 │                 │                 │            │
├────────────────────────────┼─────────────────┼─────────────────┼─────────────────┼────────────┤
│ ∞ Copilot                  │ –               │ –               │ ▰▰▰▰▰▰▰▰▰▰ 100% │ 89%        │
│   ↳ ⌂ copilot-a local      │                 │                 │ in 8 days       │            │
╰────────────────────────────┴─────────────────┴─────────────────┴─────────────────┴────────────╯
```

- A bar and its number are green, sand below 25% and red at 0%. `!` marks sand and red numbers.
- The reset stands below its bar. The time left is bright, the time itself muted.
- Time left is rounded up. The last hour uses minutes, the last day uses hours, and longer waits use days. 107 minutes are `2 hrs`.
- Number, unit, day and time stand in fixed columns, so all rows line up.
- Times have 24 hours. `5 hours` shows only the time. The other columns add the day of the week, and a reset more than a week away shows its date in place of the time.
- The page shows limits only. How many members run on an account belongs to status.

### Status

**Built.** Status is mechanical data about Legion: whether it is healthy on this computer. Runs, goals and the backlog are logical work and do not belong here. The [dashboard](dashboard.md) shows them.

```text
Status / 4 problems ───────────────────────────────────────────────────

Legion ────────────────────────────────────────────────────────────────
  Version         0.55.0
  Service         Running  since yesterday 08:12
  Post            Ready
  Knowledge       on
  Folder          ~/.legion

Accounts ──────────────────────────────────────────────────────────────
  Account           Runs on         Plugin   State
❯ ● claude-b        this computer   0.55.0   Signed out      Sign in
  ● codex-a         this computer   0.55.0   Ready
  ● codex-box       container       Unknown  Ready
  ● claude-remote   build-box       0.54.0   Unknown

Channels ──────────────────────────────────────────────────────────────
  Channel           Kind            State
  Quill             own-program     Key expired    Open channel
  Lantern           lantern         Connected

Containers ────────────────────────────────────────────────────────────
  Container         State
  Engine            Not running     Show details

Workers ───────────────────────────────────────────────────────────────
  Worker            System          Legion   State
  build-box         Linux           0.54.0   Older version  Update
  mac-box           macOS           Unknown  Unknown
───────────────────────────────────────────────────────────────────────
  Refresh

  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Sign in · [F5] Refresh · [Esc] Back
```

- An item with a problem says what is wrong and, in light blue, what Enter does. It stands first in its group. There is no separate list of problems.
- The Legion group shows one **Repair** row for problems that need install approval, such as a damaged settings file. Other problems without a row of their own appear in that group with their own action.
- Channels appears below Accounts when Post has channels. If the service is stopped, their state is Unknown and only the service adds a problem. When the service is running and Post is ready, a failed channel read adds a Channels problem. A channel that is connecting, retrying its first connection failure, waiting for its first program call or installing packages adds no problem.
- Containers appears when an account uses a local container. It has one row for the engine. The row says Not running when Docker reports the daemon is stopped and Not available when another problem prevents a working Linux engine from being confirmed.
- Ready and Running are green. Signed out, Older version and Older setup are sand. Errors are red.
- The installed version comes from this computer. A running service also shows its own version when it differs.
- The title counts the problems. Without any, it is just "Status".
- Up and Down stop at items with a problem, Refresh and Back. A long page scrolls with them.
- A rule separates the closing choices from the report. Refresh is muted, with a blank line above Back.
- F5, Enter on Refresh and returning from an issue action read the report again. The last good rows stay visible while reading. The pointer stays on the same choice when it can.
- While reading, Status shows muted `Loading…` below the title. A failed read keeps the last good rows and shows `Read failed.` in red until a read succeeds. During a retry the same line reads `Read failed. Loading…`.
- [Problems and their fixes](console.md#problems-and-their-fixes) says what Enter does.

### Dashboard

**Built.** The dashboard uses [the quiet style](#the-quiet-style-of-the-dashboard). The terminal page, printed text and saved HTML draw the same widgets. [The terminal drawings](dashboard.md#the-page-in-the-terminal) show rounded borders, right-aligned counts and a pointer on the chosen widget. The live browser uses the same work labels and colours. Details open on the right with dots for sequences and cards for separate items. The style module supplies CSS variables.

- Under work is cyan. Quiet is muted. Runs use `■`, reviews use `⬡` and conversations use `•`.
- The intention is ordinary text below its run in Now. In browser details the run has a blue title, a larger white description and a state pill beside the account and model. Progress and the Guardian and milestone facts sit under separate rules. A run past its estimate is sand and marked with `!`. Did not start, No watcher and Stopped use the warning colour. Failed and Lost are red. Finished is green.
- The number of letters that need the owner is amber.

### Guardians

**Built.** The page and `legion guardian list` share the Guardian rows. Enter opens the Guardian, `R` renames it and `X` asks to delete it.

```text
Guardians ─────────────────────────────────────────────────────────────
  Name       Duties                                     Last activity
❯ River      • developer of the shop: pages, payment…   active just now
             • release news
             • developing random stuff

  Stone      • reviewer                                 active 2 min ago
             • release news
             • look at the slow tests every Monday…
               +2 more

  + New Guardian
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Open · [R] Rename · [X] Delete · [Esc] Back
```

**Built.** The page for one Guardian and the shared text page.

```text
River ─────────────────────────────────────────────────────────────────

Guardian ──────────────────────────────────────────────────────────────
  Name          River
  Character     Calm and short. Says what changed and what is left.
                Asks one question at a time and says what it recommends.
                Tells bad news first, with the reason and the next step.
                +6 more lines
  Notes         First note
                Second note
                Third note

Duties ────────────────────────────────────────────────────────────────
  • developer of the shop: pages, payment and search
❯ • release news: write what changed in plain words,
    and answer the first questions about it
  • developing random stuff

  + Add a duty

Actions ───────────────────────────────────────────────────────────────

  Delete this Guardian
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Change · [R] Rename · [X] Delete · [Esc] Back
```

```text
River · Character ─────────────────────────────────────────────────────
  How this Guardian speaks and behaves, in your own words.

  ┌──────────────────────────────────────────────────────────────────┐
  │ Calm and short. Says what changed and what is left.              │
  │ Asks one question at a time and says what it recommends.         │
  │ Tells bad news first, with the reason and the next step.         │
  └──────────────────────────────────────────────────────────────────┘
───────────────────────────────────────────────────────────────────────
[Enter] New line · [Esc] Finish
```

- A muted dot begins each duty on both pages.
- The list gives each duty one line. A long one ends after a whole word with `…`. After three duties it says how many more there are. An empty row separates two Guardians.
- The page of a Guardian shows every duty in full. Its lines are about equally long, so no word stands alone.
- Character and Notes show their first three lines and how many more there are. The Character preview skips headings and blank lines.
- **Built.** A choice with several lines highlights every line.
- Every field with several lines, such as the character, the notes or a duty, opens the same text page: a title, one line that explains the field, and the text in a quiet box.

### Sessions

**Built.** Start shows a session in the same way. The separate Pinned group is **not built**.

```text
Sessions ──────────────────────────────────────────────────────────────

Pinned ────────────────────────────────────────────────────────────────
  ID    Guardian  Title                       Account      Last activity
  51bd  River     Look at the slow tests      ● claude-b   active 3 hours ago

All sessions ──────────────────────────────────────────────────────────
  ID    Guardian  Title                       Account      Last activity
❯ 7c1e  River     Fix the login page          ● claude-b   active just now
                                              ↳ codex-a         2 hours ago
                                              ↳ claude-a        yesterday
  a2f0  Stone     Write the release notes     ● claude-a   active 2 min ago
  b20d  Stone     Review of the payment page  ● codex-b    active 4 days ago
                                              ↳ claude-a        5 days ago
  44c8  Fern      no work yet                 ● codex-b    active 9 days ago
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Continue · [A] Continue on another account · [R]
Rename · [P] Pin · [X] Delete · [Esc] Back
```

- One session is [one piece of work](guardians.md#one-session-several-accounts), whatever account it is on. The account used last stands in the row. The earlier ones stand below it with `↳`, muted, as in the limits. The compact list leaves out the account details.
- The session with all its accounts is one choice.
- Without pinned sessions the group is left out.

When there are saved sessions, **Continue on another account** appears one empty line below **New session** and opens a list of them, newest first. The list uses the same columns as All sessions.

```text
Continue on another account ────────────────────────────────────────────

Sessions ────────────────────────────────────────────────────────────────
  ID    Guardian  Title                       Account      Last activity
❯ 7c1e  River     Fix the login page          ● claude-b   active just now
                                              ↳ codex-a         2 hours ago
                                              ↳ claude-a        yesterday
  a2f0  Stone     Write the release notes     ● claude-a   active 2 min ago
────────────────────────────────────────────────────────────────────────
  Back
────────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Choose account · [A] Continue on another account
· [Esc] Back
```

Choose a session to open the account picker. `A` on a session also opens it. Esc returns to the selected session, then to the selected entry on Start.

```text
7c1e / Continue on another account ────────────────────────────────────

Session ───────────────────────────────────────────────────────────────
  Title       Fix the login page
  Guardian    River
  Now on      ● claude-b

Continue on ───────────────────────────────────────────────────────────
❯ ● codex-a       was here 2 hours ago                         88% left
  ● claude-a      was here yesterday                            0% left
  ● codex-b                                                    32% left
  ● copilot-a                                                 not known
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Continue · [Esc] Back
```

- The accounts where the session was before stand first, with the time.
- The number is the smaller of the 5-hour and the week value, in the colours of the [limits](#limits). An account with a month shows that one. The page opens at once, and the numbers appear when they are read.
- The owner can choose any account, also one with 0%.

### New session

The questions are **built**. This look of them is **not built**.

```text
New session / Which Guardian? ─────────────────────────────────────────

❯ River      • developer of the shop: pages, payment…   active just now
             • release news

  Stone      • reviewer                                active 2 min ago

  Fern       • developing random stuff                 active yesterday

  + New Guardian
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Choose · [Esc] Back
```

```text
New session / Which account should River use? ─────────────────────────

❯ ● codex-a       used last
  ● claude-a
  ● claude-b
  ● copilot-a
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Start · [Esc] Back
```

- The title names the step, so each page asks one question.
- The Guardians look as on [their page](#guardians). The whole Guardian with all its duties is one choice.
- The Guardian active last and the account used last are chosen at first. If only one account fits, the second question is left out.

### Actions

**Built.** What a person can do with the whole thing that a page shows stands in the section Actions. It is the last section of the page. One blank line follows the heading. Dangerous actions stand last in it, in red.

| Page | Actions |
| --- | --- |
| Guardian | Delete |
| Channel | Send a test message, change the key of an own program, delete |
| Topic | Send a test message, delete |
| Menu item | Delete |
| Letter | Give it to a Guardian, put it back if it was taken, delete |
| Finished letters | Delete all finished letters |

"+ Add" stays with its list, because it adds a row there.

### The danger box

**Built** for session, Guardian, duty, topic and channel deletion, a new key, a mode switch that ends order rights and turning on orders. The session box shows the title, short ID, Guardian and last activity. The duty box shows the duty. The box wraps in a narrow terminal and reads without colour.

```text
╭─ Delete this Guardian? ──────────────────────────────────────╮
│                                                              │
│ Guardian    River                                            │
│                                                              │
│ ── Will also be deleted ──────────────────────────────────── │
│                                                              │
│ Links       My test bot / outside topics                     │
│             My test bot / reviews                            │
│                                                              │
│ This cannot be undone.                                       │
╰──────────────────────────────────────────────────────────────╯
❯ Type yes to delete:
```

```text
╭─ Change the key? ────────────────────────────────────────────╮
│                                                              │
│ Channel     Fern                                             │
│                                                              │
│ The old key stops working at once. The channel is off until  │
│ the new key is in place.                                     │
╰──────────────────────────────────────────────────────────────╯
❯ Type yes to change the key:
```

```text
╭─ Allow orders? ──────────────────────────────────────────────╮
│                                                              │
│ Channel     My test bot / reviews                            │
│ Guardian    Stone                                            │
│ Repository  any repository                                   │
│                                                              │
│ Anyone who controls this channel can give orders in your     │
│ name, including approving a merge or other dangerous work.   │
╰──────────────────────────────────────────────────────────────╯
❯ Type yes to allow orders:
```

- One box asks before everything dangerous: every deletion, such as a Guardian, a session, a channel, a topic, a menu item, a duty, a letter or all finished letters, [a new key](post.md#changing-a-key) and [the right to give orders](post.md#orders). The frame, its title and the last line are red.
- The box names the thing. For a deletion, a muted line follows and below it the links that go with it: the topics of a channel with their Guardians. Without links this part is left out.
- It does not list what belongs to the thing itself, such as the duties, notes and sessions of a Guardian.
- A box taller than the window scrolls with Up and Down.
- The person types `yes`. The question is ordinary text with an amber `❯`. Anything else, or Esc, changes nothing.
- The word for a deletion on every page is "Delete".

### Channels

**Built** for own programs and skill channels, with the menu and the right to give orders.

```text
Channels ─────────────────────────────────────────────────────────────

  ■ My test bot      Telegram · @my_test_bot                Connected
❯ ├─ outside topics  ⇄  River
  ├─ shop            →  shop  releases and anything that is broken…
  └─ reviews         ⇄  Stone  ◆ you can give orders

  ■ Build alerts     Own program                     1 message failed
  └─ all messages    ←  blog

  ■ Fern             Own program                            Connected
  └─ all messages    ⇄  no Guardian         Stopped: choose a Guardian

  ⇄ talk with a Guardian · → follow the work · ← leave messages

  + Connect a channel

──────────────────────────────────────────────────────────────────────
  Back
```

One channel:

```text
My test bot · Telegram · @my_test_bot ────────────────────────────────

Channel ──────────────────────────────────────────────────────────────

❯ Name            My test bot
  ID              my-test-bot

Topics ───────────────────────────────────────────────────────────────

  outside topics  ⇄  River
  shop            →  shop  releases and anything that is broken, but…
  reviews         ⇄  Stone  ◆ you can give orders

  + Add a topic

Menu ─────────────────────────────────────────────────────────────────
  /status         Status   What is running and what needs you
  /limits         Limits   How much is left on each account
  /inbox          Inbox    Letters that wait for me
  /review         Message  Check the open pull requests

  + Add a menu item

Connection ───────────────────────────────────────────────────────────

  State           Connected
  Messages        none failed
  Mode            topics

Options ──────────────────────────────────────────────────────────────

  Bot token       ••••••••••••
                  Make a bot with @BotFather in Telegram
                  and paste its token here

Capabilities ─────────────────────────────────────────────────────────

  To Legion       ✓ text      ✓ files     ✓ menu
  From Legion     ✓ text      ✓ files     ✓ emojis
  Modes           ✓ simple    ✓ topics

Actions ──────────────────────────────────────────────────────────────

  Send a test message
  Delete this channel

──────────────────────────────────────────────────────────────────────
  Back
```

One topic, here for a talk with a Guardian:

```text
My test bot / reviews ────────────────────────────────────────────────

Topic ────────────────────────────────────────────────────────────────
❯ Name            reviews

Used for ─────────────────────────────────────────────────────────────
  Purpose         ⇄  Talk with a Guardian
  Guardian        Stone
  Repository      any
  Orders          ◆ you can give orders

Actions ──────────────────────────────────────────────────────────────

  Send a test message
  Delete this topic
──────────────────────────────────────────────────────────────────────
  Back
```

The rows below the purpose change with it:

```text
Used for ─────────────────────────────────────────────────────────────
  Purpose         →  Follow the work
  Repository      C:\Projects\shop
  Guardians       any
  What to send    releases and anything that is broken, but no reviews
                  and no questions
```

```text
Used for ─────────────────────────────────────────────────────────────
  Purpose         ←  Leave messages for a repository
  Repository      C:\Projects\blog
  What comes in   problems that visitors report
```

- The part outside the topics has the same page without the section Topic and without Delete.
- Orders stands on the page of a working talk topic, and of a stopped one while the right is on. Without the right it says `off`.
- Turning on Orders asks in [the danger box](#the-danger-box).
- A topic that only receives has no "Send a test message".
- A test message goes to one place. When the channel has several that can receive, its page asks which one. With one, the row names it.

One item of [the menu](post.md#the-menu):

```text
My test bot / menu ───────────────────────────────────────────────────

Menu item ────────────────────────────────────────────────────────────

  Command         /review
  Description     Check the open pull requests
❯ Action          Message
  Text            Look at all open pull requests in this repository.
                  Tell me which ones I can merge now, which ones are red
                  and why, and what you do next.

Actions ──────────────────────────────────────────────────────────────

  Delete this menu item
──────────────────────────────────────────────────────────────────────
  Back
```

- Only the action Message has the row Text. Enter opens it on the text page.
- Every channel shows the name that its owner gave it. The ID stands below the name on its page, muted, because it never changes. The provider and its own address, such as `@my_test_bot`, stand beside it in muted text.
- A channel is lime, a topic is ordinary text, a Guardian rose and a repository blue.
- The part of a channel outside its topics is called "outside topics". A channel without topics has one row, "all messages". Both are muted, because they are not names that somebody gave. So the key line offers no Rename and no Delete there.
- The arrow is cyan and shows [what the topic is for](post.md#what-a-topic-is-for). One muted line below the channels explains the three arrows.
- A long "What to send" ends after a whole word with `…` in the lists. The page of the topic shows it in full, and Enter opens it on the [text page](console.md#the-text-page).
- The state stands on the right in green, sand or red. A topic that stopped says what to do.
- Capabilities show the full list in three groups. What the channel cannot do is muted, with `–` in front. For a channel from a skill the list takes three lines and cannot be changed. For an own program each item has its own line, and Enter changes it.
- On an own program's page, Change the key is red and opens [the danger box](#the-danger-box). Delete this channel uses the danger box for both kinds.
- A channel with both modes shows a Mode row. In simple mode it shows “all messages” and a muted count when named topics will come back. If the switch ends order rights, the [danger box](#the-danger-box) names the affected places.

```text
Used for
  all messages  ⇄  River
  1 topic comes back in topics mode

Connection
  Mode          simple
```

Commands use the same sections, lists and colours, without the header. A command does not print the mark before its answer, a progress line or an error.

When space is tight, the double line goes first, then the wide letters of the name. In the limits the time of the reset goes first, then the bars. After that [lists and tables shrink](console.md#width) as they do today.

JSON holds data only. Files, logs and chat text have the same words and lines without colour.

#### Channel options

**Built.** On a skill channel's page, Options shows the same fields as Connect, with one blank line between fields. If the schema has no fields or cannot be read, one muted line takes its place.

Enter changes one field. The hidden prompt starts empty. A required field needs a value. An optional field can be cleared to use its default or `none`. Legion checks the values before saving. A refusal appears under the title and the saved values stay on the page.

```text
My test bot · Telegram · @my_test_bot ──────────────────────
This belongs to another account. Connect a new channel for it.

…

Options ───────────────────────────────────────────────────

❯ Bot token       ••••••••••••
                  Make a bot with @BotFather in Telegram
                  and paste its token here
```

### Connecting a channel

**Built.** With no installed Post channel program the page starts at the name and capabilities for an own program. A channel with hidden values needs a system safe.

First the kind. The names and lines come from [the installed skills](post.md#a-channel-from-a-skill):

```text
Connect a channel ────────────────────────────────────────────────────

❯ Telegram          A bot of yours. You talk to Legion from your phone
  Own program       Any program on this computer that calls Legion

──────────────────────────────────────────────────────────────────────
  Back
```

The name is the same field for every kind. The skill supplies the other fields in order. Enter edits a field. Its help stands below it. Empty required fields say `required`. Empty optional fields show their default or `none`.

```text
Connect a channel / Telegram ──────────────────────────────

❯ Name            River
                  How this channel is shown in Legion

  Bot token       ••••••••••••
                  Make a bot with @BotFather in Telegram
                  and paste its token here

Actions ───────────────────────────────────────────────────

  Connect

───────────────────────────────────────────────────────────
  Back
```

After Connect, the code appears below the same fields.

```text
Connect a channel / Telegram ──────────────────────────────

  Name            River
                  How this channel is shown in Legion

  Bot token       ••••••••••••
                  Make a bot with @BotFather in Telegram
                  and paste its token here

  River @river_example

Your code ─────────────────────────────────────────────────

  482 913

  Send this code to the bot in a private chat. Legion does not
  read other messages to the bot until you finish.
  It works once, for 10 minutes.

  Waiting for the code…

───────────────────────────────────────────────────────────
  Back
```

```text
Connect a channel / Telegram ──────────────────────────────

  Name            River
                  How this channel is shown in Legion

  Bot token       ••••••••••••
                  Make a bot with @BotFather in Telegram
                  and paste its token here

  Account         @river_example
  Code sent by    Quill (7)
  Place           9

Is this you? ──────────────────────────────────────────────

❯ Yes, connect     Only this person can write to Legion here
  No               Nothing is connected. You get a new code

───────────────────────────────────────────────────────────
  Back
```

A missing required field gets the pointer and a message naming it. If pairing fails, the fields keep their values and the page shows the reason.

For an own program the owner ticks what it can do, and selects Connect. The key opens on its own page:

```text
Connect a channel / Own program ──────────────────────────────────────

  Name            Fern

Capabilities ─────────────────────────────────────────────────────────

  To Legion       ✓ text
❯                 ✓ files
                  – menu
  From Legion     ✓ text
                  – files
                  – emojis
  Modes           ✓ simple
                  – topics

Actions ──────────────────────────────────────────────────────────────

  Connect

──────────────────────────────────────────────────────────────────────
  Back
```

```text
Connect a channel / Own program ──────────────────────────────────────

  Channel         Fern
  Address file    ~\.legion\service\address.json
  Key             ps-EXAMPLE-SHOWN-ONLY-ONCE

  Put both into the settings of the program and start it.
  The key is shown only now. Nobody can read it later.
  The program has ten minutes to make its first call.

  Waiting for the program…
──────────────────────────────────────────────────────────────────────
  Back
```

The first call of the program connects it, and the page goes on by itself. Leaving before that says that the channel stays and that a new key can be made on its page.

Every way ends with the same question. After "Follow the work" the page of the topic opens, where what is followed can be narrowed:

```text
Connect a channel / My test bot ──────────────────────────────────────

  ✓ Connected

What is it for? ──────────────────────────────────────────────────────

❯ ⇄  Talk with a Guardian   You write, a Guardian answers
  →  Follow the work        Guardians tell you what happens
  ←  Leave messages         You write, the letters wait

  Decide later
──────────────────────────────────────────────────────────────────────
```

- A key is amber, because it is something that only the owner gets.
- In a small window the page of a new key scrolls with Up and Down.
- While Legion waits for the other side, the line is sand and the page goes on by itself.

### Inbox

**Built.** Inbox shows only [letters that need the owner](post.md#letters-that-need-the-owner). The reason stands below each letter in sand.

```text
Inbox ─────────────────────────────────────────────────────────────────

Needs you ─────────────────────────────────────────────────────────────
  From          For           Letter                               Age
❯ Site forms    blog          The search shows old results       1 day
                              Waiting since yesterday
  My test bot   nobody yet    Plan the week                    3 hours
                              Choose a Guardian
  River         Moss          Look at the pictures              2 days
                              Moss is deleted
  Stone         River · shop  Check the payment change          3 days
                              Taken by River, last active 2 days ago

  Show all letters    2 more are waiting or in work
  Finished letters    last 3 days
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Open · [X] Delete · [Esc] Back
```

```text
Inbox / The search shows old results ──────────────────────────────────

Letter ────────────────────────────────────────────────────────────────
  From            Site forms  own program
  For             blog  C:\Projects\blog
  What comes in   problems that visitors report
  Arrived         yesterday 14:20
  Files           search.png  48 KB
  Needs you       Waiting since yesterday

  The search page shows old results since Monday. New articles are
  missing, also after a restart.

Actions ───────────────────────────────────────────────────────────────

❯ Give it to a Guardian
  Delete this letter
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Choose · [Esc] Back
```

```text
Inbox / Finished letters ──────────────────────────────────────────────

Show ──────────────────────────────────────────────────────────────────
  Days            last 3 days
  Guardian        River
  Repository      any

Finished ──────────────────────────────────────────────────────────────
  From          For           Letter                          Finished
❯ Site forms    shop          The invoice picture is empty  today 10:12
                              River: file was broken, asked again
  Stone         River · shop  The payment change is ready     yesterday
                              River: nothing to do

Actions ───────────────────────────────────────────────────────────────

  Delete all finished letters    3 letters, 48 MB
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Open · [X] Delete · [Esc] Back
```

- For shows a Guardian, a repository, or both with a dot between them. "nobody yet" is sand.
- A finished letter shows who finished it and the note, muted.
- Enter on a line of Show changes that filter. Days starts with the whole kept time and offers shorter ones.
- "Delete all finished letters" includes the letters hidden by the filters. Its number counts the letters when the page was read.
- The file summary shows the count and total size. Each file has its own action. Opening it asks for confirmation with its full name.

### Options

**Built.** The page groups the [options of the tools](tool-roles.md#options) by role. Each tool stands open below its role. The choices in this example show what a tool can offer.

```text
Options ───────────────────────────────────────────────────────────────

Local members ─────────────────────────────────────────────────────────
❯ Access                  Limited
      Agents write only in their own places, as far as their tool can keep this. Some work may fail.

Member ────────────────────────────────────────────────────────────────
  Claude Code
    Mode                  Limited
  Codex
    Mode                  Limited
    Reasoning             medium
  Copilot CLI
    Mode                  Limited

Overseer ──────────────────────────────────────────────────────────────
  Claude Code
    No options
  Codex
    No options
  Copilot CLI
    No options

Letters ───────────────────────────────────────────────────────────────
  Keep finished letters   3 days

Service ───────────────────────────────────────────────────────────────
  Port                    Automatic
───────────────────────────────────────────────────────────────────────
  Back
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Change · [Esc] Back
```

- Access is Full access, Limited or Custom for [all local members](safety.md). With one of the first two, the modes of the tools show it in grey italic, and the pointer skips them. With Custom the owner chooses the mode of each tool.
- Overseer is for the windows in which you talk to a Guardian. Member is for the runs that a Guardian starts.
- Every tool stands below each role that it has.
- The name of a tool has its colour. "No options" is muted, and the pointer skips it.
- A switch shows `on` or `off`, and Enter turns it. Enter on a choice shows the choices on a page of their own, with the present one selected and the default marked. Esc keeps it.
- The help line stands below the current row and starts in the same column for every option. After a change of a tool's option the page says "Counts from the next start."
- A saved choice that the tool no longer knows is shown as its default in sand, with "Your earlier choice is gone." The next change of that tool and role removes the note. An invalid member mode is a settings error.
- Enter on "Keep finished letters" asks for the days with the present number filled in. When fewer days would delete letters, the [red box](#the-danger-box) shows how many and their size.
- Enter on Port asks for the number to use. Clear it to choose Automatic. If browsers block the number, the editor asks for a different one. Saving restarts the service through its login entry and shows the new port or the result of the attempt. A taken or reserved port leaves the service stopped and appears as an error in Status.

## The quiet style of the dashboard

**Built.** The live browser shares the terminal palette. Browser sections have quiet headings and row rules. Only current Needs you requests tint their section. Under [another address](dashboard.md#from-another-address), the sign-in is one centred column 380 pixels wide on the page background: an amber `◆`, `LEGION` spaced out in cyan, the token field, a full-width Sign in button, the HTTP warning when it applies, the error in red and a muted hint. Once signed in, a muted line at the end of the page menu says "Signed in with" and the token's name, with Sign out below. The quiet line appears when the page has neither current requests nor letters that need the owner. The terminal draws the current requests in an amber frame and keeps the other frames grey. The page list counts running work and current requests.

The Project and All work overviews and the five project lists are built in the browser and terminal. The decisions on individual features still apply. What is undecided stands under [Open points](#open-points).

**Built.** A row, card or heading that lights up under the pointer, when chosen or with keyboard focus has round corners and room around its text, and the text does not move. The line between two rows starts and ends with the text. The lit box is 12 pixels wider on each side, and the lines directly above and below it are hidden. An artifact's star shares its row's highlight. On wide screens, the details leave room for the highlighted row. [On a phone](#on-a-phone) the page list opens from the fixed bar, and the sections fold.

**Built.** The current layout shows the [milestone in work and the paused and planned goal counts](dashboard.md#one-project), and [what a window on Stand by is waiting for](dashboard.md#each-window).

The dashboard is quiet by default and expressive when something matters. This look replaces the one in [Dashboard](#dashboard), in the browser and in the terminal. [The dashboard document](dashboard.md) owns the facts, the addresses and how the page stays fresh.

**Why:** the owner has to see at once what needs them, also when twenty members work.

A page answers four questions in this order: do I need to act, what happens now, where is the milestone, where is the goal.

### What may be bright

| Bright | Quiet |
| --- | --- |
| **Needs you**: the only area with a tinted background, a coloured frame and an amber title. The first answer button has a gold fill and border | Every other area: thin grey frame or none, grey heading |
| Titles of work, in Text | Second lines, times and counts, in Muted or Quiet |
| Work that runs: a cyan mark, `Working`, the step that is now | Steps to come and steps that are done |
| A run past its estimate: sand and `!`. A run with a failure: a red word | A run in time |
| Limits: green, sand and red bars with their numbers | The reset time |
| A Guardian's name in rose, an account in the colour of its tool | The title and the age of a chat |

- Amber means only that something needs the owner. A pinned star is Text.
- An unselected title of removed or dropped work uses Quiet.
- No bar shows time or progress. Time is a number, and progress is a count or a line with real steps.
- A state may stand in a small label with a faint background of its own colour. A project's name used as a heading is Text.

The dashboard replaces these general rules:

| General rule | On the quiet dashboard |
| --- | --- |
| Text `#E4EAF2`, Background `#080D18` | `#E8EEF6` and `#080C16` in the browser |
| The title of a section is cyan | It has the Heading colour |
| The current choice has an amber `❯` | `❯` and the title have the Action colour, on Surface. In browser History, a chosen removed row has a blue title. In the terminal the pointer marks the row, brackets mark the active filter and `▸` marks the open file |
| Lists have no frame | In the terminal each area has a quiet frame |
| The name of an account has the colour of its tool | In "Accounts at work" only the dot has it, and the name is Quiet |

### Marks of a state

A mark has its meaning only in its place. Outside these places `●` is an account.

| Place | Done | Now | To come |
| --- | --- | --- | --- |
| Overview: tasks of a single milestone | One row with their number | `●` | `○` |
| Timeline: the milestones of a goal | `●` | `◉` | `○` |
| Preview: tasks and closing steps | `✓` | `•` | `·` |
| The list of goals | – | `◉` in work, `‖` paused | `○` planned |

A state always has a word or a different shape, not only a colour. In the browser the dots for done and now differ only in colour, so the word Done or In work stands with the milestone, below its name in an overview and at the right in a preview. A task count may follow the word.

### Kinds and icons

In the browser each kind has one icon. It stands in a column of its own, 18 pixels wide. Hover and screen readers get the word. The terminal has the [signs](#lines-and-shapes) `◎` goal, `⚑` milestone, `☑` task and `▤` backlog item in the colour of the kind. Nothing else uses them, and the preview says the word.

**Built** in browser History with all four icons and their colours, and in Backlog with its tray icon or terminal sign. Terminal History uses ◎ for a goal, ⚑ for a milestone, ☑ for a task and ▤ for a backlog item.

That column holds something else in three places: the state in Goals, the star in Artifacts and the kind of the task in Now.

**Built.** Each run names its kind and gives the outcome a plain one-line title when it starts. The kind gives Now its word and icon. A commit selects a review for any kind. An older run with no kind shows Work in a neutral colour.

| Kind of a task | The owner gets | Browser | Terminal |
| --- | --- | --- | --- |
| Research | An answer | Magnifying glass in the ID colour | Only the word `Research`, in the ID colour |
| Plan | Something to decide on | Short list in the ID colour | Only the word `Plan`, in the ID colour |
| Build | Something that works. Repairs are Build too | Cyan circle with a triangle | `■` and `Build` in cyan |
| Check | A verdict from fresh eyes | Violet eye | `⬡` and `Check` in violet |

Research and Plan have no sign in the terminal, because `○` is a step to come and `◇` looks like the owner's diamond.

The one who checks work is called **fresh eyes**, in titles, stories, messages and closing steps: they did not build it, see it new and look for what is wrong. A title says "Fresh eyes on the card form". It does not name a tool or say "independent", because with one account the same tool builds and checks.

The icons are outlines without a fill, drawn in a box of 16 by 16 with a stroke of 1.3 and round ends. The triangle of Build and the inner dot of In work are filled.

```html
<!-- goal: a target --><circle cx="8" cy="8" r="6"/><circle cx="8" cy="8" r="2.4"/>
<!-- milestone: a flag --><path d="M4 14.5V2"/><path d="M4 2.5h8.5l-2.2 3 2.2 3H4"/>
<!-- task: a square with a tick --><rect x="2.5" y="2.5" width="11" height="11" rx="2.5"/><path d="M5.3 8.2l2 2 3.6-4.2"/>
<!-- backlog item: a tray with two sheets --><path d="M2.5 9.5v3a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-3"/><path d="M2.5 9.5h3.2l1 1.8h2.6l1-1.8h3.2"/><path d="M4 6.5h8M5 3.5h6"/>
<!-- Research --><circle cx="6.9" cy="6.9" r="4.6"/><path d="M10.4 10.4l3.6 3.6"/>
<!-- Plan --><path d="M6 4h7.5M6 8h7.5M6 12h5"/><path d="M2.6 4h.3M2.6 8h.3M2.6 12h.3" stroke-width="2"/>
<!-- Build --><circle cx="8" cy="8" r="6.2"/><path d="M6.6 5.4l4 2.6-4 2.6z"/>
<!-- Check --><path d="M1.5 8S4 3.8 8 3.8 14.5 8 14.5 8 12 12.2 8 12.2 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="1.9"/>
<!-- In work --><circle cx="8" cy="8" r="6"/><circle cx="8" cy="8" r="2.6"/>
<!-- Paused --><circle cx="8" cy="8" r="6"/><path d="M6.6 6v4M9.4 6v4"/>
<!-- Planned --><circle cx="8" cy="8" r="6"/>
<!-- pin --><path d="M8 1.8l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6z"/>
```

### Text and space

**Built.** The browser uses the font, page padding, page titles, quiet section headings, row typography and preview headings from this table. The layouts below specify the remaining spacing for the lists, filters and overviews.

These are the browser's values in pixels. The font is `"Segoe UI", system-ui, sans-serif`, 14 pixels with a line height of 1.45. The terminal has one size, so bold and colour carry the roles there.

| Role | Size and weight | Colour |
| --- | --- | --- |
| Page title | 24, bold | Text, a Guardian in rose |
| Section heading, such as Now or a day | 15, 600. Its count or date beside it is 400 | Heading, the count Quiet |
| Name of a project, milestone or goal in an overview | 20, 600 | Text |
| Title of a preview | 18, 600 | Text |
| Row title in a list | 15, 600 | Text, chosen: Action |
| Row title in Now | 14, 600 | Text |
| Row title in Needs you | 16, bold | Text |
| First sentence of a story | 16, 400. On a Guardian's page 18 | Text |
| Second line of a row | 13, 400 | Muted |
| State at the right of a row | 14, 400, the value below it 13 | Heading, the value Quiet. In work is Legion cyan |
| Heading inside a preview | 13, 600 | Muted |
| Text inside a preview | 14, 400 | Reading text |
| Small detail: time, Guardian, path | 13, 400 | Muted or Quiet |
| Small label of a state | 12, 600 | Its state's colour on 15% of that colour |
| Row in a limits box | 12.5, 400, its reset 11.5, its percentage 600 | Muted, the percentage in the colour of its bar |

| Place | Distance |
| --- | --- |
| Page edge | 18 above, 28 at the sides, 40 below. On a phone 12 above, 16 at the sides, 32 below |
| Page title to what follows | 16 |
| Two columns of an overview | 5 to 3, 44 between them, at least 400 and 240 |
| List and preview | 5 to 7, 44 between them, at least 300 and 420 |
| Needs you | 14 above and 18 at the sides inside, 26 below the box |
| Row in a list | At least 66 high, 10 above and below. Columns: 18, the rest, 128, with 14 between them. It reaches 12 past the text on both sides, so titles line up with the page title |
| Row in Now | 10 above and below. Columns: 18, the rest, Guardian 170, account 130, time 130, with 12 between them |
| Filter | 6 by 14 inside, 4 between filters, 14 below them |
| Two projects in Now, two days in History | 30 |
| Goal below the two columns | 30, a Frame line, then 20 |
| Corners | Boxes 10, a chosen row 8, filters 16 |

One Row line of 1 pixel separates rows. The last row of a group has none.

### The overviews: All work and Project

**Built navigation.** The browser starts the page list at 240 pixels and remembers its width across reloads when browser storage is available. Drag its edge or focus the separator and use Left and Right. Double-click the edge to reset it. Home and End move it to the limits. It takes 130 to 480 pixels and leaves at least 300 for the content. At 700 pixels and below a [fixed bar](#on-a-phone) opens the page list. Names wrap between words. A long word ends in an ellipsis, and hovering shows the full name.

The browser has no frames around the sections of All work, a project or a Guardian. Needs you, account limits and Guardian windows have frames. The terminal has the same sections in the same places, each in a quiet frame with its title in the frame line. In All work, Limits and Now are only headings above their boxes.

A press on a project or Guardian expands its pages in the menu and keeps the current page in view. A project has Overview, Goals, Backlog, Documents, Artifacts and History. A Guardian has Overview and Artifacts. Beside a name, an amber count after `◆` says how much needs the owner, and a cyan one how much runs. `?` means the running count is unknown. The wide frame marks the current page and shows the owner above its title.

**Needs you** stands directly below the page title over the full width. When nothing waits, one Quiet line "Nothing needs you" stands at the same place, without a frame. The columns below start at the same height as each other in both cases. A question opens its full text in the panel at the right. Browser answers go below the title and context in the row and below the question and link in the panel. Buttons wrap, and on a phone each takes the full row. A sent answer uses a green check and muted status text. A changed question has an amber notice above its choices.

**Inbox** keeps a place of its own on both pages, as [today](dashboard.md#the-page-in-the-terminal): below Needs you on All work, below Now on a project.

**All work**, from top to bottom: Needs you, Limits, then two columns with Now at the left and Accounts at work at the right.

```text
╭─ Needs you ────────────────────────────────────────────────────────────────────────────────────── 2 ─╮
│ Merge the card form                                                                            River │
│ shop · It is checked and ready.                                                                      │
├──────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Choose a host                                                                                  Stone │
│ blog · I recommend the second of three.                                                              │
╰──────────────────────────────────────────────────────────────────────────────────────────────────────╯
Limits  read 1 min ago
╭───────────────────────────────╮  ╭───────────────────────────────╮  ╭───────────────────────────────╮
│ ✱ Claude Pro                  │  │ ❯ Codex Business              │  │ ∞ Copilot                     │
│   ⌂ claude-a and 1 more       │  │   ⌂ codex-a                   │  │   ⌂ copilot-a                 │
│ 5 hours ▰▰▰▰▰▰▰▰▱▱      84%   │  │ Week    ▰▰▰▰▰▰▰▰▰▱      89%   │  │ Month   ▱▱▱▱▱▱▱▱▱▱       0% ! │
│         in 3 hrs · 02:50      │  │         in 7 days · Tue 01:23 │  │         in 3 days · Fri 02:00 │
│ Week    ▰▰▱▱▱▱▱▱▱▱      21% ! │  │                               │  │ Paid    ▰▰▰▰▰▰▰▰▰▱      88%   │
│         in 2 days · Thu 03:00 │  │                               │  │                               │
╰───────────────────────────────╯  ╰───────────────────────────────╯  ╰───────────────────────────────╯
Now  3 running
╭─ shop ─────────────────────────────────────────── 2 running ─╮  ╭─ Accounts at work ─────────────────╮
│ Open the spring shop › Payment                               │  │ River                              │
├──────────────────────────────────────────────────────────────┤  │ runs on ● claude-a                 │
│ River · Payment page                     Stand by  1 min ago │  │   ● claude-b                     1 │
│ The card form is ready to merge.                  ● claude-a │  │   ● codex-a                      1 │
├──────────────────────────────────────────────────────────────┤  ├────────────────────────────────────┤
│ ■ Build the receipts                            Build 18 min │  │ Stone                              │
│   Customers get a receipt by mail.                 ● codex-a │  │ runs on ● claude-b                 │
├──────────────────────────────────────────────────────────────┤  │   ● codex-b                      1 │
│ ⬡ Fresh eyes on the card form                   Check  5 min │  ├────────────────────────────────────┤
│   No payment gets lost.                           ● claude-b │  │ Quiet · Fern                       │
╰──────────────────────────────────────────────────────────────╯  ╰────────────────────────────────────╯
╭─ blog ─────────────────────────────────────────── 1 running ─╮
│ Release 2 › Notes                                            │
├──────────────────────────────────────────────────────────────┤
│ Stone · Release notes                     Working  2 min ago │
│ I compare three hosts.                            ● claude-b │
├──────────────────────────────────────────────────────────────┤
│ ■ Build the archive page                      Build 41 min ! │
│   Readers find old articles.                       ● codex-b │
╰──────────────────────────────────────────────────────────────╯
```

**Project**, from top to bottom: Needs you, two columns with Now at the left and the milestone box at the right, then Goal over the full width.

```text
╭─ Needs you ────────────────────────────────────────────────────────────────────────────────────── 1 ─╮
│ Merge the card form                                                                            River │
│ It is checked and ready.                                                                             │
╰──────────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ Now ──────────────────────────────────────────── 2 running ─╮  ╭─ Milestone in work ────────────────╮
│ River · Payment page                     Stand by  1 min ago │  │ Payment                            │
│ The card form is ready to merge.                  ● claude-a │  │ 1 of 6 done · 1 active             │
├──────────────────────────────────────────────────────────────┤  │ ● Card form                        │
│ ■ Build the receipts                            Build 18 min │  │ ● Receipts                         │
│   Customers get a receipt by mail.                 ● codex-a │  │ ○ Refunds                          │
├──────────────────────────────────────────────────────────────┤  │ ○ Bank transfer                    │
│ ⬡ Fresh eyes on the card form                   Check  5 min │  │ ○ Test with a card                 │
│   No payment gets lost.                           ● claude-b │  │ 1 more                             │
╰──────────────────────────────────────────────────────────────╯  │ Closing steps · after the tasks    │
                                                                  ╰────────────────────────────────────╯
╭─ Goal ────────────────────────────────────────────────────────────────────── 2 of 3 milestones done ─╮
│ Open the spring shop                                                                                 │
│                                                                                                      │
│ ● ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ ● ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ ◉                                    │
│ Catalogue                       Cart                            Payment                              │
│                                                                                                      │
│ 7 backlog items · Also paused: Release for Poland · 2 more goals                                     │
╰──────────────────────────────────────────────────────────────────────────────────────────────────────╯
```

- **Now** begins with one box for each Guardian window. Its heading gives the Guardian in rose and the window title in the normal text colour, both at 15 pixels. The account follows, and the state sits before the age on the right. The first line of the story follows with **Read the whole story**.
- **Runs** follow with a Build or Check sign, title, reason, Guardian, account and time. Late work shows sand, `!` and “longer than expected”. Problems and runs awaiting closure keep their state and stay out of the running count.
- At ten running tasks, the browser rows get shorter and leave the reasons and the late explanation in the details. The late time keeps its sand colour and `!`.

- **All work** groups Now by project. Below the name stands the goal and its milestone, as in `Open the spring shop › Payment`.
- **Milestones in work** shows a filled cyan dot for a milestone with a run under work and an empty dot for the rest. A milestone's waiting note uses sand in both layouts. With one milestone, **Milestone in work** shows its tasks. Active tasks use cyan dots, the last three finished tasks use green dots, and planned tasks have empty dots. A count above the finished rows opens the full milestone when there are earlier finished tasks. Waiting and paused tasks keep their notes. The list ends with any extra planned task count and the closing steps.
- **Goal** shows its name, its description and a horizontal line of milestones: green dots and line for what is done, a cyan dot for now, an empty dot and a grey line for what comes. A last Quiet line names the backlog, paused goals and further goals. Several goals in work stand as [today](dashboard.md#one-project).

### Boxes for limits

Each subscription has one box. An account whose subscription is unknown has its own box. A box shows the reason when its limits are unknown.

- Boxes are 245 pixels wide with 12 pixels between them. They wrap as space runs out, with one column on a phone. Each row is as high as its tallest box.
- Boxes stand by tool and then by the first account's name. Within a subscription, local accounts come first, then container accounts and remote accounts. Names set the order within each kind.
- The heading uses the tool's colour for its name and level when available. The icon keeps its own colours in a 24-pixel square tinted with the tool's colour. The tool's initial fills the square if its optional SVG is unavailable. Below the heading are the first account's kind picture and name, then `and 3 more` when there are three other accounts. Each available window shows its name, a 6-pixel bar and the percentage left, with the countdown and reset together underneath or `not started`.
- A bar and its number are green, sand below 25% and red at 0%, in every box. `!` follows a sand or red number.
- **Paid** is the last row when it is known. It has a bar but no reset. An amount without a percentage stands in place of the bar.
- An opened browser box overlays its row and scrolls into view. It lists every account with its kind picture, name and kind. Long lists scroll within the box and keep their place on refresh. The open box is marked **Close**.
- The terminal uses a one-character tool sign and the bars `▰▱`. Enter opens a box over the board at its own place. Each account has its kind sign and name on the left and its kind on the right, above the quota windows. If the box needs more room it moves up. When some accounts still cannot fit, the list ends with `and N more`.
- The [Limits page](#limits) uses the table, with a row for each account.

### Accounts at work

**Built.** This section groups the accounts that work now by Guardian. The Guardian's name is rose. Below it a quiet line says `runs on ● claude-a`, the account of its own chat. A Guardian with open chats on two accounts names both there, and one without an open chat has no such line. The rows below hold only the accounts that work for it: dot, name and the number of runs.

- There is no total, no arrow and no line about shared limits. A remote or container account is a row like any other, by its own name.
- Guardians without work share one last line, `Quiet · Fern`.
- On a Guardian's page, Accounts at work starts with each window account once and a rose label `overseer`. A short line comes before the worker rows.

### Lists

Goals, Backlog, Documents, Artifacts and History work in the same way. The browser has the path to the project, the title, any filters and the list, without a frame around any of them. In the terminal the list and the preview each have a frame. This is a part of History in the browser. The sign in brackets stands for the icon:

```text
Today  29 December ────────                 │ Newsletter                                           ×
                                            │ Milestone · done · 20:52
[⚑]  Newsletter  (chosen)          done     │
     Customers get a mail every…  20:52     │ What came out
```

- **Nothing chosen:** the list has the full width, and there is no preview and no empty place for it.
- **Choose:** a click, or Enter in the terminal, opens the preview at the right. The list keeps its place and becomes narrower. In the terminal moving to another row while the preview is open shows that one.
- **Close:** a second click on the row or × in the browser, Esc in the terminal. A filter that hides the chosen row closes the preview too. A search does not.
- **Nothing unfolds,** and a row opens no page of its own. Everything about an item stands in its preview.
- **Every row has the same height on every page:** one line for the title, one line below it, a state and a small value at the right. A line that is too long ends with `…`.
- **Filters** are buttons above the list, each with its count, except Custom range. One is active at a time. In the terminal it stands in brackets, so it shows without colour.
- **Groups** have a section heading. In the browser a thin line beside it, on the same row, fades out before the right edge. In the terminal the heading stands in a dividing line of the frame.
- **The preview** has a thin line at its left in the browser, stays in view while the list scrolls and has one thin scroll bar. It holds the title, one quiet line with the facts, and then text with small headings. The owner's words stand in quotation marks, without a line beside them.
- **A list that cannot be read closes nothing.** An open item stays on the screen, and a refresh closes it only when it is really gone.
- The examples below show the terminal. Up and Down choose a row, Enter shows it and Esc closes the preview. See [dashboard keys](dashboard.md#keys).

#### On a phone

**Built.** In a browser window up to 700 pixels wide:

- The 56 px bar stays above the content. It shows the page title and, on a second line, the project in grey or the Guardian in pink. All work has one line. The menu opens below the bar, with the current owner expanded and the current page marked. In a detail, the arrow takes the menu button's place. Scrollbars are hidden and controls have at least 44 px to press.
- A hover look shows only where a real pointer hovers. On a touch screen a press shows the same rounded background, which goes when the finger lifts and replaces the browser's own tap highlight; keyboard focus and the selected row stay.
- A tap on a section heading folds or opens the section. Its contents line up with the heading text. The open or closed state stays through a refresh, even if sections move. A tap or an artifact search saves the new state across reloads.
- Needs you starts open, with each request showing just its title. Now starts open on All work and Guardian overviews when work is running. On a project overview, Now starts closed. Project rows in Now start closed and show the name, running and late counts, and a short preview. Expanded titles stay in place when you switch rows. A closed Limits section shows its lowest remaining percentage.

Wider windows fold nothing.

The layout inside the page follows the space left for its content:

| Space in the browser | What changes |
| --- | --- |
| Two columns do not fit in [their smallest widths](#text-and-space): below 684 for an overview, 640 for Goals and 764 for Backlog | The columns of an overview stack. The preview covers the list, and × goes back to it |
| Now is narrower than 700 | The rows of runs leave out Guardian and account |
| Content up to 700 pixels wide | The preview covers the whole page. List states move below the text. History keeps the state at the right edge. Needs you leaves out the Guardian. The milestones of the goal stand below each other. On a phone, All work stacks Needs you, any Inbox, Now, Accounts at work and Limits |

In the terminal a list or a left column needs 43 columns, a preview, and a right column 33, with 2 between them. Beside the list of pages that fits [from 100 columns](dashboard.md#width). Below that the columns stack and the preview covers the list. Filters wrap to the next line. Tight limits boxes and rows use the steps of [Console output](console.md#width). Limits boxes take up to 36 columns each. In plain text the heading still shows the tool and the account rows still spell out their kinds.

| Page | Filters | First column | At the right | Preview |
| --- | --- | --- | --- | --- |
| Goals | All, In work, Paused, Planned | State | State, milestones done | [The goal with its progress line](#a-goal-and-its-progress-line) |
| Backlog | All, New this week, Older | Kind | Date | When it was parked, why it matters, your words, where it comes from when known |
| Artifacts | All, Pinned | Star | Number of files, date | Facts, description, files, the open file |
| History | Today, Yesterday, Week, All, Custom range | Kind | Result, time | Facts, what came out or why it was removed, your words, artifacts |

#### A goal and its progress line

The list holds goals and milestones without a goal. The second line shows the description, a pause reason or what the item waits for. Milestones without a goal stand below under the heading "Without a goal". The first goals are those in work, then the paused ones, then the planned ones. A waiting item counts once in In work.

```text
shop › Goals
[All 4]  In work 2  Paused 1  Planned 1
╭─ Goals ────────────────────────────── 4 ─╮  ╭─ Open the spring shop ─────────────────────────── Esc ─╮
│❯◉ Open the spring shop           In work │  │ Goal · in work                                         │
│   Customers order…     2 of 3 milestones │  │ Customers order and pay online from March.             │
├──────────────────────────────────────────┤  │                                                        │
│ ‖ Release for Poland              Paused │  │ Milestones                                             │
│   Waits for the mails. 1 of 4 milestones │  │ ●  Catalogue                           done 2 December │
├──────────────────────────────────────────┤  │ ┃  Customers see every product and its price.          │
│ ○ Sell on the phone              Planned │  │ ●  Cart                                 done yesterday │
│   An app for customers.     2 milestones │  │ ┃  Customers collect what they want to buy.            │
├─ Without a goal 1 ───────────────────────┤  │ ◉  Payment                                1 of 3 tasks │
│ ◉ Gift cards                     In work │  │ │  Customers pay by card and get a receipt.            │
│   A present for a friend.   1 of 4 tasks │  │ │  Tasks                                               │
╰──────────────────────────────────────────╯  │ │  ✓ Card form                              done today │
                                              │ │    Customers enter a card.                           │
                                              │ │  • Receipts                                  in work │
                                              │ │    Customers get a receipt by mail.                  │
                                              │ │  · Refunds                                   planned │
                                              │ │    Customers get their money back.                   │
                                              │ │  Closing steps                                       │
                                              │ │  · Rethink                                           │
                                              │ │  · Simplify                                          │
                                              │ │  · Judge                                             │
                                              │ │  · Reflect                                           │
                                              │ ╰──· Close-out                                         │
                                              │                                                        │
                                              │ Your words                                             │
                                              │ “I want people to pay without leaving the shop.”       │
                                              ╰────────────────────────────────────────────────────────╯
↑/↓ Choose · [Enter] Show · [Esc] Close
```

The preview holds the whole goal in one scroll: description, why it is paused, milestones, your words, artifacts. Every milestone and task in it shows its description, so nothing else has to be opened. A paused goal marks its first planned milestone `next`. A damaged roadmap can leave the list of milestones `Not known`. The terminal puts each [closing step](work-items.md#goals) and its question on the same line when they fit.

- **Only milestones stand on the vertical line.** A dot is green when done, cyan for now, empty for what comes. The line is green below a finished milestone and grey below the others.
- The line starts at the dot of the first milestone and runs on beside the tasks of a milestone in work to the next milestone. It ends at the dot of the last one. When that one is in work, it turns into the dot of Close-out, its last closing step. Nothing of the line is left below its end.
- **Tasks and closing steps do not stand on the line.** They are a smaller list below every milestone in work, moved to the right, with [their own marks](#marks-of-a-state). A task has a green tick when done, a bright cyan dot when in work and a small grey dot when planned. A finished milestone is one row without its tasks.
- A milestone without a goal has no progress line. Its preview shows its saved tasks in every state and includes closing steps while the milestone is in work. A milestone with no tasks shows a note.
- In the browser a milestone's dot is 10 pixels, the line 2, a task's dot 6. The title of a milestone is 15 and 600, a task 13.5 and 400.

#### Backlog

**Built** in the browser and terminal. The quiet line shows the first line of the reason, as much as fits. The full reason and words appear in the preview. Dates outside this year include the year.

```text
shop › Backlog
[All 3]  New this week 1  Older 2
╭─ Backlog ──────────────────────────────────────────────────────────────────────────────────────── 3 ─╮
│ ▤ Gift wrapping                                                                                today │
│   Customers ask for it before every holiday.                                                         │
├──────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ ▤ Pay in two parts                                                                        8 December │
│   Expensive orders stop at the payment page.                                                         │
├──────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ ▤ Quiet hours for mails                                                                   2 December │
│   At night only urgent mails should go out.                                                          │
╰──────────────────────────────────────────────────────────────────────────────────────────────────────╯
↑/↓ Choose · [Enter] Show · [Esc] Close
```

Every filter shows the newest parked item first. New this week holds today and the six preceding days in local time. Older holds items parked earlier. All includes future-dated items.

In Backlog the browser preview covers the list below 600 pixels of available content and fills the screen at window widths up to 700 pixels.

#### Artifacts and Documents

The browser and terminal use the same Artifacts list and filters. At window widths up to 700 pixels the browser preview fills the screen.

```text
shop › Artifacts
[All 3]  Pinned 1
╭─ Artifacts ────────────────────────── 3 ─╮  ╭─ Three hosts compared ─────────────────────────── Esc ─╮
│ ★ Market position                3 files │  │ 2 files · today · Used by Move the shop                │
│   Who else sells this.       20 December │  │ Which host costs less and makes backups.               │
├──────────────────────────────────────────┤  │                                                        │
│❯  Three hosts compared           2 files │  │ Files                                                  │
│   Which host costs less.           today │  │ ▸ Answer.md                                       6 KB │
├──────────────────────────────────────────┤  │   Prices.json                                     3 KB │
│   Voice on the phone             4 files │  ├─ Answer.md ────────────────────────────────────────────┤
│   Can customers order by…    12 December │  │ The second host                                        │
╰──────────────────────────────────────────╯  │                                                        │
                                              │ It costs less and makes a backup every night.          │
                                              │ • Moving takes one evening                             │
                                              │ • The old host stays for a week                        │
                                              ╰────────────────────────────────────────────────────────╯
↑/↓ Choose · [Enter] Show · [P] Pin · [/] Search · [Esc] Close
```

- Pinned artifacts stand first. The browser shows an empty star when the pointer or the keyboard is on the row, and always on a touch screen. A full star is always visible. The search field and the tags stand above the filters.
- In the browser, the files of an artifact are buttons in its preview, each with an icon and its size. A button opens the file below the choices. The open file's button shows × and closes the file. Until a file is open a line says "Click a file to see it here".
- **Documents** is below Backlog. It shows folders followed by files from the project's last saved state. Each row shows its file count and opens the shared file preview. The search field matches names and paths. The page has no filters and its name has no count.

#### History

**Built** in the terminal and browser. [History behaviour and dates](dashboard.md#forms) apply in both views. The browser [icon](#kinds-and-icons) names the kind for hover and screen readers. The preview opens beside the list and fills the screen on a phone. The terminal places it beside the list from 100 columns.

```text
shop › History
Today 3  Yesterday 1  [Week 4]  All 24  Custom range
╭─ History ──────────────────────────── 4 ─╮  ╭─ Newsletter ───────────────────────────────────── Esc ─╮
├─ Today 29 December ──────────────────────┤  │ Milestone · done · 20:52                               │
│ ☑ Smaller pictures                  done │  │                                                        │
│   Pages open faster.               23:37 │  │ What came out                                          │
├──────────────────────────────────────────┤  │ Customers get a mail every month and can sign off with │
│❯⚑ Newsletter                        done │  │ one click.                                             │
│   Customers get a mail…            20:52 │  │                                                        │
├──────────────────────────────────────────┤  │ Your words                                             │
│ ▤ A second cart                  removed │  │ “I want a mail for customers every month.”             │
│   One cart is enough.              14:10 │  ╰────────────────────────────────────────────────────────╯
├─ Yesterday 28 December ──────────────────┤
│ ◎ The first shop                    done │
│   Customers can order.             21:15 │
╰──────────────────────────────────────────╯
↑/↓ Choose · [Enter] Show · [Esc] Close
```

- Custom range shows From and To below the filters.
- The result is `done` or `removed`. "Removed" is the one word for dropped and removed items. In the browser, the word has the Heading colour and the icon stays at half strength. The title is Quiet at weight 400 and turns blue at weight 600 when chosen.
- The preview says "What came out", or for a removed item "Why it was removed".

### A Guardian and Inbox

**Built.** Needs you spans the Guardian page and includes that Guardian's letters. Below it, Windows uses the same cards as All work, adding project links and the whole story. Full stories on wider screens have a stronger first line, 1.5 line height and 10 pixels between paragraphs. Phone stories use the same grey for the opening line and the rest of the story. Now groups the runs by project. Accounts at work lists overseer accounts first, then worker accounts and their active run counts. The Needs you box leaves 26 pixels below it. On a phone the columns stack and the sections fold.

Inbox uses quiet headings and the same row spacing, separators and hover as other browser lists. It shows the reason for each letter that needs the owner and says where to read and answer it.

The terminal uses the same Guardian sections with quiet frames and separates the Inbox rows with lines.

### Open points

- **Colours for light and for 16 colours.** The new roles have none. Recommendation: choose them together with the light colours of the dashboard. Until then words and signs carry the meaning.

## Where the look lives

A view says what a value is, such as "account", "running" or "destroys something". One style file gives each role its colour and each part its lines and marks. A page or a command names no colour and draws no line.

So the look is changed in that file. The HTML form of a view uses the same roles and the colours for dark. **Not built:** the colours for light.

**Built.** The terminal renderer draws a view from these pieces:

- the roles above
- a header
- a bar with a filled and an empty part
- a cell with a second row and several colours
- a state at the right edge of a row
- an action with side information and a choice that keeps its ID
- a line of keys, where each key has its word and may destroy something
- a fix whose command has its own colour

There is no choice of themes and no second engine. When a part gets the new look, its old one goes.

**Why:** one place keeps every page alike.

## Diagrams and pictures

A picture shows one idea with as few shapes as possible. It uses the shapes and colours above, so a diamond is the owner there too.

- **A technical diagram** names its real parts and connections. It is clear without colour.
- **A picture for the README** can be freer: dark background, few lit lines, much free space. It still shows something Legion really does.

Cyan leads, amber is rare, and violet appears where a review matters. SVG is the first choice, PNG is fine for a rich picture. The files are in `docs/images/`, with the source beside a generated one. A picture has to be readable at the size of the README, on the light and the dark page.

## What must stay true

- Legion looks like a professional tool, not a game or a fantasy world.
- The owner gives direction. No picture shows a Guardian above the owner.
- Every page and picture is clear to a person who does not know the look or cannot tell the colours apart.
- Facts and actions come before decoration.
- Each colour has one meaning everywhere, and each shape one meaning in [its place](#marks-of-a-state).
- The look changes nothing about data, permissions or commands.

## Checking a page

Look at a list, a table of numbers, a question and a problem:

1. In a wide and a narrow terminal.
2. With full colour, 16 colours and no colour.
3. On a light background without colour.
4. As JSON, which stays the same.

Look at the dashboard in the browser at full width, with stacked columns and on a phone, each with something that needs the owner and with nothing.

Look at a picture on the light and the dark page of GitHub.
