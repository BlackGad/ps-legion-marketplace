# Visual identity

How Legion looks: in the terminal, in diagrams and in the README. It is for people who design a page, a command's output or a picture.

**Built** means the code does this. **Not built** is approved design. Except where a part says Built, everything here is not built.

[Console output](console.md) owns how a view is drawn, its width and its keys. This document owns colours, shapes and marks.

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

There is one mark. A command, a Guardian or a provider gets no logo of its own. The mark is not a button and does not show a state.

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
| Claude | `#E8835A` | `#A5421A` | Accounts of Claude |
| Codex | `#5B8CFF` | `#2450C8` | Accounts of Codex |
| Copilot | `#C9D1D9` | `#4A5560` | Accounts of Copilot |
| Owner | `#F5A524` | `#875000` | The current choice, a question to the owner, a right only the owner gives |
| Review | `#A79BFF` | `#5145A6` | An independent review |
| Success | `#58C98B` | `#1B6E42` | Something works or finished well, enough left, recent activity |
| Warning | `#E6C15A` | `#7A5C00` | Something needs attention, little left |
| Error | `#F06474` | `#B3263A` | A failure, nothing left, an action that destroys something |
| Background | `#080D18` | `#FFFFFF` | Pictures and web pages |
| Surface | `#142334` | `#E3EBF2` | The row of the current choice, a panel in a picture |

Each tool brings its own colour with its other settings.

- A role is not a result. Cyan does not mean that work succeeded, and violet does not mean that a review passed. The words say what happened.
- Success, warning and error show real results and conditions. They are not decoration.
- Text stays easy to read on its background, less important facts too.

