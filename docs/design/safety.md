# Limits for members

**Built** for local Codex members on Windows. Other tools and systems are listed in [Order](#order).

A [member](members.md) works without a person beside it. With Full rights, one wrong command can reach everything the owner's login can reach. Limited narrows writes for eligible members on the owner's computer.

## What the owner chooses

The [Options page](tool-roles.md#options) gets one choice for the members of a tool:

| Mode | What a member may do |
| --- | --- |
| Full rights | Everything the owner's login may do |
| Limited | Read as before. Write only in its own places and in the package caches |

- A tool shows the choice only when its skill can keep it.
- Full rights are the default at first. Limited becomes the default of a tool once the owner has seen it work on real projects.
- A new choice counts from the next start.
- Containers and SSH workers have no limits of this kind. They already run apart from the owner's computer.

## What Limited protects

| | A member must not | Protected |
| --- | --- | --- |
| 1 | Change files outside its own places | Yes |
| 2 | Give itself more rights, or change Legion and its settings | Yes, as part of rule 1 |
| 3 | Act in the owner's name: push, merge, send messages | Partly. Its copy of the repository has no remote (**Built**). A program that is still signed in can act |
| 4 | Read passwords, keys and sign-ins | No |

The network stays open. This prevents accidents. It does not make unknown code safe. For that, the owner uses a container.

## The places a member writes

| Place | Why |
| --- | --- |
| Its copy of the repository, without the Git folder | The work |
| The folder of its report | The report |
| A temporary folder of its run | Tools need one |
| The package caches of the owner | Installed tools work as usual, and packages are not downloaded again |

Legion finds the caches of NuGet, npm and uv, and tells the member's programs where they are. A cache that is missing is left out. An open cache has a price: a member could spoil a package that the owner uses later.

## How it works

```mermaid
sequenceDiagram
    participant G as Guardian
    participant L as Legion
    participant S as Script of the tool
    participant M as Member
    G->>L: Task
    L->>S: start with the mode and the places
    S-->>L: Command line with the tool's own limits
    L->>M: Starts it
    M-->>L: Changed files, report, commit message
    L->>L: Makes the commit
    L-->>G: Commit and report, as today
```

1. **The tool sets the limits.** Legion uses the protection that a tool already ships. Only the script of the tool knows its words. Legion gives it the places to open.
2. **Legion makes the commit.** The Git folder is closed, so a limited member changes files and writes the commit message beside its report. After the run, Legion commits every change that the repository does not ignore. Reviews need no commit.
3. **A refused write is a normal error.** The member does not work around it. It names the path in its report and goes on. The Guardian tells the owner.
4. **Legion does not raise the rights by itself.** When the limits cannot start, the run fails and says why. The owner can then choose Full rights.

## In the skill

The start call gets one more field, `writable`: the list of the places above. In a container and on a worker it is `null`, and the script starts the member as today.

The answer gets one more field, `commits`: `member` or `legion`. It says who makes the commit.

## Order

1. Codex, on Windows. [What its limits do](codex.md#limits).
2. Codex on macOS and Linux.
3. Claude Code. On Windows it limits only file edits, so its page must say this.
4. Copilot CLI.

A tool gets the choice on a system only after a trial with real builds there.
