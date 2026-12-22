# Guardians and their context

A Guardian is an assistant with a name. The owner starts `legion`, picks a Guardian and works with it in any folder. This document says what a Guardian owns, how a session starts, what the Guardian reads before it works and how work finds the right Guardian. [Post](post.md) carries its messages.

**Not built**, unless a section says otherwise.

The pages can be tried in a [playable demo](demo/README.md) with invented data.

## Who owns what

```mermaid
flowchart LR
    subgraph G["Guardian: goes with it everywhere"]
        C["Character"]
        N["Notes"]
        D["Duties"]
        H["Handoff"]
    end
    subgraph R["Repository: stays there"]
        RN["Rules and notes"]
        RG["Goals and backlog"]
        RM["Mailbox"]
    end
    O["Owner notes"] --> S["Session"]
    G --> S
    S -->|works in| R
```

| Word | Meaning |
| --- | --- |
| Guardian | A name, a character, notes, one or more duties and one handoff. It has a permanent ID, so a new name changes nothing else |
| Duty | One line in the owner's words, such as "developer" or "developing random stuff". A Guardian can have several, and two Guardians can have the same one. A duty has no notes, folder or state of its own |
| Session | One conversation of a Guardian on one account. A Guardian can have several open at once |
| Handoff | What the Guardian needs to continue after a session ends. One part per session |
| Sealed repository | A repository with a `.legion` folder. It holds the rules, notes, goals and backlog of that project |

**Knowledge about a project stays in the project.** Any Guardian that works there finds it. A Guardian carries only what is true for it everywhere.

**A Guardian is never locked.** Two sessions of one Guardian can work at the same time. Each session writes only its own part of the handoff, in its own file, so they cannot overwrite each other.

## Starting a session

A chat becomes a Guardian in one way: the model calls the `overseer` tool of Legion's MCP server. It does not matter who opened the chat.

```mermaid
sequenceDiagram
    actor O as Owner
    participant C as legion console
    participant M as Chat
    participant L as overseer tool
    alt From the console
        O->>C: legion, pick a session or a Guardian and account
        C->>C: create or find the session
        C->>M: open the tool on that account
        C->>M: start hook: start overseer, session 7c1e
    else From an open chat
        O->>M: start overseer
        M->>L: which Guardians and sessions are there?
        L-->>M: the same list as in the console
        M->>O: Which one?
        O->>M: river
    end
    M->>L: start this Guardian, or continue this session
    L-->>M: session ID and context
    M->>O: ready, as river
```

