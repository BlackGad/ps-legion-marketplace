# Checks and repairs

A person who has never seen Legion's files gets through an update and the first start without opening a file or typing a repair command. Legion repairs what it safely can, asks one question for the rest and opens the right page when only a person can help.

This document is for people who build a feature that can break. It says how Legion notices a problem, who repairs it and what the owner sees. [Commands and answers](commands.md) owns the commands, and [Console output](console.md) owns how a page is drawn.

**Built** means the code does this. **Not built** is approved design.

## Who repairs what

Every problem belongs to one of three classes. Take the first class whose conditions are all true.

| Class | Conditions | Example |
| --- | --- | --- |
| **Just do it** | Legion wrote the thing itself. The owner loses nothing they typed or still need, or a copy is kept. Nothing is installed or sent, and no quota is used | A setting that Legion has retired stands in the settings |
| **Ask once** | The repair installs or replaces a program, gives up letters or run records, or replaces damaged settings. All waiting repairs share one question | The settings file is damaged |
| **Only a person** | It needs a sign-in, a key, an approval, a security decision or words that only the owner knows. A link that Legion refuses on purpose belongs here too | An account is signed out |

If you are unsure between two classes, take the later one. Legion removes retired settings, writes missing notes again and rebuilds a missing [tag record](coordination.md#head-log-and-file-table) when the roadmap files are committed.

## From a problem to its repair

```mermaid
flowchart TD
    C["An owner command starts"] --> H["Repair the home:<br/>just do it"]
    H --> L["One line for each repair"]
    H --> W["The command works with the home"]
    W --> S["Status checks each part"]
    S --> Q{"What is left?"}
    Q -->|"Nothing"| N["No extra line"]
    Q -->|"Ask once"| R["Repair row"]
    R --> I["legion install:<br/>one plan, one question"]
    Q -->|"Only a person"| P["Opens the page or question<br/>that solves it"]
    P --> S
```

- `legion status` is the one check. `legion install` is the one repair command. There is no third command to know.
- The check itself only reads. Owner commands try to repair the home first. Coding-tool hooks and the MCP server leave out retired settings as they read. A dry run repairs nothing.
- No repair adds a new refusal. If a repair is not possible, the rest of Legion works as far as it can.

**Built.** The repair of retired settings before an owner command, the checks of Status, and the shared Repair row on Start and Status.

### An update from an older home

The old release runs the update. It knows nothing about the rules of the new one, so the new release does the repair when it first meets the home.

```mermaid
sequenceDiagram
    participant O as Owner
    participant A as Old release
    participant N as New release
    participant H as Legion home
    O->>A: legion update
    A->>N: puts the new command in place
    O->>N: legion
    N->>H: finds a retired setting
    N->>H: copies the file, then removes the setting
    N-->>O: Start, with one line about it
    O->>N: New session
    N-->>O: the session opens
```

**Built.** The new release reads the settings with retired paths left out and removes those entries after keeping a copy.

If the installed release cannot read the home at all, its own `legion update` cannot help. The [install line](../reference.md#install) downloads the new release and runs that release's `legion install`, so the repair must work there too.

If the launcher or its Python packages are damaged after a failed or interrupted replacement, the bootstrap also accepts `-Update` in PowerShell or `--update` in macOS and Linux shells. It runs from its own environment and checks that the installed launcher runs even when uv reports the current version. If the installed service command cannot answer, the bootstrap checks the service's existing lock. A running service still protects the installation.

## Where the code lives

### Checks

**Built.** A check is a small function in `services/status/`. It reads local facts and adds an `Issue` with a `code`, the `item` it stands at and a `message`. It has a `fix` only when Legion knows one. The page, the text, JSON and Legion's tools use the same [list of issues](console.md#problems-and-their-fixes).

- `Checks.repair` adds a problem with a command that fixes it. `Checks.manual` adds one that needs a person.
- A check that fails becomes a problem without a `fix`, and Enter checks again. It does not stop the other checks.
- A check starts no coding CLI and contacts no worker.
- **Not built.** No problem sends the owner to a file. Today some open a page that only says which file to change.
- **Not built.** Status does not say when the Legion plugin of an account is missing, off or old.

### Repairs

| Class | Where it lives | State |
| --- | --- | --- |
| Just do it, for the home | One function that `select_home` in `cli/_command_context.py` calls for owner commands | **Built** for retired settings |
| Just do it, for one session, run or repository | Where that file is read. The roadmap tag record in `services/strategy/_activity.py` is the example | **Built** for that record |
| Ask once | A `Step` in the plan of `legion install`, in `services/lifecycle/`. It shares the plan, the question, the dry run and the result line | **Built** for plugins, missing or damaged settings, account profiles, knowledge and the command. **Not built** for the letter store, the run history and an old `~/.legion/channels` |
| Only a person | The action of its issue on the Status page | **Built** for sign-in, channels and a Guardian without an identity record. The Guardian question asks for its duty and uses the name from its profile |

The repair of the home is quick. It opens no connection, starts no tool and makes no install plan. A second run finds nothing to do and prints nothing. It does nothing in a member session.

**Built.** `install`, `uninstall` and `update` read their flags before choosing the home so dry runs skip repairs.

### Tools and channels

Legion's own code names no single tool or channel. A skill brings the facts, and Legion checks, asks and draws.

| Skill | What it gives | State |
| --- | --- | --- |
| Tool | `tool.json` names the sign-in file, the plugin listing and the words for approving hooks. `account.py` describes the entries that an account profile needs, and install repairs them | **Built** |
| Channel | The program reports a lost connection with [`problem`](skill-programs.md#the-contract-through-the-pipe). The channel's own page shows its reason | **Built** |
| Channel | Status shows the same reason and opens that channel's page | **Built** |

The reason that a skill gives is one plain sentence without keys or raw answers from the provider.

## What the owner sees

**Built.** Status offers **Check again** when a retired setting is still present. The action tries the home repair again before reading Status. The shared **Repair** row includes damaged settings, unfinished command replacement, missing saved PATH on Windows and knowledge repairs. Start takes it from the background Status read. A failed uninstall has its own message. A completed install clears an earlier update or uninstall failure. If the packaged tool descriptions are unreadable, Status and install give the install line. The bootstrap checks the installed command's tool descriptions and can replace a damaged copy on the same release. The installed command reports an older running service and offers **Restart** when login start is available. Otherwise it explains how to restart the service by hand.

**After a repair**, one line says what was wrong, what Legion did and what is left to do. It stands on Start. Other commands print it to standard error, so an answer in JSON stays whole.

```text
Legion removed the old channel settings and kept a copy. To connect Telegram again, open Channels.
```

**When a local check finds something that needs install approval**, Start and Status show one Repair row. Enter leaves the page and runs `legion install`, which shows one plan and asks once. Leaving the page lets command replacement finish.

```text
❯ Repair      2 things need your yes
```

**When something needs a person**, Status shows it at its item with the word for what Enter does.

```text
❯ ● claude-b        this computer   0.55.0   Signed out      Sign in
```

**When a repair of the home fails**, the settings stay as they were and Legion removes the copy for that attempt. The next owner command tries again. Status reports a retired setting it can still see in the file.

```text
  Settings    An old setting is still in the file
```

When nothing is wrong, none of these lines appear. [Status](visual-identity.md#status) shows the health of Legion. The [dashboard](dashboard.md) shows the work: it can say that something is not known, but it shows no raw repair text.

## Copies

**Built** for settings and a damaged knowledge registry. Copies go to `~/.legion/backup`. There is no repair log. Time-stamped copies have no limit, and `legion uninstall --purge` removes the folder with the rest of the home. Install asks before moving the damaged registry aside and creating a new wiki list. The wiki folders stay. Update points a damaged wiki list to Status and still prepares missing hub files, the pointer or Git history.

**Settings. Built.** A successful save copies the newest valid settings to `personalisation.last-good.json`. An owner command can seed this copy from an existing valid file. Creating a missing file preserves an existing copy. Copy failure leaves the save or command available. Install removes only unknown entries when the remaining settings have a valid shape. Unknown tools or workers keep their own issues and prevent the result from becoming the last good copy. The plan names the resulting local member access when there is no saved choice. For other damage or a missing file, it offers the last good copy with its date, accounts and access. With a missing file and a usable copy, Start and Status offer Repair in place of first-account guidance. If the file is damaged and there is no usable copy, the plan offers defaults with first setup's access choice. After a successful reset, Legion refreshes the rolling copy if it still matches the damaged copy found when planning. Install keeps damaged files under a time-stamped name before replacing them. A file using a newer settings format needs a newer Legion release.

Status can read a healthy knowledge hub through a link. Install requires a regular hub path for repairs that write.

- A copy contains the whole file and is private to the owner.
- If the settings path is a link, Legion repairs nothing.

**Letter store and run history. Not built.** The planned `legion install` step moves a store aside when its damage or different format is confirmed. A busy store stays in place.

- The question says what is given up, for example "12 open letters", if Legion can count it.
- Install stops the service, checks again and moves the whole store. If a member still runs or the state is unclear, it moves nothing and says so.
- A store of another format without waiting letters needs no repair. **Built.** Post [starts fresh](post.md#saving-a-letter) by itself and keeps no copy.

**Keys.** Sign-in files, the system safe and the key of the service are never copied. An old `~/.legion/channels` folder may hold keys, so Legion does not read, copy or move it. **Not built.** Offering to delete the folder with the other repairs that need a yes.

## Proofs that use a function

A check reads files and states. A proof uses the function and looks at the result. For example, Post can be ready while no letter arrives.

| Proof | What it does | When | State |
| --- | --- | --- | --- |
| Post | Writes a letter, reads it back and takes the write back | On request | **Built** |
| Start hook | Runs the packaged hook for a Guardian session in an empty home and expects that session's call ID | On request | **Built** |
| Legion's tools | Starts the installed `legion mcp` on an empty home, lists the tools and calls `status` | On request | **Built** |
| Channel message | Sends one visible test message | On request | **Built** on the channel's page |
| Live sign-in | Reads the account's quota. An unknown reading or a local provider leaves the sign-in unverified | On request | **Built** as a quota reading, `legion limits` |
| Member run | Gives one tiny task to a member of each chosen account | On request | **Not built** |

The first three stay on this computer, use no quota and send nothing to anyone. They run only on request, with `legion status --test`; `legion install` and `legion update` run none and end with a line that names it. The result is shown there. Nothing runs in the background and nothing is stored. A proof uses a launch of its own, touches no real session and leaves no trace that a person, a Guardian or a channel can see, also when it is interrupted. It starts no container engine.

**Built.** `reports/_proofs.py` holds the three proofs, and `mcp/proof.py` the client for the tools server. The tools are those of the launcher in uv's tool folder. Another `legion` that comes first on PATH is named in the line.

- **Post** is proved inside the running service (`Letters.prove`), on the real index, in a transaction that is always rolled back; the pack is read outside it. A killed proof leaves at most a pack without a letter, which the next start removes. A service that is starting gets up to ten seconds. A stopped or silent service is a failed proof, and a running service without the test must be restarted.
- **The hook and the tools** use a temporary home that is removed afterwards. A killed proof can leave that folder among the system's temporary files.
- A failed proof shows a fixed sentence and the step that helps, never the text of an error.

The proofs do not show that a letter reaches a session, that each account's own plugin copy starts, or that the tools work with the owner's settings.

A test in `tests/python/legion/` walks an older home through install, Start, New session and Status. `older_home.py` holds what older releases left, and a later release adds its own there.

The others send a message, contact a provider or use quota, so only the owner starts them.

## Retired settings

A setting is retired when a release no longer has it. Older homes still hold it.

| Setting in the file | What Legion does |
| --- | --- |
| On Legion's retired list | **Built.** Reads leave the setting out. The writer removes it after keeping a copy and says so in one line |
| Unknown | Status reports the problem. The install plan names the field if its name has at most 32 letters or underscores. It calls other names “a setting that Legion does not know” |

- **The list. Built** for root settings. Each entry in `core/_validate.py` holds the full path and the sentence for the owner. The current entry is `channels`. **Not built.** Retiring a nested setting such as `workers[].old`.
- **Reading. Built.** Readers leave out the retired settings before checking the rest. Dry runs, the service and commands after a failed repair can still use the settings.
- **Removing. Built.** The copy, the removal and the line are one operation of the settings writer in `core/_settings_io.py`, under its lock. Every write of the settings goes through it. If the copy fails, the setting stays in the file, also after an ordinary save.
- A key that stands twice in the file is still an error. The install repair keeps both entries in its copy of the damaged file.

**Built.** A test in `tests/python/repository/` lists the full paths of shipped personal settings, including nested settings. Every listed path must be in the schema or on the retired list. A new setting joins the test's list in the same change.

## Checklist for a new feature

1. Write down what can break: a file, a program, a connection, an approval.
2. For each, choose the [class](#who-repairs-what).
3. Add a check in `services/status/` with a `code`, and describe the code in [AI.md](../../AI.md#status-issues).
4. Give the problem an action. If its text names a file to edit, look for a repair or a page instead.
5. Put the repair [where its class lives](#repairs). Keep a copy first, and make a second run do nothing.
6. If the feature belongs to a tool or channel, put its words and steps in that skill.
7. If files can look right while the function fails, add a local proof to `legion status --test` that sends nothing and uses no quota.
8. If you remove a setting, add its full path to the retired list with its sentence.
9. Test the broken state, the repair, the second run and a repair that fails. Assert what the owner sees.

## What stays out

- Legion converts no old data.
- Legion never removes an unknown setting silently.
- Legion installs nothing without a yes.
- Legion does not sign in, approve, or choose between two versions of the owner's words.
