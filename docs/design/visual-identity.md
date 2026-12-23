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

The mark is an amber diamond above two cyan bars. The diamond is the owner, the bars are the team. **Built** as [artwork](../images/banner.svg), which keeps its own colours. The forms for a terminal are not built.

| Place | What to use |
| --- | --- |
| README, a wide header | The mark with the name |
| An icon | The mark alone |
| The first page in a terminal | `◆ L E G I O N ═══════` |
| A narrow terminal | `◆ LEGION` |

There is one mark. A command, a Guardian or a provider gets no logo of its own. The mark is not a button and does not show a state.

## Colours

A colour says what something is or how much attention it needs. Names, states and numbers have a colour. Titles of work and explanations are ordinary text, so they are easy to read.

| Role | On dark | On light | Used for |
| --- | --- | --- | --- |
| Name | `#00FAFE` | `#007E87` | The name in the header and its double line |
| Text | `#E4EAF2` | `#1B2733` | Titles of work, explanations, the words beside keys |
| Muted | `#8C9BAE` | `#5A6877` | Keys, side actions, less important facts |
| Legion | `#00CADD` | `#006B73` | Titles of sections, Guardians, work that runs, a command to run |
| Line | `#1C6E80` | `#9CC5CB` | Lines, and the empty part of a bar |
| Column | `#5FA8B8` | `#3F7480` | Column names |
| ID | `#6FA8DC` | `#2B5F94` | Short IDs |
| Account | `#8FD6A4` | `#2F6B45` | Account names |
| Owner | `#F5A524` | `#875000` | The current choice, and a question to the owner |
| Review | `#A79BFF` | `#5145A6` | An independent review |
| Success | `#58C98B` | `#1F7A4A` | Something finished well, enough left, recent activity |
| Warning | `#E6C15A` | `#7A5C00` | Something needs attention |
| Error | `#F06474` | `#B3263A` | A failure, and an action that destroys something |
| Background | `#080D18` | `#FFFFFF` | Pictures and web pages |
| Surface | `#142334` | `#E3EBF2` | The row of the current choice, a panel in a picture |

- A role is not a result. Cyan does not mean that work succeeded, and violet does not mean that a review passed. The words say what happened.
- Success, warning and error show real results and conditions. They are not decoration. The softer green of an account is a name, not a result.
- Text stays easy to read on its background, less important facts too.

**Colour is not the only sign.** A word or a mark carries the same meaning, so a page without colour keeps its meaning. See [text with and without colour](console.md#text-with-and-without-colour).

### In a terminal

The console keeps the background and the ordinary text colour of the terminal. The other roles use the colours for dark. Legion cannot tell in every terminal which background it has, and these colours are hard to read on a light one. `--no-color` helps there.

The row of the current choice sets both its background and its text.

A terminal with 16 colours shows the nearest ones:

| Role | 16 colours |
| --- | --- |
| Muted, Column | Bright black, which is a grey |
| Name, Legion | Bright cyan |
| Line | Cyan |
| ID | Bright blue |
| Account | Green |
| Owner | Bright yellow |
| Review | Bright magenta |
| Success, Warning, Error | Bright green, yellow, red |
| Surface | None. The `❯` marks the row |

## Lines and shapes

Straight lines, right angles and free space. Lines are thin.

| Shape | Meaning | In a terminal |
| --- | --- | --- |
| Diamond | The owner | `◆` |
| Square | A member, or a piece of work | `■` |
| Hexagon outline | An independent review | `⬡` |
| Stacked outlines | A handoff or another saved record | `≡` |
| Line with squares | A path of work and its steps | Only in diagrams |
| Row of small bars | How much is left | `▰▰▰▰▰▰▰▱▱▱` |
| Double line | Belongs to the header only | `═══` |
| Single line | Separates groups | `───` |

- A shape stands beside its name, not in place of it.
- A line connects things that really are connected. A step on a path is a real step.
- The shapes need a font that has them, such as Cascadia Mono. Legion cannot tell which font a terminal uses.

There are no rounded frames, circuit boards, chrome, strong gradients or realistic objects. A picture may give a line a little light. A terminal page has none.

## A page in the terminal

A page is a tool, not a picture of a command centre. The look belongs to its header, lines, pointer and states.

```text
◆ L E G I O N ═════════════════════════════════════════════════════════

❯ + New session

Sessions ──────────────────────────────────────────────────────────────
  ID     Guardian   Title                     Account    Last activity
  7c1e   River      Fix the login page        codex-a    active just now
  a2f0   Stone      Write the release notes   claude-a   active 2 min ago
  Show all

Legion views ──────────────────────────────────────────────────────────
  Guardians
  Limits
  Status

  Exit
───────────────────────────────────────────────────────────────────────
↑/↓ Move · [Enter] Open · [R] Rename · [P] Pin · [X] Delete · [Esc] Leave
```

| Part | How it looks |
| --- | --- |
| Header | On the first page: amber diamond, cyan name, cyan double line to the edge. Other pages start with their title |
| Title of a section | Bold cyan, then a dark cyan line to the edge |
| List | Aligned columns without boxes, column names in italic |
| Session | Blue ID, cyan Guardian, title as ordinary text, soft green account. The last activity is green within the last hour, then muted |
| Limits | A bar and the number in green, yellow below 25%, red when nothing is left. The reset time is muted. Lines between the groups, no vertical lines |
| Current choice | Amber `❯` and text on a dark blue row |
| Work that runs | Cyan `■`, with a word such as `Running` |
| Review | Violet `⬡`, with a word such as `In progress` |
| Handoff | Cyan `≡`, with a word such as `Saved` |
| Result | Green, yellow or red word |
| `+ New session` | Ordinary text when it is not the current choice. The `+` says that it creates something |
| Side action, such as Back or Show all | Muted. Show all stands below its list, Back and Exit in a group of their own |
| Problem | Red text. `Fix:` is muted and its command is cyan |
| Question to the owner | Amber `❯` and text |
| Keys | One line above them. Keys are muted, their words are ordinary text, and the word of an action that destroys something is red |

The limits in this look:

```text
Limits ────────────────────────────────────────────────────────────────
  Account     5 hours                       Week
  codex-a     ▰▰▰▰▰▰▰▰▰▱  88%  [in 4 hrs]   ▰▰▰▰▰▰▰▱▱▱  73%  [in 5 days]
  ↳ codex-b
  ─────────────────────────────────────────────────────────────────────
  claude-a    ▰▰▰▰▱▱▱▱▱▱  42%  [in 2 hrs]   ▰▰▱▱▱▱▱▱▱▱  18% ❗ [in 3 days]
```

The bar repeats the number beside it. The other columns of the limits look the same.

Commands use the same sections, lists and colours, without the header. A command does not print the mark before its answer, a progress line or an error.

When space is tight, the double line and the bars go first, then the wide letters of the name. After that [lists and tables shrink](console.md#width) as they do today.

JSON holds data only. Files, logs and chat text have the same words and lines without colour.

## Where the look lives

A view says what a value is, such as "account", "running" or "destroys something". One style file gives each role its colour and each part its lines and marks. A page or a command names no colour and draws no line.

So the look is changed in that file. The HTML form of a view uses the same roles with its own styles.

The drawing engine stays the one that exists. For this look it needs:

- the roles above
- a header
- a bar with a filled and an empty part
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
