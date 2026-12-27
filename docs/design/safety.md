# Limits for members

**Built** for local Codex, Copilot CLI and Claude Code members on Windows, macOS and Linux. **Not tried** with real tools on macOS or Linux.

A [member](members.md) works without a person beside it. With Full access, one wrong command can reach everything the owner's login can reach. Limits narrow this for members on the owner's computer.

## What the owner chooses

There are two modes. They have the same names for every tool:

| Mode | What a member may do | What the owner should know |
| --- | --- | --- |
| Full access | Everything the owner's login may do | Everything works |
| Limited | Write only in its own places and in the package caches, as far as its tool can keep this | A member can meet problems: a build or a program may need more than it gets |

**Built. One mode for all.** When install creates personalisation in a terminal, it asks once after plan approval and explains both modes as above. It names no tools and preselects Full access. With advance approval or without a terminal it reports Full access and points to Options.

The [Options page](visual-identity.md#options) has the same choice under "Local members":

| Access | Effect |
| --- | --- |
| Full access or Limited | Every tool uses it. The modes of the single tools show it and cannot be changed |
| Per tool | Each tool has its own mode, Full access until the owner changes it |

- A new choice counts from the next start.
- The choice is for members on the owner's computer. Windows in which the owner talks to a Guardian keep the settings of their tool. Containers and SSH workers already run apart from the owner's computer.
- Someone who updates Legion is not asked. Their members keep Full access until they choose.

**What Limited means differs a little per tool,** because each uses the protection it ships. The page of the tool says what is protected on which system. On some system a tool may limit its file edits, but not its shell commands. The Options page shows such a gap in the help line of the tool's mode.

## What Limited protects

| | A member must not | Protected |
| --- | --- | --- |
| 1 | Change files outside its own places | Yes, as far as its tool can |
| 2 | Give itself more rights, or change Legion and its settings | Yes, as part of rule 1 |
| 3 | Act in the owner's name: push, merge, send messages | Partly. Its copy of the repository has no remote (**Built**). A program that is still signed in can act |
| 4 | Read passwords, keys and sign-ins | Depends on the tool. Copilot restricts reads to granted places and tool folders |

Codex's own MCP servers and Claude Code's hooks run outside the limits. At the top of the checkout Codex closes `.git`, `.agents`, `.codex` and `.aws` to writes. Claude Code limits file edits on Windows. Its shell keeps full access there.

Network access follows the tool's sandbox. Limited helps prevent accidents. Use a container to isolate unknown code.

## The places a member writes

| Place | Why |
| --- | --- |
| Its copy of the repository, with Git access set by the tool | The work |
| The folder of its report | The report |
| A temporary folder of its run | Tools need one |
| The package caches | Cached packages can be reused |

Legion finds the caches of NuGet, npm and uv and tells the member's programs where they are. A missing folder is left out, as is a relative path, a drive root, or a path that equals or contains the user's home, Legion's home, an account folder, the repository or the run folder. A member can change shared packages. Copilot's grants for reading the brief, attachments and uv-managed Python also allow writes in the run folder and the uv-managed Python folder. Sharing NuGet caches with builds that use a different temp folder can cause restore errors.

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
    M-->>L: Report and either commits or changed files
    opt Legion owns the commit
        L->>L: Makes the commit
    end
    L-->>G: Commit and report, as today
```

1. **The tool sets the limits.** Legion uses the protection that a tool already ships. Only the script of the tool knows its words. Legion gives it the places to open.
2. **Legion makes the commit where the tool closes the Git folder.** The member then changes files and writes the commit message beside its report. After the run, whether it ended well or not, Legion commits every change that the repository does not ignore, except in `.legion/`. So no work is lost. Without a usable message it takes the task or run name. When Git fails, the run folder stays, and the reason names it. Reviews need no commit.
3. **A refused write is a normal error.** The member does not work around it. It names the path in its report and goes on. The Guardian tells the owner.
4. **Legion does not raise the access by itself.** Codex names a check, and Legion runs it before the member starts. On macOS and Linux Claude Code is told to fail if its shell sandbox is unavailable. Copilot handles sandbox availability itself.

## In the skill

**The modes are shared by name.** A tool with members offers the option `mode` with exactly the values `Full access` and `Limited`, defaulting to `Full access`. Legion knows these two words and nothing else about a tool's limits. There is no shared class, and no skill imports another. A repository check verifies the values and default for every member tool.

**Built.** Legion saves the choice for all as `member_mode` in `personalisation.json`. When it is there, a local member script gets this value if it offers `mode`. In Per tool, the script gets the tool's own choice. An invalid global mode or saved member mode is a settings error.

The local start call gets the resolved run path, a `writable` list of the places above, and a `readable` list with the uv-managed Python folder when present. Both lists are `null` in a container or on a worker.

The answer sets `limited: true` when the script applies limits. Legion provides the cache and run temp environment and adds the Limited instructions to the brief. Commits in Limited runs are unsigned. The separate `commits` field says who makes the commit. Codex answers `legion`; Copilot CLI and Claude Code answer `member`.

## Trials before release

The Windows trials are recorded under [Codex](codex.md#limits), [Claude Code](claude-code.md#limits) and [Copilot CLI](copilot-cli.md#limits). Real builds on macOS and Linux are pending for all three.

A tool's limits on a system are tried with real builds there before a release offers them.
