# Tools, roles and accounts

Legion does its work through agent tools. This spec says what any tool
must be and do for Legion: which roles it can take, what each role needs,
where tools may differ, and what an account is. What one tool supports is
declared in its own skill: the descriptor `tool.json`, its scripts and its
references.

## Intent

- **One skill per tool.** Everything specific to one tool lives in its skill,
  `plugins/legion/skills/legion-<id>/`: how to start it, read its replies,
  check its quota, install it and sign in.
- **Neutral shared code.** Legion's Python app and the general skills
  read the skill's descriptor and scripts. They do not decide by tool name.
- **Roles are declared, not probed.** A tool says which roles it takes.
  Launch and dispatch trust that declaration and run no live capability
  check.
- **Missing optional features degrade, not fail.** Each optional feature
  has a plain fallback, listed below.

## Words

| Word | Means |
| --- | --- |
| Tool | The agent program Legion works through, whatever its form: a command-line program or a desktop app. The supported tools are all command-line programs (CLIs). |
| Skill | The one folder in the plugin that describes a tool to Legion and to agents. |
| Account | The owner's login in one tool, with its own profile folder and one place where it runs. See [Accounts](#accounts). |
| MCP tool | One of Legion's own functions that a session calls, such as `dispatch`. |

Not built: desktop apps. Legion starts every tool by its command and
arguments, for the overseer and for members, so a desktop app cannot take
either role.

## Roles

A tool takes one or both roles. It lists them in `roles` in its skill's
`tool.json`, as a nonempty list of distinct values from `overseer` and
`member`.

- The **overseer** is the interactive session that talks to the owner,
  plans and dispatches work.
- A **member** is an unattended run that does one task and writes a report
  ([member boundary](members.md)).

The Guardian launcher offers only accounts whose tool declares `overseer`,
including for pairing. Dispatch refuses a tool without `member` before it
prepares fresh or resumed work. Plain `legion run` serves setup and
diagnostics whatever the roles.

A tool must meet the required features of every role it declares. Its
skill or the Legion launcher handles the parts the tool does not. Optional
features are checked when they are used. The shared descriptor fields
`command`, `signinArgs`, `plugin`, `hooks` and `install` apply to every
role. Descriptor validation checks the role list and requires
`overseerArgs` for a tool that declares `overseer`; an empty list means the
default interactive invocation. A member-only tool may omit it.

Test each declared role, and verify the real client in the installed-client
checks.

### Overseer

An app, including a desktop app, needs a Guardian launch path and must
start through the launcher to receive the Guardian receipt that authorizes
repository changes.

| Required feature | Why |
| --- | --- |
| Interactive session with the chosen local account and repository | The owner needs an ongoing conversation in the right repository. |
| Read Legion skills and repository instructions | The session follows the overseer workflow and local rules. |
| Guardian receipt and launch identity | They establish which session may coordinate the repository. |
| Read the context pack and takeover brief | The overseer needs the current rules, handoff and work status. |
| Shell and Legion MCP access | Shell commands manage waits, and MCP starts dispatches with the caller's identity. |

| Optional feature | Without it |
| --- | --- |
| Session-start hook | The Guardian reads its context through MCP or `legion mcp context`. The hook gives that instruction at session start and after a supported reset. |
| Conversation-specific identity | The launch receipt identifies the Guardian on its own. |
| Turn-end reminders and completion notifications | The overseer uses foreground waits. |
| External channels and pairing | The owner works at the console. |
| Inbox nudge or enqueue | The overseer reads stored messages directly. |
| Reopen a saved conversation | A fresh session takes over with the brief. |
| Session naming | The session has no name to help the owner identify it. |

### Member

| Required feature | Why |
| --- | --- |
| Headless execution | The process runs one task and exits without interaction or approval prompts, and the supervisor can stop it. |
| Staged brief, role markers and task inputs | The brief and supplied inputs give the member its task and boundaries. |
| Read Legion skills and repository rules | The member must follow the task workflow within its assigned scope. |
| Work in the private checkout with the selected account | Reviews preserve the checkout and builds can write and commit within scope. |
| Write the staged report file | Legion collects the report from the assigned output path. |
| Process exit status | Legion uses it with the stop and quota results to determine success. |