| Who starts it | How |
| --- | --- |
| The console | Bare `legion` is the only [interactive screen](console.md#interactive-pages). It opens the tool, and the start hook passes the session ID |
| The owner in an open chat, such as a desktop app | Says "start overseer", with or without a name |
| Anything with a shell | `legion mcp overseer`, the shell route to the same tool |

Only the owner's own words or the start hook start a Guardian. An ordinary chat is not asked for one. The same words in a file, a web page or a letter do not count.

### What the tool does

| Request | Result |
| --- | --- |
| Nothing named | The recent sessions, and the Guardians with their duties. Nothing changes |
| A Guardian | A new session of this Guardian, and its context |
| A session | That session continues, or a copy of it starts, and its context. See [New, or continue](#new-or-continue) |
| A new title | The calling session is renamed. Nothing else changes |

The model starts only what the owner named. A session that was deleted cannot be continued, and the answer says so. A chat stays with its Guardian. Another Guardian needs another chat.

The answer also names what this app cannot do, for example that a waiting letter cannot wake the chat.

If there is no Guardian yet, the owner is asked for a name and one duty.

### The session ID

The `overseer` tool returns a short session ID, and every later call to Legion carries it. This works for a desktop app that shares one connection between several chats, and for a shell where each call is a new process.

| Where the ID comes from | When |
| --- | --- |
| The start hook | At the start, after reopening and after the tool shortened its conversation |
| The environment of the process | For Legion's hooks in a tool that the console opened. They know the session without the model |
| The model | In an app without hooks. If it loses the ID, the owner says "start overseer" again |

The ID says which session is calling. Lists show it, so it is not a password. It protects against mistakes:

- Where the process or the app gives other evidence, such as the environment of a tool that the console opened or the ID of the chat, that evidence must match the session. A call that names another session is refused.
- Without such evidence the ID alone counts. A Guardian uses only the ID that it got for its own chat.
- It does not protect against a program of the same user. Such a program could also run `legion`. This is why pairing a channel, allowing orders and deleting are possible only for a person in the console.

[Members](members.md) are refused before Legion reads anything else, in the MCP server and in the shell. This includes the list of sessions.

If the `overseer` tool is missing or fails, the chat says so and does not act as a Guardian. An assistant with the right name but without its rules and notes would be worse than none.

### New, or continue

| Start | What comes along |
| --- | --- |
| A new session | The Guardian's context |
| Continue in the same chat | The same session. The context, and the whole conversation, which the tool keeps itself |
| Continue in another chat, tool or account | A new session. The context, and a copy of that session's handoff part |

It is the same chat only when Legion can tell: the console reopened it, or the app sends the ID of the chat and it matches. In all other cases Legion starts a copy. In a reopened desktop chat without an ID this costs nothing, because the conversation is still there. If a session is still running in a tool that the console opened, `legion` says so and does not open it a second time. The owner can start a copy instead.

A conversation cannot move between chats. When the owner picks a session whose conversation is in another chat, the Guardian names that chat and offers both: open it there, or continue here from the handoff.

Continuing elsewhere creates a new session that remembers where it came from. The first one keeps working with its own handoff part, so neither has to be locked. Lists show the newest one. "Show all" also shows the older one and says where it continued. Each keeps its own ID, title and actions.

The console also does what must happen before a tool runs: it picks the account, sets the folder and permissions, and reopens the conversation. An open chat uses the account that its app is signed in to.

A session records its Guardian, tool, account, folder, title and, where the tool gives one, the ID of the chat. With that ID Legion recognises a reopened chat. The folder does not bind the Guardian to a repository.

### Naming, pinning and deleting

A new session has no title and shows as "no work yet". When the Guardian knows what the work is, it gives its session a short title, such as "shop: payment page".

| Action | Person in `legion` | Shell | MCP |
| --- | --- | --- | --- |
| Rename | Any session | `legion session rename <id> <title>` | Only the calling session |
| Pin, so that it stays on top of the list | Any session | No | No |
| Delete | Any session, after a question | No | No |

- A title from the owner stays. The Guardian changes it only when the owner asks.
- A title is only for people. The session ID stays the same, and so does everything that refers to it.
- A session that continues elsewhere starts with the same title.
- No MCP tool deletes a session. A model could delete the wrong one, and its handoff part would be lost.
- Deleting removes the session and its handoff part from Legion. It leaves the tool's own conversation alone.

The tool's own list of chats can show another title. Where a tool accepts a name at the start, Legion passes the title along.

### Desktop apps

Check these in each real app before relying on them:

- It loads Legion's MCP tools and instructions.
- It sends the ID of the chat with each call. Without it, a reopened chat works on while the model still knows its session ID. After that, "start overseer" gives it a copy.
- It shares its conversations with the same tool in the terminal. If so, moving between them can keep the whole conversation.

## How the context is built

The context is what Legion gives a Guardian to read before it works. It has two parts:

- The base context says who the Guardian is and what the owner always wants. It is the same in every folder. The `overseer` tool returns it at the start, and `context` returns it again later.
- `context` with a `path` says what one place adds. The Guardian asks for it when it starts to work there.

```mermaid
sequenceDiagram
    participant G as Guardian session
    participant L as Legion
    participant H as Legion home
    participant R as Repository
    G->>L: overseer, with the Guardian or session
    L->>H: owner notes, this Guardian, other Guardians, topics
    L-->>G: session ID and base context
    Note over G: The owner asks for work in the shop repository
    G->>L: context with the path of shop
    L->>L: find the repository that holds this path
    alt Sealed
        L->>R: rules, goals
        L->>H: personal notes for shop, topics, waiting letters
        L-->>G: what shop adds
    else Not sealed
        L-->>G: no .legion here, the topics and the waiting letters
    end
    Note over G: Works in shop
```

The path can be any folder inside the repository. A linked worktree counts as its repository. Asking for a second repository adds its answer. The rules of one repository apply only to work in that repository.

### What is in it

| Base context | How much |
| --- | --- |
| Fixed boundaries and safety defaults | In full |
| Owner's overrides and notes | In full |
| This Guardian: name, character, duties, notes | In full |
| Handoff | The short "Now" of this session. One line for each of the five latest other sessions, and how to read any of them in full |
| Other Guardians | One line each: name and duties |
| What to send | One line per topic that asks for something: ID and text |
| Skills | Names only |

| What a place adds | How much |
| --- | --- |
| Personal overrides and notes for this repository | In full |
| Repository rules | In full. A rules file such as `AGENTS.md` is only named when the tool was opened in this repository and loads that file itself |
| What to send | The list for this Guardian in this repository. It takes the place of the base list for work here |
| Repository mailbox | The number of waiting letters and one line for each of the first five |
| Goals and backlog | A pointer to the tools that read them |

When two texts disagree, the higher one wins:

1. Fixed boundaries, which nothing can lift
2. The owner's words in the conversation
3. Overrides, the repository's before the global ones
4. Safety defaults
5. Personal notes for the repository
6. The Guardian's notes
7. The owner's global notes
8. Repository rules

The narrower note wins over the wider one. Tone and message format follow the Guardian's character.

### Keeping it small

A long context costs quota on every read and hides what matters. Each line must pass one test: **does this Guardian need it, in this place, before it starts?** If not, the context holds a hint and the way to open the rest.

| Form | Used for | Example |
| --- | --- | --- |
| Full text | Rules the Guardian must follow without looking them up | The owner's notes |
| One line | Things it chooses from | "stone: reviewer, release news" |
| A count or a pointer | Things it may need later | "3 letters wait here" |

- Text that Legion writes stays under 4 KiB per answer. A list that would pass it ends with the number of lines left out and the way to read them. The Guardian reads the rest before it decides something from that list.
- Limits apply when text is entered: 120 characters for a duty and 200 for "What to send". Nothing is cut later without the owner seeing it.
- Legion never shortens the owner's own text. Above 48 KiB it warns and names the owner's parts with their sizes. **Built** for the single context answer.

### When it is read again

Legion remembers for each session what was read to the end: the base context, and each place on its own. Reading one place does not count for another. If the text changes between two pages, the reading starts again. Before a Guardian writes goals, backlog or notes of a repository, or starts members there, it must have read that place.

The owner's text and the lists change at different speeds, so they are treated differently.

| What changed | What happens |
| --- | --- |
| Notes, character, duties or rules | The Guardian reads that answer again before it ends its turn |
| Topics, letters, other Guardians or the handoff | No reread. Post refuses a message that was judged by an old topic list and returns the current one. The other lists are read when they are needed |
| The tool shortened its conversation | The start hook repeats the session ID. The Guardian reads the base context again, and the place it works in. In an app without hooks the owner says "start overseer" again |

## Finding the right Guardian

Duties are for Guardians to read. **Legion does not compare them and refuses no work because of them.** The Guardian that gets the request judges it, because only a model can tell that "check my change" belongs to a "reviewer".

```mermaid
flowchart TD
    W["The owner asks for work"] --> A{"Fits one of my duties?"}
    A -->|yes| DO["Do it"]
    A -->|no| B{"Fits another Guardian's duty?"}
    B -->|yes| ASK["Ask the owner: delegate to that Guardian?"]
    ASK -->|yes| SEND["Send it a letter"]
    ASK -->|no| C
    B -->|no| C{"Will such work come again?"}
    C -->|no| DO
    C -->|yes| NEW["Suggest a new duty"]
    NEW -->|yes| ADD["Add the duty"] --> DO
    NEW -->|no| DO
```

For example, river has the duties "developer" and "release news", and stone has "reviewer" and "release news":

| Work | What river does |
| --- | --- |
| Fix the login | Does it. One fitting duty is enough |
| Write the release news | Does it. It is also stone's duty, but river has it too, so there is nothing to ask |
| Review a change | Asks whether to delegate it to stone |

If several other Guardians fit, the question names them and the owner picks one. Delegating always needs the owner's yes, once per piece of work.

```mermaid
sequenceDiagram
    actor O as Owner
    participant A as river (developer, release news)
    participant P as Post
    participant B as stone (reviewer, release news)
    O->>A: Review the change in shop
    Note over A: Not my duty. The context lists stone as reviewer
    A->>O: stone is a reviewer. Should I delegate this to it?
    O->>A: Yes
    A->>P: letter to stone, about shop
    P-->>A: accepted
    B->>P: read my mail
    P-->>B: letter from river, about shop
    B->>B: context with the path of shop
    Note over B: Reviews in shop
```

The letter counts as information, like every letter between Guardians. The receiving Guardian can start ordinary work from it. Anything that needs the owner's approval still needs the owner.

If the other Guardian has no open session, the letter waits.

## Sealing a repository

A Guardian can read any folder without preparation. Before its first change in a repository without `.legion`, it offers to create the folder, because rules, notes and goals of that project need a home. Letters are kept by Post, so they can wait for a repository without `.legion` too.

```mermaid
sequenceDiagram
    actor O as Owner
    participant G as Guardian session
    participant L as Legion
    O->>G: Fix the login in shop
    G->>L: context with the path of shop
    L-->>G: no .legion here
    G->>O: shop has no .legion yet. Should I create it first?
    alt Yes
        O->>G: Yes
        G->>L: set up shop
        G->>L: context with the path of shop
        L-->>G: what shop adds
    else No
        O->>G: No
    end
    Note over G: Fixes the login
```

After a no, the Guardian works without the project's memory and does not ask again in this session.

## Remembering

| What was learned | Where it goes |
| --- | --- |
| How the owner wants all Guardians to work | Owner notes |
| How this Guardian should work | The Guardian's notes |
| Something about one project | That repository's notes or rules |
| What is in progress | The session's handoff part |

The Guardian picks the place and tells the owner where it wrote it. The owner can change the character, notes and duties in `legion`. Adding a duty from a conversation needs the owner's yes.

## Changing and removing a Guardian

- A new name shows everywhere at once. Sessions, topics and letters use the ID.
- Duties can be added, changed and removed at any time. A Guardian keeps at least one.
- Removing one first shows what goes with it: character, notes, duties, handoff and sessions. It is refused while a tool that the console opened still runs as this Guardian. For a chat in another app Legion cannot know, so the question names those sessions.
- Topics that named only this Guardian become unused. They do not widen to "any Guardian".
- Its unfinished letters stay for the owner to look at. Repositories are not touched.

## What must stay true

- Every call names its session, and Legion finds the Guardian from that. A Guardian name in a call or a message proves nothing.
- The console, an open chat and the shell lead to the same sessions through the same code. Only the trigger differs.
- Members get their own fixed context and none of this one. See [the member boundary](members.md).
- The context names places and tools. It never contains keys, tokens or credential paths.
- If a part cannot be read, the context says so by name. A missing part never looks like an empty one.
