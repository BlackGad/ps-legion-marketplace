# The member boundary

**Status: partly built.** Members already cannot write, see account status
or limits, read the activity log, the takeover brief or saved notes, and
Claude members start without any MCP server. Still to build: the
goals and backlog read exception goes away, Codex and Copilot members
start without the Legion server, and the shell bridge and shell reads
refuse every member call. Those parts are marked **Not built** below.

## The rule

A member reaches no Legion tool. It makes no MCP call to the Legion
server, no `legion mcp` call and no Legion read from its shell, such as
`legion goals list` or `legion status`, not even to read goals or backlog.

The same rule applies to every member and every tool. A local member, a
member on an SSH worker and a member in a container are treated the same
way, and Claude Code, Codex and Copilot members are treated the same way.
There is no list of tools a member may still use, and a new Legion tool
needs no member decision.

## Why one approach

Members on SSH workers and in containers have a private one-commit
checkout and no roadmap: the strategy state, handoff, inbox and owner
notes stay with the overseer's repository on the host. A read that works
for a local member would fail or show nothing for the others, so the
same task would behave differently depending on where it runs. One rule
for all placements keeps a brief valid everywhere and removes a choice
that every new tool would otherwise need.

The overseer already knows what the member needs. It puts those facts in
the brief, where the task's owner can review them, instead of letting each
member find its own version of the roadmap.

## What a member gets instead

| Input | Holds |
| --- | --- |
| Staged brief | The member's context pack (fixed boundaries, safety defaults and the skills to load), the report destination, and the task with any roadmap facts it needs, such as goal or milestone text, owner rulings and the plan |
| Attachments | Read-only copies of files the overseer names in the dispatch, in the folder that `LEGION_INBOX` points to |
| Its checkout | The repository at the admitted commit, with the repository's own rules and design files |

The member's report goes back to the overseer, which saves any owner choice
the member quotes and makes any roadmap change. The context pack is the
same for every placement and is described in
[DESIGN.md](../../DESIGN.md#context-pack).

## How it is enforced

```mermaid
flowchart LR
    Overseer -->|dispatch: brief and attachments| Member
    Member -->|report and commits| Overseer
    Member -. no Legion server at launch .-x Server["Legion MCP server"]
    Member -. legion mcp refused .-x Bridge["Shell bridge"]
    Bridge --> Server
```

`LEGION_ROLE=member` or a set `LEGION_TASK` identifies a member.

- **Launch without the Legion server.** Claude members start with no MCP
  server. **Not built:** Codex and Copilot members also start without the
  Legion server.
- **The bridge refuses member sessions.** **Not built:** `legion mcp`
  refuses any tool for a member with `refused` and keeps no list of tools
  for members. Today it still lets members call `goals` and `backlog`.
- **Shell reads refuse members.** **Not built:** the `legion goals`,
  `legion backlog` and `legion status` reads refuse a member. Today they
  still answer one.
- **The server refuses members.** Strategy writes, account status, limits,
  the activity log, the takeover brief and saved notes already refuse a
  member. These refusals stay as a second check behind the launch.
- **No launch receipt.** Either member marker blocks issuing or using a
  Guardian launch ID, so a member can never pass as an overseer.

## Related designs

- [Commands and answers](commands.md) for the shell bridge and its answers.
- [Coordination between overseers](coordination.md) for what overseers
  share with each other.