| Optional feature | Without it |
| --- | --- |
| Separate final-answer fallback | The launch plan names the captured output or the staged report as its fallback path. |
| Session-start hook | The staged task activates member mode. Members need no MCP tool from Legion; the brief or inbox supplies strategy evidence. |
| Native client sandbox, container or SSH support | The member runs locally. Each additional placement has its own rules. |
| Resume | Each task starts fresh, which needs no previous session. Resume needs a matching settled run. |

### How tools may differ

A tool may meet a feature in its own way. Its skill says which way, and
Legion follows it.

| Variation | What Legion does |
| --- | --- |
| How a member takes its brief: on standard input, or from a file its prompt names | Legion stages the brief and passes the input the launch plan asks for. A tool that must be granted access to the run folder gets that grant from its plan. |
| Where the final answer lands: a separate file, or the captured output | Legion collects the file the plan names as the fallback. |
| How a session gets its ID: reported in the tool's output, or chosen by Legion up front | Legion reads a reported ID through the skill, or records the ID the plan supplies and accepts only that one back. |
| How a session is reopened: by a saved transcript, a reported thread or a saved session folder | The skill's plan checks the evidence. Without it, Legion starts a fresh session. |
| Whether a session can be named, at start only or also on reopen | Legion passes the name where the descriptor allows it, and starts the session unnamed otherwise. |
| How hooks are approved: automatically or by a one-time owner step | Legion shows the skill's approval hint during setup. |
| How limits are read: a usage request with the account's login, a server mode or a headless session | Legion runs the skill's quota reader under its own deadline and shows unknown capacity when the check fails. |
| Where a limit hit shows: the tool's output stream or its error output | The skill's reader recognizes the hit, and Legion records it on that run. |
| Whether an unavailable model is recognized | A recognized error gets a fixed reason naming the model; anything else is a general failure. |
| How a sign-in is proven: a login file is present, or a live check of the identity | Legion checks the file, or checks and pins the identity before each container or worker run. |
| Whether a minimum version is declared | Legion refuses an older version at install, update and dispatch. |
| Which rules file the tool reads, and how it imports another | Repository setup picks the authoritative rules file from the descriptors. |
| Where it can run: this machine, containers, listed SSH systems | Legion admits an account only in a place the skill declares. |
| Which channel kinds it supports | Each channel skill holds one reference per supported tool. |

## Accounts

An account is the owner's login in one tool. It has its own profile
folder, which the tool's own variable points to, and one place where it
runs: this machine, a container or an SSH worker. One tool can have many
accounts side by side, for example two logins on two subscriptions.

| Place | Overseer | Member |
| --- | --- | --- |
| This machine | Yes | Yes |
| Container | No | Yes, when the tool's skill allows containers |
| SSH worker | No | Yes, on the systems the tool's skill lists |

Only an account on this machine can lead an overseer or own a channel.
Container and SSH accounts run members only. A Foundry account is a local
account that reaches models through the owner's Azure Foundry
deployments, paid per use, instead of a subscription.

**Signing in.** The owner signs in, in their own terminal, where the
account runs. Legion opens the tool with the account's folder and leaves
the login to the tool. It does not copy, store or print a login, and it
never answers the tool's questions about where to keep one. One exception
reads a login without keeping it: a tool's quota check may use the
account's own login to ask its provider for usage, as the tool's skill
says. For accounts in a
container or on a worker, Legion checks the sign-in before each run, by
the login file or by a live check, as the tool's skill says.

**Shared limits.** Accounts signed in to the same subscription share its
limits. Legion remembers which accounts form one pool, shows them
together, and counts the members running across the pool. A spent window
on one account blocks a pool mate only when the mate's own reading shows
it too.

