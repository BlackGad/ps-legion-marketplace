# Checks and repairs

A person who has never seen Legion's files gets through an update and the first start without opening a file or typing a repair command. Legion repairs what it safely can, asks one question for the rest and opens the right page when only a person can help.

This document is for people who build a feature that can break. It says how Legion notices a problem, who repairs it and what the owner sees. [Commands and answers](commands.md) owns the commands, and [Console output](console.md) owns how a page is drawn.

**Built** means the code does this. **Not built** is approved design.

## Who repairs what

Every problem belongs to one of three classes. Take the first class whose conditions are all true.

| Class | Conditions | Example |
| --- | --- | --- |
| **Just do it** | Legion wrote the thing itself. The owner loses nothing they typed or still need, or a copy is kept. Nothing is installed or sent, and no quota is used | A setting that Legion has retired stands in the settings |
| **Ask once** | The repair installs or replaces a program, gives up letters or run records, or goes back to older settings. All waiting repairs share one question | The letter store cannot be opened |
| **Only a person** | It needs a sign-in, a key, an approval, a security decision or words that only the owner knows. A link that Legion refuses on purpose belongs here too | An account is signed out |

If you are unsure between two classes, take the later one. Two parts of the first class exist today: missing notes are written again, and a missing [tag record](coordination.md#head-log-and-file-table) is rebuilt when the roadmap files are committed.

## From a problem to its repair

```mermaid
flowchart TD
    C["A command starts"] --> H["Repair the home:<br/>just do it"]
    H --> L["One line for each repair"]
    H --> W["The command works with the home"]
    W --> S["Status checks each part"]
    S --> Q{"What is left?"}
    Q -->|"Nothing"| N["No extra line"]
    Q -->|"Ask once"| R["Repair row"]
    R --> I["legion install:<br/>one plan, one question"]
    I --> S
    Q -->|"Only a person"| P["Opens the page or question<br/>that solves it"]
    P --> S
```

- `legion status` is the one check. `legion install` is the one repair command. There is no third command to know.
- The check itself only reads. The repair of the home runs before it, as before every other command.
- No repair adds a new refusal. If a repair is not possible, the rest of Legion works as far as it can.

**Built.** The checks of Status and the plan of `legion install`. **Not built.** The repair of the home before a command and the Repair row.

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

**Not built.** Today the new release only reports the retired setting, and New session, install and update stop on it.

If the installed release cannot read the home at all, its own `legion update` cannot help. The [install line](../reference.md#install) downloads the new release and runs that release's `legion install`, so the repair must work there too.

## Where the code lives

### Checks

**Built.** A check is a small function in `services/status/`. It reads local facts and adds an `Issue` with a `code`, the `item` it stands at, a `message` and a `fix`. The page, the text, JSON and Legion's tools use the same [list of issues](console.md#problems-and-their-fixes).

- `Checks.repair` adds a problem with a command that fixes it. `Checks.manual` adds one that needs a person.
- A check that fails becomes a problem itself. It does not stop the other checks.
- A check starts no coding CLI and contacts no worker.
- **Not built.** Every problem has an action that leads to its solution. Today some open a page that only says which file to change.

### Repairs

| Class | Where it lives | State |
| --- | --- | --- |
| Just do it, for the home | One function, `repair_home`, in `services/lifecycle/`. It calls one small function for each repair. `select_home` in `cli/_command_context.py` calls it, because every command that uses the home passes there | **Not built** |
| Just do it, for one session, run or repository | Where that file is read. The roadmap tag record in `services/strategy/_activity.py` is the example | **Built** for that record |
| Ask once | A `Step` in the plan of `legion install`, in `services/lifecycle/`. It shares the plan, the question, the dry run and the result line | **Built** for plugins, settings that are missing, account profiles, knowledge and the command. **Not built** for the letter store, the run history and older settings |
| Only a person | The action of its issue on the Status page | **Built** for sign-in and channels. **Not built** for a Guardian without a record: Status asks for its name and duty |

The repair of the home stays quick and quiet:

- It opens no connection, starts no tool and makes no install plan.
- It uses the lock that every settings change uses, and does not wait for it. If another command holds the lock, the next command repairs.
- It does nothing in a member session or a dry run.
- The start hook and the service do not pass `select_home`, so they never repair the home.
- A second run finds nothing to do and prints nothing.

### Tools and channels

Legion's own code names no single tool or channel. A skill brings the facts, and Legion checks, asks and draws.

| Skill | What it gives | State |
| --- | --- | --- |
| Tool | `tool.json` names the sign-in file, the plugin listing and the words for approving hooks. `account.py` describes the entries that an account profile needs, and install repairs them | **Built** |
| Channel | The program reports a lost connection with [`problem`](skill-programs.md#the-contract-through-the-pipe). The channel's own page shows its reason | **Built** |
| Channel | Status shows that reason too. Today it says only "The channel could not connect. Try again." for a reason it does not know | **Not built** |

The reason that a skill gives is one plain sentence without keys or raw answers from the provider.

## What the owner sees

**Not built.** The line after a repair, the Repair row and the text of a failed repair.

**After a repair**, one line says what was wrong, what Legion did and what is left to do. It stands on Start. Other commands print it to standard error, so an answer in JSON stays whole.

```text
Removed an old channel list from your settings. If you used Telegram, connect it again in Channels.
```

**When something needs a yes**, Start and Status show one Repair row for all of it. Enter runs `legion install`, which shows one plan and asks once.

```text
❯ Repair      2 things need your yes
```

**When something needs a person**, Status shows it at its item with the word for what Enter does. No text sends the owner to a file.

```text
❯ ● claude-b        this computer   0.55.0   Signed out      Sign in
```

**When a repair fails**, the problem stays in Status with the reason and its action.

```text
❯ Settings    Could not remove an old setting: the file is in use    Try again
```

- A failed repair changes nothing and does not stop the other repairs.
- The next command tries it again. Legion does not try in a loop and stores no mark.

When nothing is wrong, none of these lines appear. [Status](visual-identity.md#status) shows the health of Legion. The [dashboard](dashboard.md) shows the work: it can say that something is not known, but it shows no raw repair text.

## Copies

**Not built.** Before a repair removes or replaces something in a file, Legion copies the file to `~/.legion/backup/<time>-<name>`. If the copy fails, the repair does not start.

- Something that is given up, such as a letter store that cannot be opened, is moved there whole. Nothing is deleted.
- The last good settings are kept there too, so one yes can bring them back when the file is damaged.
- Before the letter store or the run history is moved, the question says what is given up, for example "12 open letters". If Legion cannot count it, the question says that.
- Sign-in files, the system safe and the key of the service are never copied. A leftover folder that may hold keys, such as an old `~/.legion/channels`, is not read, copied or moved. Legion offers to delete it with the other repairs that need a yes.
- There is no repair log. The line and the copy are enough.
- `legion uninstall --purge` removes the folder with the rest of the home.

## Proofs that use a function

A check reads files and states. A proof uses the function and looks at the result. For example, Post can be ready while no letter arrives.

| Proof | What it does | When | State |
| --- | --- | --- | --- |
| Post | Sends a letter to a reserved mailbox, reads it and removes it | After an update, on request | **Not built** |
| Start hook | Runs the packaged hook and compares its answer | After an update, on request | **Not built** |
| Legion's tools | Starts `legion mcp`, lists the tools and calls `status` | After an update, on request | **Not built** |
| Channel message | Sends one visible test message | On request | **Built** on the channel's page |
| Live sign-in | Asks the provider through the account's limits | On request | **Built** as `legion limits` |
| Member run | Gives one tiny task to a member of each chosen account | On request | **Not built** |

The first three stay on this computer, use no quota and send nothing to anyone. So they run once after each update, in the background, and never delay the start. A proof that fails becomes a problem in Status.

The others send a message, contact a provider or use quota. The owner starts them, and Legion names each account first.

**Not built.** `legion status --test` runs the proofs on request. It is an option of the one check, not a new command.

## Retired settings

A setting is retired when a release no longer has it. Older homes still hold it.

| Setting in the file | What Legion does |
| --- | --- |
| On Legion's retired list | **Not built.** Works as if the setting were not there. Keeps a copy, removes the setting from the file and says so in one line, without asking |
| Unknown | Leaves it, and Status reports it. It can be a typing mistake or a secret in the wrong place |

- Each entry of the retired list holds the name of the setting and its sentence for the owner. The sentence says what is left to do, not which file to edit.
- The list stands beside the settings rules in `core/_validate.py`. Today that file knows one retired name, `channels`, and only reports it.
- If the file is readable JSON, the retired setting goes even when another setting is wrong. The other problem stays in Status.
- **Not built.** Every reader of the settings leaves out the retired names, and only those. So nothing stops while the setting is still in the file: a dry run, the service and a failed repair included.
- Legion does not guess a new value from the old one.

**Not built.** A test in `tests/python/repository/` holds every name in the personal settings, nested ones included, that a release has shipped. If a name leaves the schema and is not on the retired list, the test fails. A new setting joins the test's list in the same change.

## Checklist for a new feature

1. Write down what can break: a file, a program, a connection, an approval.
2. For each, choose the [class](#who-repairs-what).
3. Add a check in `services/status/` with a `code`, and describe the code in [AI.md](../../AI.md#status-issues).
4. Give the problem an action. If its text names a file to edit, look for a repair or a page instead.
5. Put the repair where its class lives. Keep a copy first, and make a second run do nothing.
6. If the feature belongs to a tool or channel, put its words and steps in that skill.
7. If files can look right while the function fails, add a proof. Run it after updates only if it is local, sends nothing and uses no quota.
8. If you remove a setting, add it to the retired list with its sentence.
9. Test the broken state, the repair, the second run and a repair that fails. Assert what the owner sees.

## What stays out

- Legion converts no old data. What a new release cannot read is moved aside after a yes, or stays where it is.
- Legion never removes an unknown setting silently.
- Legion installs nothing without a yes.
- Legion does not sign in, approve, or choose between two versions of the owner's words.
