# Tool roles, scripts and options

This document says how a tool's skill describes what the tool can do in each role, how Legion calls the skill's code and how the owner's options reach it. [Tools, roles and accounts](tools.md) says what a tool must offer and how to add one.

**Built** means the code does this. **Not built** is approved design. The sections below mark which parts are built.

## The idea

- A tool has one or both roles. An **overseer** talks to the owner in a window. A **member** does one task without a window.
- Each skill supplies the commands for its roles. Legion calls the skill without using the tool name to choose how the command is formed.
- **Not built.** Everything special to a tool lives in its own skill folder. Legion calls the skill's scripts and knows no tool by name.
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

**Built.** `tool.json` has one section for each role. A tool without a section does not have that role. Each section names the script, the options schema and the capabilities. `memberResume` stays, because Legion checks a continued session where the member runs.

**Built.** The overseer's script answers `wake` when the section declares it.

```json
{
  "id": "quill",
  "overseer": {
    "script": "overseer.py",
    "options": "overseer.options.json",
    "capabilities": ["start", "wake"]
  },
  "member": {
    "script": "member.py",
    "options": "member.options.json",
    "capabilities": ["container", "ssh-windows", "ssh-linux", "ssh-macos"]
  }
}
```

A capability says what the tool can do, as a list of words like the [capabilities of a channel](post.md#capabilities). An option is what the owner chooses. A capability is in the manifest only when Legion reads it.

| Role | Capability | Legion uses it to | Without it |
| --- | --- | --- | --- |
| Overseer | `start` | Offer the tool's accounts in `legion` and open a window | The owner opens the tool and says "start overseer" |
| Overseer | `wake` | Tell an idle window about a letter or a message | The window reads it on its next turn |
| Member | `container` | Allow accounts in a container | No containers |
| Member | `ssh-windows`, `ssh-linux`, `ssh-macos` | Allow workers with this system | No such workers |

Every tool with the member role can run on this computer. Legion checks the capability where it offers the action. The launcher and pairing need `start`, a chat that the owner opened needs neither, and a dispatch needs the section `member`. Status and limits show every account. The rest of the manifest, such as sign-in, installation and the plugin, belongs to the tool and not to a role.

### Which tools have which role

| Kind of tool | Overseer | Member |
| --- | --- | --- |
| A command-line tool that can be woken | `start`, `wake` | Yes |
| A command-line tool that cannot | `start` | Yes |
| A tool that only runs a task and exits | No section | Yes |
| A desktop app | `wake` when it has a way, otherwise no capability | No section |

[Antigravity CLI](antigravity.md) has only the member section and no placement capabilities. See [desktop apps](#desktop-apps) for what they still need.

## How Legion finds skills

**Built.** Tools and channels are found in the same way. Legion looks in the skills folder that is packed into its own program:

| Folder `legion-<id>` has | It is |
| --- | --- |
| `tool.json` | A tool |
| `channel.json` | A [channel](post.md#a-channel-from-a-skill) |
| Neither | A skill that only agents read. The tools find it themselves |

The ID in the manifest matches the folder name.

`tools.json` stays as the catalog for installing, updating, checking and removing plugins, here and on workers. Install and update can read it from a version whose files are not on this computer yet. It also names the version of the knowledge plugin. Nothing else finds a tool through it.

Only a local member with [one fixed profile](tools.md#one-fixed-profile) can omit both `configEnv` and `plugin`. It reads the installed package's skills directly and has no catalog entry. **Not built:** such a tool gets its own folder through [an argument](tools.md#a-folder-given-by-an-argument).

## Calling a script

Legion runs the script as its own program with its own Python, using `python -I -X utf8 <script>`. It writes one JSON object to standard input and reads one from standard output. The script gets no sign-in data and no environment beyond what the system needs. It has ten seconds. **Built** for both starts and wake.

A script is one file. It uses only the standard library and pydantic. **Not built:** a tool can [name more packages](skill-programs.md#how-a-tool-runs).

| Script | Call | Question |
| --- | --- | --- |
| `member.py` | `start` | **Built.** Which command line does this task? |
| `overseer.py` | `start` | **Built.** Which command line opens this window? |
| `overseer.py` | `wake` | **Built.** Can this window be told that something arrived? |

A script that ends with an error refuses the call. The first line of its error text is the reason. After a refused start, nothing is started.

When an old chat cannot be continued, a new one opens. After a refused wake, the letter waits.

The answer holds arguments for the tool's own program. Legion chooses the program, the folder it starts in and its environment, and handles sign-in, Foundry and time limits.

`legion run` starts a tool with the owner's own words and the words that carry the launch ID. It calls no role script, and options do not apply.

### A member starts

```json
{"call": "start", "run": "/abs/run", "model": null, "effort": null, "resume": null, "options": {}, "writable": ["/abs/run/repo", "/abs/run/out", "/abs/run/tmp"], "readable": []}
```

| Field | Means |
| --- | --- |
| `run` | The folder of this run, resolved for local starts |
| `model` | The chosen model, or `null` for the tool's own default |
| `effort` | The reasoning effort for this dispatch. With `null`, pass no flag so a new session uses the account default and a resumed session keeps its own setting. |
| `resume` | The tool's own ID of the session to continue, or `null` |
| `options` | The [owner's choices](#options) for members of this tool |
| `writable` | The [writable places](safety.md#the-places-a-member-writes) for local limits. A container or worker gets `null` |
| `readable` | Extra folders available for reads in local limits. A container or worker gets `null` |
| `member_skills` | Member and tool skill folders in a container image or in the installed Legion package for local tools without a plugin |

Names inside the run folder are fixed:

| Name | Holds |
| --- | --- |
| `brief.md` | The task |
| `repo` | The member's own copy of the repository. The program starts here |
| `out/report.md` | The report |
| `out/commit.md` | The commit message from a Limited build |

`run` is written for the computer where the member works, which can be a container or a worker with another system. The script joins the names in the form of that path: a path that starts with `/` uses `/`, any other is a Windows path. It opens none of them.

```json
{"args": ["exec", "-C", "/abs/run/repo", "-o", "/abs/run/out/report.md.last.md", "-"], "stdin": "brief", "fallback": "last"}
```

| Field | Means |
| --- | --- |
| `args` | The command line without the program |
| `stdin` | `brief` sends the task to standard input. `none` sends nothing |
| `fallback` | `report` makes the report the only answer. A missing or empty report fails the run even on exit 0. **Not built:** a [notice](tools.md#a-notice-from-the-output) from the tool's output, such as refused actions, stands below the result of a done or failed run. `stdout` keeps the end of the printed output as a fallback and `last` keeps `out/report.md.last.md`. |
| `session` | The same ID when it continues a session. On a new run only for a tool with `memberResume`, which lets the script choose the ID |
| `limited` | `true` tells Legion to provide the cache and run temp environment, add the Limited instructions to the brief and commit build changes after the process tree stops. Defaults to `false` |
| `minimum_version` | Optional minimum version for a Limited local start. Legion checks the selected executable using the tool's `versionBanner` |
| `check` | Optional argument list for the tool's own program on a local start. It runs a harmless command with the same limits, checkout and environment, with a 30-second timeout. If it fails, its reason is reported and the member never starts |

### A window opens

**Built.**

```json
{
  "call": "start",
  "profile": "/abs/profile",
  "thread": null,
  "name": "River · shop",
  "arguments": [],
  "prompt": "start overseer",
  "options": {}
}
```

| Field | Means |
| --- | --- |
| `profile` | The folder of the account, on this computer |
| `thread` | The tool's own ID of the chat to continue, or `null` when there is no chat to continue |
| `name` | A name for the window, today the Guardian and the folder. A tool that cannot show one ignores it |
| `arguments` | Words that the owner added to the command |
| `prompt` | The first message |
| `options` | The [owner's choices](#options) for overseers of this tool |

```json
{"args": ["--session-id", "<id>", "--name", "River · shop", "start overseer"], "thread": "<id>"}
```

`args` is the whole command line without the program, in the order that the tool needs. `thread` is the ID that this window will have, or `null` when the tool chooses it later.

The chat was continued only when the answer has the same ID. When the old chat cannot be continued, the script answers with another ID or `null`. The owner's session keeps its title and handoff, and Legion says that a new chat starts. Legion replaces the old ID once the window opens with a chosen ID, or when the start hook reports an ID for that window. Waking uses the ID of the open window.

Legion asks before it saves a new Guardian or records the conversation. Legion adds the words that carry the launch ID in front.

### Something arrived

**Built.**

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
    alt the script can signal by itself
        S->>T: Signal
        S-->>L: woken
    else the tool has a command
        S-->>L: args
        L->>T: Run the command with the account
    else no way
        S-->>L: not woken
        Note over T: Reads the letter on its next turn
    end
```

- [Post](post.md#which-session-gets-the-notice) calls `wake` with the window and a pointer to the letter. The tool decides how to deliver the pointer.
- Legion asks for one registered window of a session at a time, in the order of its conversations, and stops at the first signal. It does not ask for a window whose chat ID it does not know yet.
- The letter is saved before the call. Legion logs failed wake attempts and skips windows that cannot be woken. It proceeds to the next eligible window and never retries a signal to the same window for that letter.
- The tool decides when a busy window reads the message: after the present step or at the end of the turn.

How a tool is woken is private to its skill, and the design of each tool describes it: [Claude Code](claude-code.md#waking), [Codex](codex.md#waking), [Copilot CLI](copilot-cli.md#waking). This document asks only for the result:

- The message reaches the chat with this ID and no other chat. When two windows show the same chat, one of them is enough.
- No member gets it.
- `woken` is true only when the script could give a signal.
- The way is tried with the real tool before its skill declares `wake`, and again on the next release.

Hooks and extensions have their source in the skill. The generator copies them to the place where the tool looks for them. A hook that runs as a script uses only the standard library, because it does not run with Legion's Python. Close and reopen a window after an update to load the current hooks or extension. If a signal is missed, the letter waits for the next turn.

## Options

Options belong to a tool and a role. They are the same for every account of that tool, in every place. The choices for overseers and members are independent.

### In the skill

**Built.** Each script has a pydantic class for its options, `MemberOptions` or `OverseerOptions`. Every member tool declares `mode`. An overseer class can be empty. A new option changes the script for that role:

```python
class MemberOptions(BaseModel):
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="What a member may do on this computer.")


def start(request: dict, options: MemberOptions) -> dict:
    rights = LIMITS if options.mode == "Limited" and request["writable"] is not None else FULL_ACCESS
    ...
```

- An option is a choice from a list or a switch. Other kinds are added when a tool needs one.
- It has a default, a title and one line that says what it does. The choices are the words that the owner reads.
- The [member mode](safety.md) has the same name, values and Full access default for every tool. The owner sets it for all tools or, with Custom, for each one on the Options page.
- The generator makes the JSON schema file from the class. The manifest names the file. A check fails when they differ. [Channel options](post.md#add-a-channel-skill) use the same generator.
- A schema option is offered on every system.
- On the owner's computer Legion reads the schema file. It does not load the class to draw the page or to check a value. When it cannot read the file, the page shows no options and a start passes none. The script then uses its defaults.

### On the way to the script

```mermaid
flowchart LR
    A["Schema of the skill"] --> C["Options JSON"]
    B["Owner's saved choices"] --> C
    C --> D["Script of the same skill"]
    D --> E["Command line"]
```

**Built.** Legion takes each option of the schema with the owner's choice, or the default without one. The script checks the JSON with its class. The same choices give the same words for the options on the command line. No model takes part. A wrong `tool_options` structure is reported like any other settings error.

The owner changes options on the [Options page](visual-identity.md#options). There is no command and no MCP tool for it. Legion keeps the choices in `tool_options` in `personalisation.json`:

```json
{"tool_options": {"member": {"quill": {"mode": "Limited"}}, "overseer": {"quill": {"compact": true}}}}
```

Only per-tool choices that differ from the default are saved. The global `member_mode` supplies `mode` for local members whose schema offers it. A save changes one option on the settings as they are then, so two open windows keep each other's changes. A new choice counts from the next start, also for a run that continues an old session. Open windows and running members keep theirs.

After an update a saved choice can lose its meaning. An option that is gone is left out. For a value that is no longer allowed Legion uses the default, and the Options page says so. The next save of an option of the same tool and role removes such entries. Member `mode` uses the shared names `Full access` and `Limited`. A different saved value is a settings error.

### Places

**Built.** A container and a worker have no options of their own. A member there gets the saved per-tool options. The script runs on this computer and only its command line travels, so the options need nothing on the worker.

## Desktop apps

The owner opens the app and says ["start overseer"](guardians.md#starting-a-session) in a chat. This makes the chat a Guardian. **Built** for any open chat that has Legion's tools. Whether an app loads them is [checked in each app](guardians.md#desktop-apps). Legion does not open the app and needs no `start`.

A skill for a desktop app has only the section `overseer`. Until the points below are solved, nothing tells such a chat about a letter. It sees its letters when it reads `inbox` or its context.

To wake the chat of an app, these are missing:

- **Which app.** Legion must recognise the app and not take it for the command-line tool with a similar name.
- **Which chat.** Legion must learn the app's own ID of the chat when the chat becomes a Guardian.
- **Which account.** Such a chat has no account in Legion. `wake` can work without one when the script gives the signal itself. A command needs an account.
- **Who is asked.** Post looks only at windows that Legion opened. It must also look at the saved chats.
- **A way in.** The app must hear a message from outside. This is tried with each app.

To describe an app at all, the manifest must also allow a tool without a program, profile folder, sign-in and installation of its own. Today every tool needs them, and [two tools cannot share them](tools.md#can-i-add-this-tool).

The two role sections, the three calls and the options stay the same for an app.

## What stays inside Legion for now

The rule of JSON only holds for the role scripts. These parts of a skill still run inside Legion's own program and use its classes. They work and are separate steps:

- `limits.py` and the reader of a member's output
- `account.py` supplies profile settings, plugin checks, Foundry, the words that carry the launch ID, launch modes for overseer tools and the reader of a session ID from tool output.

## What must stay true

- Adding a role or an option to a tool changes only files of that skill and generated files. For a new command-line tool on this computer this holds too. A new tool on workers or in containers still needs [shared lists](tools.md#the-boundary), and an app needs [more](#desktop-apps).
- Shared code does not know how a tool is woken or which options it has.
- A failed or missing `wake` loses no letter.
- A member gets no new way to reach Legion. The [member boundary](members.md) stays.
- **Built.** The example tool of the tests has both roles and one option for each. The tests follow each choice from the page to the command line. The guide also has a member-only example and an overseer-only example with `start` and `wake`.
