# The member boundary

Client launch options, Guardian launch ID checks and one refusal in the
`legion` command group enforce the member boundary.

## The rule

A member reaches no Legion tool. It makes no MCP call to the Legion
server and runs no `legion` command from its shell, not even to read goals
or backlog or to send a message.

The same rule applies to every member and every tool. A local member, a
member on an SSH worker and a member in a container are treated the same
way, whatever their tool is.
There is no list of tools a member may use, and a new Legion tool
needs no member decision.

## Why one approach

Members on SSH workers and in containers have a private one-commit
checkout and no roadmap: the strategy state, handoff, inbox and owner
notes stay with the overseer's repository on the host. A read that works
for a local member would fail or show nothing for the others, so the
same task would behave differently depending on where it runs. One rule
for all placements keeps a brief valid everywhere and removes a choice
that every new tool would otherwise need.

## What a member gets

| Input | Holds |
| --- | --- |
| Staged brief | A request to read to the end, an explicit new-task notice on resume, the member's context pack (fixed boundaries, safety defaults and the member and tool skills, by installed name on local and SSH workers or by absolute image path in containers, with the launch prompt giving packaged paths to local members without plugins), the report destination, and the task with its plan and any owner rulings |
| Attachments | Read-only copies of files the overseer names in the dispatch, and of the [artifacts](work-items.md) of the run's task, milestone and goal, in the folder that `LEGION_INBOX` points to. A missing one is named in the receipt and stops nothing |
| Its checkout | The repository at the admitted commit, with the repository's own rules and design files |

Local admission moves leftover folders from settled and closed local runs, including kept checkouts, to the Legion home backup and names the destination in the start receipt. It can also move a folder with no journal row or recovery marker protecting it. An open run that has not been abandoned, an abandoned local run with unconfirmed cleanup, or recovery markers without a matching closed local run keep the folder in place. An abandoned worker or container run does not protect a local folder. The journal records when abandonment cleanup is confirmed.

When a member needs host facts such as the roadmap, the backlog or records
to check, the overseer writes JSON dumps directly from the shell and
attaches the files. Goal and backlog dumps carry the tags of individual
strategy files where available. Whole dumps, including status and
activity, carry no page tag. The filename may carry the read time.
Attachments reach members in every placement without using the overseer's
context.

The member's report goes back to the overseer, which saves any owner choice
the member quotes and makes any roadmap change. The context pack is the
same for every placement and is described in
[DESIGN.md](../../DESIGN.md#context-pack).

## A task without a repository

**Built.**

A Guardian can assign work such as comparing offers. The member still
receives a private checkout, a brief and any attachments. It writes files
and a report.
[Member limits](safety.md) says who commits them.

| The Guardian supplies | Legion prepares | What comes back |
| --- | --- | --- |
| A worktree | A build from the clean branch tip | Report and commits |
| A commit | A frozen review in the supplied detached worktree or one Legion creates | Report |
| Neither field | A Git repository at `<report>.files/` with one empty commit | Report and commits in that folder |

The request needs `repo` for a worktree, a commit, a roadmap task key or a
named container. With a project, its settings, context and roadmap checks
apply. Include the relevant project rules in the brief or attachments when
starting from the empty commit. Put the brief and report under the supplied worktree’s `.legion/temp/`
or under the project’s `.legion/temp/` when the request omits a worktree.
Without a project, the Guardian needs its base context. Use an existing
brief and an unused report path in existing directories reached without links.
Keep the brief, report and other outputs beside the generated build folder.

The new folder must be unused. Legion sets its Git author locally and
runs the usual build and collection. If admission fails, Legion removes
the folder it created for that attempt, or reports its location if removal
fails. The receipt names the build folder. Legion keeps a collected folder
with the report. An exact retry returns the existing receipt.

To resume a generated build, give the settled run’s ID, a new brief and
report, and the same account, placement and project if any. Omit the
worktree again. Legion opens the same checkout with the collected files
and keeps the roadmap task if present. A review checkout Legion created
cannot be resumed.

A projectless run has no project in the journal and uses no repository
guard or activity log. It appears in the Guardian’s reminders and receipt
attention. The home journal includes it when read without a project filter.
Collecting and closing still require a Guardian.

## How it is enforced

```mermaid
flowchart LR
    Owner <-->|asks and approves| Overseer
    Overseer -->|writes| Brief["Staged brief and attachments"]
    Brief --> Member
    Member -->|report and commits| Overseer
    Overseer --> Server["Legion MCP server"]
    Overseer --> Bridge["Shell bridge"]
    Bridge --> Server
    Member -. tool calls refused .-x Server
    Member -. refused .-x Bridge
```

Only the overseer talks to the owner and reaches Legion's tools. A member
works from its brief, attachments and checkout and answers through its report.

A member is recognised by its role marker or its task marker in the
environment, so either one alone is enough to apply the boundary.

- **Launch without the Legion server.** The member script of each tool starts
  it without Legion's MCP server, on fresh and resumed launches in every
  placement. Overseer launches keep the server. For [Antigravity](antigravity.md#limits),
  Legion installs no server. Keep separately configured Legion integrations
  out of that login. **Not built:** its account gets [its own folder](antigravity.md#own-folder-shared-sign-in),
  so MCP servers from the owner's own setup no longer reach the member.
- **Bridge.** `legion mcp` refuses member startup, help and tool calls
  before selecting a home, reading an input file or running a tool.
- **One refusal for every command.** The root `legion` group refuses a
  member with "Legion members cannot run legion commands" (the one JSON
  error object with `--json`) before Legion selects a home or reads a
  token. The bare launcher is refused too. `legion --help` and
  `legion --version` stay open.
- **Internal entry points.** The turn-end hook and the runner Legion starts
  for the member keep their own rules. The bridge handles its own refusal.
  The root group refuses worker entries because the host starts them over
  a login that carries no marker.
- **What the markers are for.** They keep a member that follows its
  instructions from acting as the overseer by mistake. The placement and
  the account's own permissions limit what a process can reach.
- **Server checks.** The server checks every tool call before validating
  arguments, including calls on an existing connection.
- **No launch receipt.** Either member marker blocks issuing or using a
  Guardian launch ID, so a member can never pass as an overseer.

## Related designs

- [Limits for members](safety.md) for what a member may change on the computer.
- [Commands and answers](commands.md) for the shell bridge and its answers.
- [Coordination between overseers](coordination.md) for what overseers
  share with each other.
