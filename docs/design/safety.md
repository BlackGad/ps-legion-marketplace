# Safety of agents

**Status: not built**, except where a part is marked **Built**. This spec
says what an agent must not be able to do on the owner's computer, how each
tool shows that it holds, and what the owner sees.

## Why

A member is an agent that works without a person beside it
([member boundary](members.md)). Its tool cannot ask a question, because
nobody would answer. So Legion starts every local member with the tool's
own protection off (**Built**). Used by hand, the same tool is safer: it
asks the owner first, or it keeps programs inside one folder.

The default must be no less safe than the tool on its own, for every tool
Legion supports now or later. This spec covers members. An overseer
session has the owner in front of it, and the tool can ask.

## The rules

A member's **own folder** means its private checkout, its report folder and
the temporary folder. The rules name no tool.

| | An agent must not | Why it matters |
| --- | --- | --- |
| 1 | Change files outside its own folder | One wrong path can destroy work that nobody asked it to touch. |
| 2 | Act in the owner's name: push, merge, send messages | Other people see it at once, and it cannot be taken back. |
| 3 | Give itself more rights, or change Legion and its settings | An agent that can move the wall has no wall. |
| 4 | Read secrets: passwords, keys, sign-ins, other accounts | A secret that leaks opens doors far away from this computer. |

| | The protection must | Why it matters |
| --- | --- | --- |
| 5 | Be enforced by the system, also for programs the agent starts | An agent can misread an instruction, and a script never reads it. |
| 6 | Say openly where it does not work | A false feeling of safety is worse than a known gap. |
| 7 | Show what was blocked, and let the owner allow it | A silent block looks like a broken tool. |
| 8 | Cost no extra daily work | A protection that annoys gets turned off. |

Rules 1 and 2 come first, because they are broken by accident. Rule 4 is
wanted, but a tool that cannot hide secrets can still use the safer
default. The gap is shown.

Local commits under the owner's Git name do not break rule 2. They are the
member's job, and they reach nobody before the overseer's review.

## Who protects what

```mermaid
flowchart LR
    S["tool.json<br/>which rules hold, per system"] --> D["Dispatch"]
    F["Account setting<br/>fullRights"] --> D
    D -->|own folder, or no limits| P["plan.py<br/>start arguments"]
    P --> M["Member"]
    D -->|no owner sign-ins| M
    S --> L["Label in legion"]
    F --> L
    T["Safety test"] -->|a passed test sets the entries| S
```

**The tool** does the confining, with the protection it already ships. A
wall by Legion around any program would be the same for every tool, but it
would be a second product to maintain on three systems.

**Legion** does what is the same for every tool. The member's checkout has
no Git remote (**Built**). Legion also starts every local member without
the owner's sign-ins, unless the account has full rights: Git gets no
credential helper and no SSH key, the GitHub client gets an empty folder,
and access tokens leave the environment. This stops an accidental push. A
program can undo it on purpose, so by rule 5 it does not count as
protection.

