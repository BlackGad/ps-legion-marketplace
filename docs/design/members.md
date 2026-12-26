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
| Staged brief | A request to read to the end, an explicit new-task notice on resume, the member's context pack (fixed boundaries, safety defaults and the member and tool skills, by installed name on local and SSH workers or by absolute image path in containers), the report destination, and the task with its plan and any owner rulings |
| Attachments | Read-only copies of files the overseer names in the dispatch, in the folder that `LEGION_INBOX` points to |
| Its checkout | The repository at the admitted commit, with the repository's own rules and design files |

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

**Not built**, except where a line says Built.

A Guardian also gives out work that has no code, such as comparing three
offers. For the member it is the same task: a folder, a brief, files, and
a report to give back. A repository only adds what Legion does before
(put its files into the folder) and after (bring the commits back).

The fields say what goes in and what comes back. There is no field for
the kind of task, so `mode` goes away:

| The Guardian names | The member's folder starts with | What comes back |
| --- | --- | --- |
| `worktree` | Its files at the current commit | Report and commits |
| `commit`, with or without `worktree` | The files at that commit | Report. Commits are not taken, so this is a review |
| Neither | Nothing | Report and the files that the member made |

- **Nothing is lost without `mode`.** Today a build refuses `commit` and a
  review requires it, also when a review is resumed in a named worktree.
  **Built.** So `commit` alone tells the two apart. Legion works this out
  once at the start and records it with the run.
- **`repo` is optional.** `worktree`, `commit` and `task_key` need it.
  Alone it says for which project the work is, and the
  [dashboard](dashboard.md#by-project) shows the run there. The receipt
  then says that the member's folder starts empty, so a forgotten
  `worktree` is noticed.
- **Intention, account and attachments** work as for every task.
- **Resume** names the earlier run and the same fields as before. A task
  with an empty folder gets its new brief in a new empty folder at the
  same path, so the tool finds its conversation. Files from before are
  attached again if they are needed.

### Where the files go

With `repo`, the brief and the report stay under its `.legion/temp/`, as
today. Without it, the Guardian names any existing folder for the report.
That folder needs no `.legion` and no Git. Links in the paths are refused
there too.

What the member leaves in its folder comes back beside the report, in
`<report>.files/`. Legion takes ordinary files and folders up to 256 MiB
in total, the limit for commits today, and refuses links and names that do
not work on every system. If the files cannot be taken, the report still
comes back and the run counts as failed with the reason.

Without a repository there is no repository guard and no line in an
activity log. Starting, collecting and closing need only the base context
of the Guardian.

### Workers and containers

| Where the member runs | Difference |
| --- | --- |
| This computer | None |
| A worker | None for the Guardian. The exchange with the worker changes, so the worker needs the same new version |
| The standard container | None |
| A container that a repository defines | `repo` is needed, because the definition and its approval belong to that repository |

### What the member sees

`member.py` gets the folder of the run, the model, the session to resume
and the options, and nothing about a repository. **Built.** So its call and
its command line are the same. The program starts in the same folder, and
the report has the same place. Two things around it change:

- The member contract speaks of a checkout with one commit. It gets one
  sentence: without a Git repository, leave the results in the folder.
- Before this is built, start each tool once in an empty folder without
  Git. If one refuses, Legion makes the folder an empty Git repository.

### Refused today, accepted then

- A request without `repo` or without `mode`.
- A request with `repo` and neither `worktree` nor `commit`.
- A brief or a report outside `.legion/temp/`, when no `repo` is named.
- A start from a folder without `.legion` or without Git, when no `repo`
  is named.

A named `repo` still needs Git and `.legion`. `worktree` still has to be a
linked worktree on a branch, or a clean, detached one at `commit`.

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
  placement. Overseer launches keep the server.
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

- [Commands and answers](commands.md) for the shell bridge and its answers.
- [Coordination between overseers](coordination.md) for what overseers
  share with each other.
