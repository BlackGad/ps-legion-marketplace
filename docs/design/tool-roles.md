# Tool roles, scripts and options

This document says how a tool's skill describes what the tool can do in each role, how Legion calls the skill's code and how the owner's options reach it. [Tools, roles and accounts](tools.md) says what a tool must offer and how to add one.

**Built** means the code does this. **Not built** is approved design. Except where a part says Built, everything here is not built.

## The idea

- A tool has one or both roles. An **overseer** talks to the owner in a window. A **member** does one task without a window.
- Everything special to a tool lives in its own skill folder. Legion calls the skill's scripts and knows no tool by name.
- Legion and a role script share only JSON. The script imports nothing from Legion or from another skill. Some [other code of a skill](#what-stays-inside-legion-for-now) still runs inside Legion.
- A script forms the command line. Legion starts it, so starting, stopping, logs and time limits have one home for every tool and place.

```mermaid
flowchart LR
    subgraph skill["Skill of one tool"]
        M["tool.json"]
        O["overseer.py"]
        B["member.py"]
        S["options schemas"]
    end
    Owner -->|chooses| P["Options page"]
    S --> P
    P --> V["Saved choices"]
    V --> L["Legion"]
    M --> L
    L <-->|JSON| O
    L <-->|JSON| B
    L -->|starts| T["The tool"]
```

## The manifest

`tool.json` has one section for each role. A tool without a section does not have that role. The sections replace the list `roles` and the fields `overseerArgs`, `overseerNameArgs`, `inboxQueueArgs`, `hooks.letterWake`, `install.container` and `install.sshSystems`. `memberResume` stays, because Legion checks a continued session where the member runs.

```json
{
  "id": "codex",
  "overseer": {
    "script": "overseer.py",
    "options": "overseer.options.json",
    "capabilities": {"start": true, "wake": true}
  },
  "member": {
    "script": "member.py",
    "options": "member.options.json",
    "capabilities": {"container": true, "ssh": ["windows", "linux", "macos"]}
  }
}
```

A capability says what the tool can do. An option is what the owner chooses. A capability is in the manifest only when Legion reads it:

| Role | Capability | Legion uses it to | Without it |
| --- | --- | --- | --- |
| Overseer | `start` | Offer the tool's accounts in `legion` and open a window | The owner opens the tool and says "start overseer" |
| Overseer | `wake` | Tell an idle window about a letter or a message | The window reads it on its next turn |
| Member | `container` | Allow accounts in a container | No containers |
| Member | `ssh` | Allow workers with these systems | No workers |

Every tool with the member role can run on this computer. Legion checks the capability where it offers the action. The launcher and pairing need `start`, a chat that the owner opened needs neither, and a dispatch needs the section `member`. Status and limits show every account. The rest of the manifest, such as sign-in, installation and the plugin, belongs to the tool and not to a role.

### Which tools have which role

| Kind of tool | Overseer | Member |
| --- | --- | --- |
| A command-line tool, such as Claude Code, Codex or Copilot CLI | `start`, `wake` | Yes |
| A command-line tool without a way to wake it | `start` | Yes |
| A tool that only runs a task and exits | No section | Yes |
| A desktop app | `wake` when it has a way, otherwise no capability | No section |

See [desktop apps](#desktop-apps) for what they still need.

## How Legion finds skills

Tools and channels are found in the same way. Legion looks in the skills folder of its own installed plugin:

| Folder `legion-<id>` has | It is |
| --- | --- |
| `tool.json` | A tool |
| `channel.json` | A [channel](post.md#a-channel-from-a-skill) |
| Neither | A skill that only agents read. The tools find it themselves |

The ID in the manifest matches the folder name. **Built** for channels. Tools are found through the generated list `tools.json`.

`tools.json` stays as the catalog for installing, updating, checking and removing plugins, here and on workers. Install and update can read it from a version whose files are not on this computer yet. It also names the version of the knowledge plugin. Nothing else finds a tool through it.

Legion uses the skills that are packed into its own program. Each account has a copy of the same skills in its plugin. There the agent reads the texts and the tool runs the hooks. An update renews both.

## Calling a script

Legion runs the script as its own program with its own Python: `python -I -X utf8 <script>`. It writes one JSON object to standard input and reads one from standard output. The script gets no sign-in data and no environment beyond what the system needs. It has ten seconds. **Built** for the member's script, today `plan.py`.

A script is one file. It uses only the standard library and pydantic.

| Script | Call | Question |
| --- | --- | --- |
| `member.py` | `start` | Which command line does this task? |
| `overseer.py` | `start` | Which command line opens this window? |
| `overseer.py` | `wake` | Can this window be told that something arrived? |

A script that ends with an error refuses the call. The first line of its error text is the reason. After a refused start, nothing is started. After a refused wake, the letter waits.

The answer holds arguments for the tool's own program. Legion chooses the program, the folder it starts in and its environment, and handles sign-in, Foundry and time limits.

`legion run` starts a tool with only the owner's own words. It calls no script, and options do not apply.

### A member starts

```json
{"call": "start", "run": "/abs/run", "model": null, "resume": null, "options": {}}
```

| Field | Means |
| --- | --- |
| `run` | The folder of this run |
| `model` | The chosen model, or `null` for the tool's own default |
| `resume` | The tool's own ID of the session to continue, or `null` |
| `options` | The [owner's choices](#options) for members of this tool |
| `member_skills` | Only in a container: the folders with Legion's skills |

Names inside the run folder are fixed:

| Name | Holds |
| --- | --- |
| `brief.md` | The task |
| `repo` | The member's own copy of the repository. The program starts here |
| `out/report.md` | The report |

`run` is written for the computer where the member works, which can be a container or a worker with another system. The script joins the names in the form of that path: a path that starts with `/` uses `/`, any other is a Windows path. It opens none of them.

```json
{"args": ["exec", "-C", "/abs/run/repo", "-o", "/abs/run/out/report.md.last.md", "-"], "stdin": "brief", "fallback": "last"}
```

| Field | Means |
| --- | --- |
| `args` | The command line without the program |
| `stdin` | `brief` sends the task to standard input. `none` sends nothing |
| `fallback` | What Legion takes when there is no report: `report` for none, `stdout` for the printed text, or `last` for the file `out/report.md.last.md` that the tool wrote |
| `session` | The same ID when it continues a session. On a new run only for a tool with `memberResume`, which lets the script choose the ID |

### A window opens

```json
{
  "call": "start",
  "profile": "/abs/profile",
  "thread": null,
  "name": "River · shop",
  "arguments": [],
  "channel": {"arguments": [], "separator": null},
  "prompt": "start overseer",
  "options": {}
}
```

| Field | Means |
| --- | --- |
| `profile` | The folder of the account, on this computer |
| `thread` | The tool's own ID of the chat to continue, or `null` for a new one |
| `name` | A name for the window. A tool that cannot show one ignores it |
| `arguments` | Words that the owner added to the command |
| `channel` | What the [channel's skill](channels.md) needs on the command line for this tool |
| `prompt` | The first message |
| `options` | The [owner's choices](#options) for overseers of this tool |

```json
{"args": ["--session-id", "<id>", "--name", "River · shop", "start overseer"], "thread": "<id>"}
```

`args` is the whole command line without the program, in the order that the tool needs. `thread` is the ID that this window will have, or `null` when the tool chooses it later.

The chat was continued only when the answer has the same ID. When the old chat cannot be continued, the script answers with another ID or `null`. The owner's session stays the same with its title and handoff, and Legion says that a new chat starts. The old ID is replaced only after the window has opened, and the window is not woken under the old ID.

Legion asks after it has admitted the channels, and before it saves a new Guardian or records the conversation. The step of pairing that still needs a key opens no window and asks nothing. Legion adds the words that carry the launch ID in front.

### Something arrived

```json
{"call": "wake", "profile": "/abs/profile", "launch": "<launch id>", "thread": "<id>", "message": "A letter arrived. Read it with inbox and take it before working."}
```

The script gives one of three answers:

| Answer | Means |
| --- | --- |
| `{"woken": true}` | The script gave the signal. Nobody confirms that the window heard it |
| `{"args": ["queue", "--thread", "<id>", "--message", "…"]}` | Legion runs this command with the account. Exit code 0 means that the signal was given |
| `{"woken": false}` | This window cannot be told now |

```mermaid
sequenceDiagram
    participant P as Post
    participant L as Legion
    participant S as overseer.py
    participant T as Window
    P->>P: Save the letter
    P->>L: Which windows does it concern
    L->>S: wake
    alt the tool watches a file
        S->>T: Change its file
        S-->>L: woken
    else the tool has a command
        S-->>L: args
        L->>T: Run the command with the account
    else no way
        S-->>L: not woken
        Note over T: Reads the letter on its next turn
    end
```

- [Post](post.md#which-session-gets-the-notice) and the [listener of a channel](channels.md#queue-and-wake) call the same `wake`. They choose the window and the message, which only says where to read. They know no file, command or hook of a tool.
- Legion asks for one window of a session at a time, in the order of its conversations, and stops at the first signal. It does not ask for a window whose chat ID it does not know yet.
- The letter is saved before the call. A wake that fails is noted in the service log and not repeated.
- The tool decides when a busy window reads the message. Claude Code and Copilot read it after the present step, Codex at the end of the turn.

How each tool is woken is private to its skill:

| Tool | Its way |
| --- | --- |
| Claude Code | A start hook of its own makes a small file for this window in the account's folder and tells Claude Code to watch it. `wake` writes to the file. A second hook gives the message to the model |
| Copilot CLI | Its extension makes and watches such a file and hands the message to the open session |
| Codex | Its own queue command |

The rules for such a file:

- Its name has the launch ID, so two windows of one chat do not share it.
- `wake` writes the chat ID and the message into it. The hook or extension passes the message on only when the chat is its own.
- `wake` does not create the file. Without it the answer is `{"woken": false}`.
- Members, pairing and windows that Legion did not open have no file.
- The skill removes the file when the window closes. After a crash a few bytes stay, and nothing reads them.

Hooks and extensions have their source in the skill. The generator copies them to the place where the tool looks for them. A hook uses only the standard library, because it does not run with Legion's Python. A window that stays open during an update keeps its old hook. If its letters no longer wake it, they wait for its next turn.

A separate start hook that names the file is not tried yet with the real Claude Code. This comes first when it is built.

## Options

Options belong to a tool and a role. They are the same for every account of that tool, in every place. The choices for overseers and members are independent.

### In the skill

Each script has one pydantic class for its options, `OverseerOptions` or `MemberOptions`. The class exists even when it is empty. An empty class changes nothing about how the tool starts. So a new option changes this one file of this one skill:

```python
class MemberOptions(BaseModel):
    mode: Literal["safer", "full rights"] = Field("safer", title="Mode", description="What a member may do on this computer.")


def start(request: dict, options: MemberOptions) -> dict:
    rights = FULL_RIGHTS if options.mode == "full rights" else SAFER
    ...
```

- An option is a choice from a list or a switch. Other kinds are added when a tool needs one.
- It has a default, a title and one line that says what it does. The choices are the words that the owner reads.
- An option about rights has the most careful choice that works as its default. When the first one arrives, it changes accounts that work without questions today. That release says so and first settles what the option does in a container and on a worker. A choice that cannot be kept there refuses the start. It never gives wider rights.
- The generator makes the JSON schema file from the class. The manifest names the file. A check fails when they differ.
- On the owner's computer Legion reads the schema file. It does not load the class to draw a page or to check a value. When the file is missing or damaged, the tool does not start.

### On the way to the script

```mermaid
flowchart LR
    A["Schema of the skill"] --> C["Options JSON"]
    B["Owner's saved choices"] --> C
    C --> D["Script of the same skill"]
    D --> E["Command line"]
```

Legion takes each option of the schema with the owner's choice, or the default without one. The script checks the JSON with its class. The same choices give the same words on the command line. No model takes part.

The owner changes options on the [Options page](visual-identity.md#options). There is no command and no MCP tool for it. A new choice counts from the next start, also for a run that continues an old session. Open windows and running members keep theirs.

Legion saves only choices that differ from the default, in `tool_options` in `personalisation.json`:

```json
{"tool_options": {"member": {"codex": {"mode": "full rights"}}}}
```

After an update a saved choice can lose its meaning. An option that is gone is left out. For a value that is no longer allowed Legion uses the default, and the Options page says so. The entry goes away when the owner next saves an option.

### Places

A container and a worker have no options of their own. A member there gets the same options as on this computer. The script runs on this computer and only its command line travels, so the options need nothing on the worker.

## Desktop apps

The owner opens the app and says ["start overseer"](guardians.md#starting-a-session) in a chat. This makes the chat a Guardian. **Built.** Legion does not open the app and needs no `start`.

A skill for a desktop app has only the section `overseer`. Until the points below are solved, such a chat reads its letters on its next turn.

To wake the chat of an app, these are missing:

- **Which app.** Legion must recognise the app and not take it for the command-line tool with a similar name.
- **Which chat.** Legion must learn the app's own ID of the chat when the chat becomes a Guardian.
- **Which account.** Such a chat has no account in Legion. `wake` can work without one when the script gives the signal itself. A command needs an account.
- **Who is asked.** Post looks only at windows that Legion opened. It must also look at the saved chats.
- **A way in.** The app must hear a message from outside. It is not known yet whether the Codex app hears `codex queue`.

To describe an app at all, the manifest must also allow a tool without a program, profile folder, sign-in and installation of its own. Today every tool needs them, and [two tools cannot share them](tools.md#can-i-add-this-tool).

The two role sections, the three calls and the options stay the same for an app.

## What stays inside Legion for now

The rule of JSON only holds for the role scripts. These parts of a skill still run inside Legion's own program and use its classes. They work and are separate steps:

- `limits.py` and the reader of a member's output
- the account part of today's `plan.py`: profile settings, plugin checks, Foundry, the words that carry the launch ID, the lists of launch modes for `legion run` and the reader of a session ID. When both role scripts exist, this rest is named `account.py`
- the [part of a channel skill](post.md#a-channel-from-a-skill), which works with streams of files

## What must stay true

- Adding a role or an option to a tool changes only files of that skill and generated files. For a new command-line tool on this computer this holds too. A new tool on workers or in containers still needs [shared lists](tools.md#the-boundary), and an app needs [more](#desktop-apps).
- Shared code does not know how a tool is woken or which options it has.
- A failed or missing `wake` loses no letter.
- A member gets no new way to reach Legion. The [member boundary](members.md) stays.
- The example tool of the tests has both roles and one real option. The tests follow the option from the page to the command line. One more example has only `overseer` with `wake`, and one has only `member`.
