# CLIs and their roles

Legion runs its work in coding CLIs: Claude Code, Codex and Copilot. This
spec says what a CLI is to Legion, which roles it can take, what each
role needs, and what the three CLIs support.

## Intent

- **One skill per CLI.** Everything specific to one CLI lives in its skill,
  `plugins/legion/skills/legion-<id>/`: how to start it, read its replies,
  check its quota, install it and sign in.
- **Neutral shared code.** Legion's Python app and the general skills
  read the skill's descriptor and scripts. They do not decide by CLI name.
- **Roles are declared, not probed.** A CLI says which roles it takes.
  Launch and dispatch trust that declaration and run no live capability
  check.
- **Missing optional features degrade, not fail.** Each optional feature
  has a plain fallback, listed below.

## Words

| Word | Means |
| --- | --- |
| CLI | The coding program, such as Claude Code. |
| Skill | The one folder in the plugin that describes a CLI to Legion and to agents. |
| Account | The owner's login in one CLI, in one place it runs: a profile folder on the host, in a container or on an SSH worker. Accounts get their own spec. |
| Tool | An MCP tool, such as `dispatch`. Exact names in the code, such as `tool.json`, keep their spelling. |

## Roles

A CLI takes one or both roles. It lists them in `roles` in its skill's
`tool.json`, as a nonempty list of distinct values from `overseer` and
`member`.

- The **overseer** is the interactive session that talks to the owner,
  plans and dispatches work.
- A **member** is an unattended run that does one task and writes a report
  ([member boundary](members.md)).

The Guardian launcher offers only accounts whose CLI declares `overseer`,
including for pairing. Dispatch refuses a CLI without `member` before it
prepares fresh or resumed work. Plain `legion run` serves setup and
diagnostics whatever the roles.

A CLI must meet the required features of every role it declares. Its
skill or the Legion launcher handles the parts the CLI does not. Optional
features are checked when they are used. The shared descriptor fields
`command`, `signinArgs`, `plugin`, `hooks` and `install` apply to every
role. Descriptor validation checks the role list and requires
`overseerArgs` for a CLI that declares `overseer`; an empty list means the
default interactive invocation. A member-only CLI may omit it.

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
| Session-start hook | The staged task activates member mode. Members need no Legion tool; the brief or inbox supplies strategy evidence. |
| Native client sandbox, container or SSH support | The member runs locally. Each additional placement has its own rules. |
| Resume | Each task starts fresh, which needs no previous session. Resume needs a matching settled run. |

## What each CLI supports

All three declare both roles, run members in containers and can use a
Foundry provider. They differ here:

| Feature | Claude Code | Codex | Copilot |
| --- | --- | --- | --- |
| Session-start hook | Yes | Yes, after the owner approves the hooks once with `/hooks` | Yes |
| Turn-end hook | Yes | Yes | Yes |
| Session naming | Yes, at start and on reopen | No | Yes, at start |
| Reopen a saved overseer conversation | Yes | Yes, by the thread the start hook reports | Yes |
| Inbox nudge into a running session | No | Yes | No |
| Telegram channel | Yes, through the official plugin | Yes, through Legion's listener | No |
| Rules file | `CLAUDE.md` | `AGENTS.md` | `AGENTS.md` |
| Member reads the brief | On standard input | On standard input | From the file named in its prompt |
| Final-answer fallback | Captured output | A separate last-message file | Captured output |
| Member session ID | Read from its output | Read from its output | Chosen by Legion |
| Member resume | Yes | Yes | Yes, after Legion finds the saved session |
| Minimum version | None | None | 1.0.125 |
| Sign-in check in a container or on a worker | Login file present | Login file present | Live login check against the signed-in identity |
| Quota reading | Usage request with the account's own login | The CLI's app server | A headless CLI session |
| Limit hit seen in | Its output stream | Its error output | Its error output |
| Unavailable model recognized | No, reported as a general failure | Yes | Yes |
| SSH workers | Windows, Linux, macOS | Windows, Linux, macOS | None proven |

Copilot's SSH proof step and session rules are in
[Copilot members](../../DESIGN.md#copilot-members).

## The boundary

```mermaid
flowchart LR
    subgraph Skill["CLI skill: legion-id"]
        Desc["tool.json<br/>descriptor"]
        Plan["plan.py<br/>launch plan"]
        Limits["limits.py<br/>quota and failures"]
        Hooks["hook template"]
        Words["SKILL.md and references"]
    end
    Legion["Legion app<br/>accounts, install, dispatch,<br/>runs, limits, hooks"] -->|reads| Desc
    Legion -->|runs or imports| Plan
    Legion -->|imports| Limits
    Agent["Agent in the CLI"] -->|reads| Words
    Hooks -->|copied into| Plugin["plugin hooks"]
```

**In the CLI's skill:** facts and formats that belong to one CLI. The
descriptor holds the executable, profile variable, roles, sign-in, install
recipe, plugin commands, hook events, placement and optional fields such as
naming and inbox nudges. The launch plan builds the arguments for a run or
a reopen. The quota reader asks for quota and recognizes limit hits and
unavailable models. The container image recipe and the plain-words
operations also live here.

**In Legion:** everything that must behave the same for every CLI. The
catalog, accounts and profiles, install and plugin lifecycle, dispatch
admission and runs in every placement, deadlines and process cleanup,
startup context, turn-end reminders and repository rules.

**In each channel skill:** one reference per CLI it supports. A CLI with no
reference there has no channel of that kind.

The rule: shared code reads the descriptor and names no CLI.

Not built: SSH workers. The worker protocol, its deploy step and the worker
bootstraps list the three CLIs by name, so a new CLI needs a protocol
change before it can run on a worker.

Not built: container version check. The image check script holds each
CLI's version banner itself instead of reading the descriptor.

## When something is missing

| Case | What Legion does |
| --- | --- |
| CLI missing | Launch and dispatch refuse with "`<cli>` is not installed" and the command that fixes it. A limits check reports "tool missing". A worker reports the missing program for that login. |
| CLI too old | Install and update check the command against the skill's version banner and any minimum version, skip a command that fails and fail the accounts that use it. Dispatch refuses with "older than `<minimum>`; update it and dispatch again". |
| Role not declared | Automatic selection skips the account. An explicit request is refused: "cannot oversee this repository" at launch, "cannot run as a member" at dispatch. |
| Signed out | A limits check shows the reason, such as "not signed in". Where the skill asks for a live login check, dispatch refuses before quota and staging and names `legion account signin <id>`. |
| Limit reached | The runner checks the account before staging. An exhausted window ends the run with "limit reached on `<account>`" and the reset time. A hit during the run is recorded on that run only. |

## Related designs

- [Adding a CLI](../adding-a-cli.md), the step-by-step guide and descriptor
  field list.
- [The member boundary](members.md) for what a member may reach.
- [Channels and Guardian messages](channels.md) for channel references per
  CLI.
- [Commands and answers](commands.md) for the shell bridge.
