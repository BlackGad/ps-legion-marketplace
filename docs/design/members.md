# The member boundary

Claude launch restrictions, Guardian launch ID checks and the MCP,
bridge, shell read and shell message refusals enforce the member boundary.

## The rule

A member reaches no Legion tool. It makes no MCP call to the Legion
server, no `legion mcp` call and no Legion read from its shell, such as
`legion goals list` or `legion status`, not even to read goals or backlog.

The same rule applies to every member and every tool. A local member, a
member on an SSH worker and a member in a container are treated the same
way, and Claude Code, Codex and Copilot members are treated the same way.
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
| Staged brief | The member's context pack (fixed boundaries, safety defaults and the skills to load), the report destination, and the task with its plan and any owner rulings |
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

- **Launch without the Legion server.** Claude members start with no MCP
  server. **Not built.** Codex and Copilot members start without the
  Legion server.
- **Bridge.** `legion mcp` refuses member startup, help and tool calls
  before selecting a home or reading arguments.
- **Shell reads.** Commands such as `legion goals list`, `legion backlog
  list` and `legion status` refuse members before accessing Legion state.
- **Shell messages.** The whole `legion inbox` and `legion telegram` groups
  refuse members before selecting a home, so a member sends nothing and
  reads no channel token.
- **Server checks.** The server checks every tool call before validating
  arguments, including calls on an existing connection.
- **No launch receipt.** Either member marker blocks issuing or using a
  Guardian launch ID, so a member can never pass as an overseer.

## Related designs

- [Commands and answers](commands.md) for the shell bridge and its answers.
- [Coordination between overseers](coordination.md) for what overseers
  share with each other.