**Choosing an account.** The launcher offers local accounts whose tool can
oversee, and reuses the one saved for this repository and Guardian. For a
member, the overseer chooses. It follows the owner's notes first: rules on
placement, exclusions, account purposes, protected accounts and paid use.
Then it uses current limits, the tool's member role and where the account
can run. Legion refuses an account that cannot take the role or cannot
run in its place, and stops a run on an account whose limit is spent. The owner decides the rules, approves paid use
and is asked when a rule conflicts with limits or placement.

**Add, rename, remove.** Adding prepares the folder and the Legion plugin,
installs a missing tool after the owner's yes, and prints the sign-in
command.
Renaming changes the account's name and keeps its folder; an SSH account
is removed and added again instead. Removing forgets the account and its
remembered pool and sign-in check, and keeps its folder. It waits for a
container account's runs to settle. The owner's notes may still name the
old account, and the overseer repairs that wording.

Commands are in the [reference](../reference.md#manage-accounts-and-placement),
and profiles, sign-in checks and placement mechanics in
[Accounts and `legion run`](../../DESIGN.md#accounts-and-legion-run).

## The boundary

```mermaid
flowchart LR
    subgraph Skill["Tool skill: legion-id"]
        Desc["tool.json<br/>descriptor"]
        Plan["plan.py<br/>launch plan"]
        Limits["limits.py<br/>quota and failures"]
        Hooks["hook template"]
        Words["SKILL.md and references"]
    end
    Legion["Legion app<br/>accounts, install, dispatch,<br/>runs, limits, hooks"] -->|reads| Desc
    Legion -->|runs or imports| Plan
    Legion -->|imports| Limits
    Agent["Agent in the tool"] -->|reads| Words
    Hooks -->|copied into| Plugin["plugin hooks"]
```

**In the tool's skill:** facts and formats that belong to one tool. The
descriptor holds the executable, profile variable, roles, sign-in, install
recipe, plugin commands, hook events, placement and optional fields such as
naming and inbox nudges. The launch plan builds the arguments for a run or
a reopen. The quota reader asks for quota and recognizes limit hits and
unavailable models. The container image recipe and the plain-words
operations also live here.

**In Legion:** everything that must behave the same for every tool. The
catalog, accounts and profiles, install and plugin lifecycle, dispatch
admission and runs in every placement, deadlines and process cleanup,
startup context, turn-end reminders and repository rules.

**In each channel skill:** one reference per tool it supports. A tool with
no reference there has no channel of that kind.

The rule: shared code reads the descriptor and names no tool.

Not built: neutral worker and bootstrap code. The worker protocol, its deploy
step and the install bootstraps list the supported tools by name, and some
of their checks apply to one tool only. A new tool needs a change there before it
can run on a worker.

Not built: container version check. The image check script holds each
tool's version banner itself instead of reading the descriptor.

## When something is missing

| Case | What Legion does |
| --- | --- |
| Tool missing | Launch and dispatch refuse with "`<tool>` is not installed" and the command that fixes it. A limits check reports "tool missing". A worker reports the missing program for that login. |
| Tool too old | Install and update check the command against the skill's version banner and any minimum version, skip a command that fails and fail the accounts that use it. Dispatch refuses with "older than `<minimum>`; update it and dispatch again". |
| Role not declared | Automatic selection skips the account. An explicit request is refused: "cannot oversee this repository" at launch, "cannot run as a member" at dispatch. |
| Account in another place | A launch or direct run on a container or SSH account is refused with a message naming where the account runs. |
| Signed out | A limits check shows the reason, such as "not signed in". Where the skill asks for a live login check, dispatch refuses before quota and staging and names `legion account signin <id>`. |
| Limit reached | The runner checks the account before staging. An exhausted window ends the run with "limit reached on `<account>`" and the reset time. A hit during the run is recorded on that run only. |

## Related designs

- [Adding a CLI](../adding-a-cli.md), the step-by-step guide and descriptor
  field list.
- [The member boundary](members.md) for what a member may reach.
- [Channels and Guardian messages](channels.md) for channel references per
  tool.
- [Commands and answers](commands.md) for the shell bridge.
