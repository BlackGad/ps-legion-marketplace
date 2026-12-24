# Safety of agents

**Not built**, except where a part is marked **Built**.

A member is an agent that works without a person beside it
([member boundary](members.md)). Today Legion starts every local member
without limits (**Built**), so one wrong command can reach everything the
owner can reach. The default should limit that, for every tool that Legion
supports now or later.

## What an agent must not do

| | An agent must not | Protected |
| --- | --- | --- |
| 1 | Change files outside its own folder | Yes, by the limits of its tool |
| 2 | Act in the owner's name: push, merge, send messages | Partly. Its checkout has no Git remote (**Built**), so a plain push goes nowhere. A signed-in program can still act |
| 3 | Give itself more rights, or change Legion and its settings | Yes, as part of rule 1 |
| 4 | Read passwords, keys and sign-ins | No. This stays open for now |

Its own folder means its checkout, its report folder and a temporary folder
that belongs to the run.

This prevents accidents. It does not make unknown code safe. For that, the
owner can use a container
account.

## How it works

1. **Limits are on.** Legion starts a member with the limits that its tool
   already ships. The start options live in the skill of the tool, so Legion's
   own code names no tool.
2. **One setting.** The owner can give a local account full rights, by telling
   the Guardian or with `"fullRights": true` in personalisation. Its members
   then start without limits, as today.
3. **Legion makes the commit.** A member that builds only changes files and
   suggests a commit message in its report. When it ends well, Legion commits
   what the repository does not ignore. The member needs no access to the Git
   folder, which the limits may protect.

```mermaid
flowchart LR
    S["Skill of the tool:<br/>start with limits"] --> M["Member<br/>changes files, writes its report"]
    M --> L["Legion<br/>commits and brings the commit to the branch"]
    L --> O["Overseer<br/>reviews"]
```

If a tool has no limits that work on a system, its members start as today.
The skill of the tool says so in one sentence, and the Guardian tells the
owner when it first asks to use the account.

When something is blocked, the member gets a normal error, goes on with the
rest and names it in the report. The Guardian tells the owner. The owner can
have that one step done, or give the account full rights. Legion never gives
more rights by itself.

Containers and SSH workers stay as they are. They already run apart from the
owner's computer.

## Tools today

| Tool | Limits it ships | Next |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/sandboxing) | Commands and file edits, on Windows, macOS and Linux | First. Tried once on Windows 11: writes outside were refused, normal work went on |
| [Claude Code](https://code.claude.com/docs/en/sandboxing) | Commands and file edits on macOS and Linux. On Windows only file edits | Second |
| [Copilot CLI](https://docs.github.com/en/copilot/how-tos/cloud-and-local-sandboxes/using-local-sandboxing) | Commands, but it can start without them and not stop | Last |

## Steps

Each step is useful alone. A tool gets its limits only after a short trial of
real work on that system.

1. **Reviews on Codex.** A review changes no code and needs no commit, so
   nothing else has to change.
2. **Builds on Codex.** Legion makes the commit. A package cache in the run's
   temporary folder replaces the shared one, which the limits protect.
3. **Claude Code, then Copilot CLI.**
