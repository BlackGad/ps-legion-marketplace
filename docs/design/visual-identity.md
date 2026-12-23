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

A colour says what something is or how much attention it needs. Each kind of name has a colour of its own, the same on every page. Titles of work and topics are ordinary bright text, so they stand out.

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

**Built.** Each tool brings its account colour with its other settings in `tool.json`. `accountColor` is RGB and `accountColor16` names a terminal colour. A 256-colour terminal uses the closest palette colour.

- A role is not a result. Cyan does not mean that work succeeded, and violet does not mean that a review passed. The words say what happened.
- Success, warning and error show real results and conditions. They are not decoration.
- Text stays easy to read on its background, less important facts too.

**Colour is not the only sign.** A word or a mark carries the same meaning, so a page without colour keeps its meaning. See [text with and without colour](console.md#text-with-and-without-colour).

### In a terminal

The console keeps the background and the ordinary text colour of the terminal. The other roles use the colours for dark. Legion cannot tell in every terminal which background it has, and these colours are hard to read on a light one. `--no-color` helps there.

**Built.** The current choice keeps each value's colour. It adds an amber pointer and, in true-colour and 256-colour terminals, a dark background across the entry.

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

A page is a tool, not a picture of a command centre. The look belongs to its header, lines, pointer and states.

**Built** for Start and All sessions. Start shows five sessions when available. Show all opens the full list. Channels, Inbox, switching a session to another account, and the session shortcuts are not built.

```text
◆ L E G I O N ═════════════════════════════════════════════════════════

❯ + New session

Sessions ──────────────────────────────────────────────────────────────
  ID     Guardian   Title                     Account    Last activity
  7c1e   River      Fix the login page        ● codex-a  active just now
  a2f0   Stone      Write the release notes   ● claude-a active 2 min ago
  b310   River      Review checkout          ● codex-a  active 8 min ago
  f5e9   River      Update payment tests     ● codex-a  active 12 min ago
  c338   Stone      Check the guide           ● claude-a active 1 hour ago

  Show all

Legion views ──────────────────────────────────────────────────────────
  Guardians   River, Stone
  Limits
  Status      1 problem
───────────────────────────────────────────────────────────────────────
  Exit
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Open · [Esc] Leave · [Ctrl+C] Cancel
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
| Words beside a view | Guardians in rose, a count in muted text, a failure in red, a problem in yellow, open letters in amber |
| Side action, such as Back or Show all | Muted and italic. An empty row stands between a list and Show all, and before the next action. A line separates Back or Exit from the group above |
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

### Guardians

`legion guardian list` and the Guardians page are **Built** with the same list. The page scrolls and has a Back action.

```text
Guardians ─────────────────────────────────────────────────────────────
ID     Name    Duties                                     Last activity
river  River   • developer of the shop: pages, payment…   active just now
               • release news
               • developing random stuff

stone  Stone   • reviewer                                 active 2 min ago
               • release news
               • look at the slow tests every Monday…
                 +2 more
───────────────────────────────────────────────────────────────────────
❯ Back
───────────────────────────────────────────────────────────────────────
↑/↓ Scroll · [Enter]/[Esc] Back · [Ctrl+C] Cancel
```

**Not built.** The page for one Guardian and the text page.

```text
River ─────────────────────────────────────────────────────────────────

Guardian ──────────────────────────────────────────────────────────────
  Name          River
  Character     Calm and short. Says what changed and what is left.
                Asks one question at a time and says what it recommends.
                Tells bad news first, with the reason and the next step.
                +6 more lines
  Notes         3 notes

  Delete this Guardian

Duties ────────────────────────────────────────────────────────────────
  • developer of the shop: pages, payment and search
❯ • release news: write what changed in plain words,
    and answer the first questions about it
  • developing random stuff

  + Add a duty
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
- The character shows its first three lines and how many more there are.
- **Built.** A choice with several lines highlights every line.
- Every field with several lines, such as the character, the notes or a duty, opens the same text page: a title, one line that explains the field, and the text in a quiet box.

### The danger box

```text
╭─ Delete this Guardian? ──────────────────────────────────────╮
│                                                              │
│ Guardian    River                                            │
│                                                              │
│ ── Will also be deleted ──────────────────────────────────── │
│                                                              │
│ Links       @my_test_bot / outside topics                    │
│             @my_test_bot / reviews                           │
│                                                              │
│ This cannot be undone.                                       │
╰──────────────────────────────────────────────────────────────╯
❯ Type yes to delete:
```

```text
╭─ Allow orders? ──────────────────────────────────────────────╮
│                                                              │
│ Channel     @my_test_bot / reviews                           │
│ Guardian    Stone                                            │
│ Repository  any repository                                   │
│                                                              │
│ Anyone who controls this channel can give orders in your     │
│ name, including approving a merge or other dangerous work.   │
╰──────────────────────────────────────────────────────────────╯
❯ Type yes to allow orders:
```

- One box asks before everything dangerous: every deletion, such as a Guardian, a session, a channel, a topic or a duty, and [the right to give orders](post.md#orders). The frame, its title and the last line are red.
- The box names the thing. For a deletion, a muted line follows and below it the links that go with it: the topics of a Guardian, or the topics of a channel with their Guardians. Without links this part is left out.
- It does not list what belongs to the thing itself, such as the duties, notes and sessions of a Guardian.
- The person types `yes`. The question is ordinary text with an amber `❯`. Anything else, or Esc, changes nothing.
- The word for a deletion on every page is "Delete".

### Channels

```text
Channels ─────────────────────────────────────────────────────────────

  ■ @my_test_bot     Telegram                                Connected
❯ ├─ outside topics  ⇄  River
  ├─ shop            →  shop  releases and anything that is broken…
  └─ reviews         ⇄  Stone  ◆ you can give orders

  ■ build.example    Build alerts                     1 message failed
  └─ all messages    ←  blog

  ■ fern.example     My own program                          Connected
  └─ all messages    ⇄  no Guardian         Stopped: choose a Guardian

  ⇄ talk with a Guardian · → follow the work · ← leave messages

  + Connect a channel
──────────────────────────────────────────────────────────────────────
  Back
```

One channel:

```text
@my_test_bot · Telegram ──────────────────────────────────────────────

Topics ───────────────────────────────────────────────────────────────
❯ outside topics  ⇄  River
  shop            →  shop  releases and anything that is broken, but…
  reviews         ⇄  Stone  ◆ you can give orders

  + Add a topic

Connection ───────────────────────────────────────────────────────────
  Key             works  checked 2 min ago
  Messages        none failed
  Mode            topics

  Send a test message
  Change the key

  Delete this channel
──────────────────────────────────────────────────────────────────────
  Back
```

One topic:

```text
@my_test_bot / shop ──────────────────────────────────────────────────

Used for ─────────────────────────────────────────────────────────────
❯ Purpose         →  Follow the work
  Repository      C:\Projects\shop
  Guardians       any
  What to send    releases and anything that is broken, but no reviews
                  and no questions

Topic ────────────────────────────────────────────────────────────────
  Name            shop

  Send a test message

  Delete this topic
──────────────────────────────────────────────────────────────────────
  Back
```

- A channel is lime, a topic is ordinary text, a Guardian rose and a repository blue.
- The part of a channel outside its topics is called "outside topics". A channel without topics has one row, "all messages". Both are muted, because they are not names that somebody gave. So the key line offers no Rename and no Delete there.
- The arrow is cyan and shows [what the topic is for](post.md#what-a-topic-is-for). One muted line below the channels explains the three arrows.
- A long "What to send" ends after a whole word with `…` in the lists. The page of the topic shows it in full, and Enter opens it on the [text page](console.md#the-text-page).
- The state stands on the right in green, yellow or red. A topic that stopped says what to do.
- Delete opens [the danger box](#the-danger-box).
- A channel that has [both modes](post.md#connecting-a-channel) shows the row Mode. When Telegram is in another mode than Legion, this row says so in yellow. In simple mode the page has one row, "all messages", and no "Add a topic". Switching to simple mode asks in the danger box when there are topics:

```text
╭─ Switch to simple mode? ─────────────────────────────────────╮
│                                                              │
│ Channel     @my_test_bot                                     │
│                                                              │
│ ── Will be deleted ───────────────────────────────────────── │
│                                                              │
│ Links       shop            →  shop                          │
│             reviews         ⇄  Stone                         │
│                                                              │
│ Switching back does not restore them.                        │
╰──────────────────────────────────────────────────────────────╯
❯ Type yes to switch:
```

Commands use the same sections, lists and colours, without the header. A command does not print the mark before its answer, a progress line or an error.

When space is tight, the double line goes first, then the wide letters of the name. In the limits the time of the reset goes first, then the bars. After that [lists and tables shrink](console.md#width) as they do today.

JSON holds data only. Files, logs and chat text have the same words and lines without colour.

## Where the look lives

A view says what a value is, such as "account", "running" or "destroys something". One style file gives each role its colour and each part its lines and marks. A page or a command names no colour and draws no line.

So the look is changed in that file. The HTML form of a view uses the same roles with its own styles.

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