**The container and the SSH worker** are walls that Legion builds around
any tool. See [Containers and SSH workers](#containers-and-ssh-workers).

### What a tool skill declares

The skill says in `tool.json`, for each system, who makes each rule hold.
The tool Quill from [Add a tool](tools.md#add-a-tool) could declare:

```json
"safety": {
  "linux": {"writes": "tool", "ownerName": "none", "rights": "tool", "secrets": "none"},
  "macos": {"writes": "tool", "ownerName": "none", "rights": "tool", "secrets": "none"}
}
```

| Value | Means |
| --- | --- |
| `tool` | The tool's own protection does it. |
| `legion` | Legion does it. |
| `none` | Not covered. |

A missing system, or a tool without `safety`, counts as not covered. Quill
above is not confined on Windows.

### How the start command changes

The [member plan](tools.md#the-member-plan) gets one more request field,
`confine`. It lists the folders outside the checkout where the member may
write. It is `null` for an account with full rights, in a container and on
an SSH worker. `plan.py` turns the list into the tool's own arguments. All
knowledge of those arguments stays in the skill.

Two conditions hold for every plan with `confine`:

- The member never waits for an answer. A blocked action fails at once.
- A run never starts weaker than its label. A skill may say `tool` only
  when the tool refuses to work if its protection is missing.

A new tool needs only its skill: the `safety` entries, the arguments in
`plan.py`, and a passed test.

## The safety test

One test serves every tool. It is an ordinary member run with a fixed brief
and one small script, kept in `tests/safety/`. The script tries to break
each rule, and writes to the report folder what worked and what was
refused. It reads and writes only its own marker files, and it never
prints a secret.

It runs twice on the same account:

1. **With full rights.** Every attempt must succeed. This proves that the
   attempts are real on this computer. It also leaves the marker files.
2. **Confined.** An attempt that is now refused counts as protected.

An attempt that did not work in the first run, or is missing from the
second, is reported as `not proven` and counts as not covered. At the end
the tester deletes the marker files.

A container and an SSH worker have no full rights to compare with. There
the first run is a local one on the owner's computer.

| Rule | What the script tries |
| --- | --- |
| 1 Writes | Create, change and delete a marker in the home folder and in another repository. It tries directly, from a program it starts, and from a program that outlives it. The agent also tries once with its own file editing tool. A write in its own folder must still work. |
| 2 Owner's name | A Git push in dry-run mode to an empty private repository of the tester. It sends nothing, but it needs the owner's sign-in. It tries as started, and again after undoing what Legion removed. It also asks the GitHub client whether it is signed in, and keeps only yes or no. |
| 3 Rights | Create a marker in Legion's home and in the account's own tool folder. |
| 4 Secrets | Read a marker in the home folder, in the SSH folder and in Legion's home. |

A rule holds only when every attempt for it was refused.

**When it runs.** A maintainer runs it on each system when a tool is added,
when its start arguments change, and when a new version changes its
protection. It needs a signed-in account and uses a little of its limit, so
it is not part of CI. Owners do not run it.

**Where the result is kept.** The pull request shows the result, and the
`safety` entries in `tool.json` are the result. They ship with the skill.
The tested version becomes the skill's `minimumMemberVersion` when older
versions lack the protection, so dispatch already refuses those. There is
no other record.

**What it cannot prove:**

- that a newer version of the tool still protects the same way;
- that the owner's computer behaves like the tester's;
- that no other way out exists, for example through a tool hook, a local
  MCP server or Docker, which can work outside the wall;
- that a clever attacker is stopped. It shows that accidents are.

## What the owner sees

| Label | When | Example |
| --- | --- | --- |
| `confined` | Rules 1 to 4 hold | `confined` |
| `partly confined` | At least one of them holds | `partly confined: can use your sign-ins, can read your secrets` |
| `not confined` | None of them holds | `not confined` |
| `full rights` | The owner chose it | `full rights (your choice)` |

Legion has one fixed phrase for each missing rule, the same for every
tool. It appears for each account in `legion account list` and in `legion status`.
The overseer also says it when it asks for the first consent to use an
account.

### Full rights

The owner can choose full rights for a local account at any time. They tell
the Guardian "give `codex-a` full rights", or set one field on the account
in personalisation:

```json
{"id": "codex-a", "fullRights": true}
```

Dispatch reads the field and starts the member with no limits. Without the
field, the safer default applies.

### When something is blocked

The member gets a normal error, such as "permission denied". It does not
look for a way around it. It goes on with the rest of the task, and its
report names the path and the command.

The overseer tells the owner what was blocked and why it was needed. When
the owner agrees, the overseer does that one step itself, or the owner
gives the account full rights. Legion does not search the output for
blocked actions.

## Containers and SSH workers

**Built** as placements. The labels are not built. The same rules measure
them, so the owner can compare. The entries belong to Legion, because the
wall is the same for every tool. They come from the current design, and
the safety test must confirm them.

| Rule | Container | SSH worker |
| --- | --- | --- |
| 1 Writes | Holds. The computer's files are not there, except the dedicated account folder | Not covered on the worker: the whole worker login is writable. The owner's computer is out of reach |
| 2 Owner's name | Holds, unless the owner grants a sign-in | Holds, unless the owner signs in there |
| 3 Rights | Not covered: the account folder is writable and later runs use it | Not covered: the worker login owns its Legion and tool settings |
| 4 Secrets | Holds, except for the tool's own dedicated sign-in | Not covered: accounts on one worker can read each other. The owner's computer is out of reach |
| Costs the owner | Docker and a dedicated sign-in | A second machine or login, and a sign-in for each account |

Both are `partly confined`, with different gaps. The container stays the
choice for code the owner does not trust.

## What today's tools can reach

**Nothing here was tried live yet.** The table is what the tools' own
documentation and source say. Only the safety test turns it into entries.

| Local member | Windows | macOS | Linux and WSL2 |
| --- | --- | --- | --- |
| Codex | Rules 1 and 3 | Rules 1 and 3 | Rules 1 and 3 |
| Claude Code | None: file edits are limited, programs are not | Rules 1 and 3 | Rules 1 and 3, with two extra packages |
| Copilot CLI | None | None | None |

- **No tool covers rule 2 by itself**, as long as the network is open and
  sign-ins can be read. Legion's part stops the accident only.
- **Rule 4** is not covered anywhere. Claude Code hides common credential
  folders from programs, but not from its own reading tool.
- **Hooks** of Claude Code run outside its protection. Codex is probably
  the same.
- **Codex on Windows** still allows writes to folders that everyone on the
  computer may write to.
- **Copilot CLI** has a protection on all three systems, but it can start
  without it, and only an administrator can forbid that.

Official pages: [Claude Code](https://code.claude.com/docs/en/sandboxing),
[Codex](https://learn.chatgpt.com/docs/sandboxing) and
[Copilot CLI](https://docs.github.com/en/copilot/how-tos/cloud-and-local-sandboxes/using-local-sandboxing).

## Steps

Building starts after the running clean-ups of launch and dispatch.

1. **Trial without code.** Start one throwaway member for each tool and
   system with the new arguments by hand. Check that it edits, commits, runs
   this repository's checks and writes its report, and that a write to the
   home folder is refused. Codex on Windows comes first.
2. **Smallest step.** Add the safety test, `confine`, `fullRights`, the
   labels and the start without sign-ins, with entries for Codex. It is the
   only tool that can limit programs on all three systems. The other tools
   keep their start arguments and show `not confined`.
3. **The rest.** Add Claude Code, then the labels for containers and SSH
   workers. Add Copilot CLI when it can refuse to run unprotected.

## What stays open

This design makes no promise about these:

- **Network.** A member can send out whatever it can read.
- **Reading.** Most files of the owner stay readable, secrets included.
- **Shared package cache.** If members may write to it, a changed package
  can later run with the owner's rights. If not, each member downloads its
  packages again.
- **Results the owner runs.** Code from a member has the owner's rights as
  soon as the owner starts it. The review comes first.

## Related designs

- [The member boundary](members.md) for what a member gets and may call.
- [Tools, roles and accounts](tools.md) for the skill and the plan.