**Colour is not the only sign.** A word or a mark carries the same meaning, so a page without colour keeps its meaning. See [text with and without colour](console.md#text-with-and-without-colour).

### In a terminal

The console keeps the background and the ordinary text colour of the terminal. The other roles use the colours for dark. Legion cannot tell in every terminal which background it has, and these colours are hard to read on a light one. `--no-color` helps there.

The row of the current choice sets its background, and the colour of text that has none of its own.

A terminal with 16 colours shows the nearest ones:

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
| Hexagon outline | An independent review | `⬡` |
| Stacked outlines | A handoff or another saved record | `≡` |
| Line with squares | A path of work and its steps | Only in diagrams |
| Arrow | Which way messages go | `⇄` `→` `←` |
| Dot | An account, in the colour of its tool | `●` |
| Row of small bars | How much is left | `▰▰▰▰▰▰▰▱▱▱` |
| Double line | Belongs to the header only | `═══` |
| Single line | Separates groups | `───` |

- A shape stands beside its name, not in place of it.
- A line connects things that really are connected. A step on a path is a real step.
- The shapes need a font that has them, such as Cascadia Mono. Legion cannot tell which font a terminal uses.

There are no rounded frames, circuit boards, chrome, strong gradients or realistic objects. A picture may give a line a little light. A terminal page has none.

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
| List | Aligned columns without boxes, column names in italic |
| Session | Blue ID, rose Guardian, bright title, `●` and account in the colour of the tool. The last activity is green within the last hour, then muted |
| Account | `●` and name in the colour of its tool. Other accounts of the same subscription stand below it with `↳`, muted. Without colour the tool's name appears before the account or in the existing Tool column |
| Warning in a number | A red `!` after it. An emoji is not equally wide in every terminal |
| Current choice | Amber `❯` and a dark blue row. Every value keeps its colour |
| Work that runs | Cyan `■`, with a word such as `Running` |
| Review | Violet `⬡`, with a word such as `In progress` |
| Handoff | Cyan `≡`, with a word such as `Saved` |
| Result | Green, yellow or red word |
| Something to choose, such as `Limits` or `+ New session` | Light blue. A `+` says that it creates something |
| Words beside a view | Guardians in rose, a count in muted text, a failure in red, a problem in yellow, letters that need the owner in amber |
| Side action, such as Back or Show all | Muted and italic. An empty row stands between a list and Show all, and before the next action. Leave one blank line above the rule before Back or Exit |
| Problem | Red text. `Fix:` is muted and its command is cyan |
| Question to the owner | Amber `❯` and text |
| Keys | One line above them. Keys are muted, their words are light blue, and the word of an action that destroys something is red |

### Limits

**Built.** The command and page share the quota table. The page adds its title and Back action.

```text
┌───────────────────┬──────────────────┬──────────────────────┬──────────────────────┬────────────┐
│ Account           │ 5 hours          │ Week                 │ Month                │ Paid       │
├───────────────────┼──────────────────┼──────────────────────┼──────────────────────┼────────────┤
│ ● claude-a        │ ▰▰▰▰▰▰▰▱▱▱  74%  │ ▰▰▱▱▱▱▱▱▱▱  18% !    │ –                    │ off        │
│   ↳ claude-remote │ in 47 min  23:26 │ in  3 hrs  Thu 01:00 │                      │            │
│   ↳ claude-mac    │                  │                      │                      │            │
├───────────────────┼──────────────────┼──────────────────────┼──────────────────────┼────────────┤
│ ● codex-a         │ ▰▰▰▰▰▰▰▰▰▱  88%  │ ▰▰▰▱▱▱▱▱▱▱  32%      │ –                    │ no credits │
│   ↳ codex-box     │ in  2 hrs  00:10 │ in  4 days Sun 11:23 │                      │            │
├───────────────────┼──────────────────┼──────────────────────┼──────────────────────┼────────────┤
│ ● copilot-a       │ –                │ –                    │ ▱▱▱▱▱▱▱▱▱▱   0% !    │ 89%        │
│                   │                  │                      │ in  8 days Fri 1 Jan │            │
└───────────────────┴──────────────────┴──────────────────────┴──────────────────────┴────────────┘
left, and when it resets · ! below 25%
```

- A bar and its number are green, yellow below 25% and red at 0%.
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
- Ready and Running are green. Signed out, Older version and Older setup are yellow. Errors are red.
- The installed version comes from this computer. A running service also shows its own version when it differs.
- The title counts the problems. Without any, it is just "Status".
- Up and Down stop at items with a problem, Refresh and Back. A long page scrolls with them.
- A rule separates the closing choices from the report. Refresh is muted, with a blank line above Back.
- F5, Enter on Refresh and returning from an issue action read the report again. The last good rows stay visible while reading. The pointer stays on the same choice when it can.
- While reading, Status shows muted `Loading…` below the title. A failed read keeps the last good rows and shows `Read failed.` in red until a read succeeds. During a retry the same line reads `Read failed. Loading…`.
- [Problems and their fixes](console.md#problems-and-their-fixes) says what Enter does.

### Dashboard

**Built.** The terminal page, printed text and saved HTML draw the same widgets. [The terminal drawings](dashboard.md#the-page-in-the-terminal) show rounded borders, right-aligned counts and a pointer on the chosen widget. The live browser uses the same work labels and colours. The browser uses dark cards, orange counts of what needs you and a visible focus outline. Details open on the right with dots for sequences and cards for separate items. The style module supplies CSS variables.

- Under work is cyan. Quiet is muted. Runs use `■`, reviews use `⬡` and conversations use `•`.
- The intention is ordinary text below its run. The words for a run have the colours of [a result](#a-page-in-the-terminal): A run past its estimate, Did not start, No watcher, Stopped and "not closed" yellow, Failed and Lost red.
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

When there are saved sessions, **Continue on another account** on Start lists them newest first. The list uses the same columns as All sessions.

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
- The state stands on the right in green, yellow or red. A topic that stopped says what to do.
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
- While Legion waits for the other side, the line is yellow and the page goes on by itself.

### Inbox

**Built.** Inbox shows only [letters that need the owner](post.md#letters-that-need-the-owner). The reason stands below each letter in yellow.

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

- For shows a Guardian, a repository, or both with a dot between them. "nobody yet" is yellow.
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
- The help line stands below the current row. After a change of a tool's option the page says "Counts from the next start."
- A saved choice that the tool no longer knows is shown as its default in yellow, with "Your earlier choice is gone." The next change of that tool and role removes the note. An invalid member mode is a settings error.
- Enter on "Keep finished letters" asks for the days with the present number filled in. When fewer days would delete letters, the [red box](#the-danger-box) shows how many and their size.
- Enter on Port asks for the number for the next service start. Clear it to choose Automatic. If browsers block the number, the editor asks for a different one. If the last service start fell back to another port, the row shows both ports.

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
- Each colour and shape has one meaning everywhere.
- The look changes nothing about data, permissions or commands.

## Checking a page

Look at a list, a table of numbers, a question and a problem:

1. In a wide and a narrow terminal.
2. With full colour, 16 colours and no colour.
3. On a light background without colour.
4. As JSON, which stays the same.

Look at a picture on the light and the dark page of GitHub.
