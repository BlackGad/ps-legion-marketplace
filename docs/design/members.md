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

Today `mode` and `repo` are required, and `repo` needs a `worktree` or a
`commit`. **Built.** The fields already say what goes in and what comes
back, so `mode` goes away:

| The Guardian names | The member's folder starts with | What comes back | Resume |
| --- | --- | --- | --- |
| `worktree` | Its files at the current commit | Report and commits | Yes |
| `worktree` and `commit`: a review | The files at that commit | Report | Yes, with both fields again |
| `commit`: a review | The files at that commit, in a review checkout that Legion creates | Report | No |
| Neither | Nothing | Report and the files that the member made | Yes |

- **Legion decides from the request**, before it asks Git anything, and
  records the decision with the run. The commit it notes for each checkout
  does not change that decision.
- **`repo` is optional.** `worktree`, `commit` and `task_key` need it. A
  named one still needs Git and `.legion`, and a worktree keeps its checks.
- **`repo` alone** says for which project the work is. Its settings, rules
  and context apply, and one roadmap task still has one open run. There is
  no checkout to check, copy or import. The receipt says that the folder
  starts empty, so a forgotten `worktree` is noticed.
- **Without `repo`** the Guardian needs only its base context, and may
  work in any folder. There is no repository guard, no line in an activity
  log and no checkout to clean up, from start to close. Only a Guardian
  can collect, abandon or close the run, as today.
- **Independent runs** each have their own folder and can run at once.
- **Resume** needs a settled run with the same account, worker, project,
  roadmap task and worktree, or again none. It takes a new ID, a new brief
  and an unused report path. A run that started empty gets the same folder
  path again, emptied, so the tool finds its conversation. Attach earlier
  files again if they are needed.
- **Retry** repeats the same ID and the same inputs and starts nothing new.

### Where the files go

`brief` and `report` are file paths. The report must not exist yet.

| Named | Place for both |
| --- | --- |
| `worktree` | `.legion/temp/` of the worktree, as today |
| `repo` without `worktree` | `.legion/temp/` of the project, as today for a review |
| No `repo` | Any existing brief, and a report in any existing folder |

Links in these paths are refused. What the member leaves in an empty start
comes back in `<report>.files/`. The start reserves that name with the
other outputs and refuses it if it exists. Legion checks all files first and
then puts the folder in place whole. It merges and overwrites nothing, and
collecting again gives the same result. The answer of a wait names it.

The files travel as one archive in the place of the commits. Legion leaves
out `.git`, links and unsafe paths and adds no size limit of its own. The
existing transport carries 256 MiB in that place. If the files cannot be
packed or unpacked, the report still comes back and the run fails with the
reason. Those files are lost when the run is cleaned up. While the report's
folder exists, a ready result has to be collected and cannot be abandoned.

A run without a project is in the whole list and in the reminders of its
Guardian, but in no list for one project. Its receipt names only runs of
that Guardian. Such a run does not disturb a read for another project.

### Workers, containers and the member

The member's folder has the usual place everywhere and is an empty Git
repository, because tools may expect one. Legion sends the brief and the
attachments and says that the start is empty. The account is checked as for
every run. Work on this computer that needs a folder uses the report's.

- **A worker** must speak the same version of the exchange. Its Legion
  version may differ.
- **A container that a repository defines** needs `repo`, because the
  definition and its approval belong there. The standard one does not.
- **The member script** of a tool gets the run's folder, model, session and
  options, and nothing about a repository. **Built.** So it stays the same.
- **The brief** tells the member to leave its files in the folder and to
  make no commits. The member cannot see this from Git.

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
