# Limits for members

**Built** for local Codex, Copilot CLI and Claude Code members on Windows, macOS and Linux.

[Antigravity CLI](antigravity.md#limits) also supports both modes locally. With a work account, an administrator's rule can keep Full access in a sandbox. Legion respects it and [shows a notice](antigravity.md#honest-results) when the retained output records the sandbox mode.

A [member](members.md) works without a person beside it. With Full access, one wrong command can reach everything the owner's login can reach. Limits narrow this for members on the owner's computer.

## What the owner chooses

There are two modes. They have the same names for every tool:

| Mode | What a member may do | What the owner should know |
| --- | --- | --- |
| Full access | Everything the owner's login may do | Everything works |
| Limited | Write only in its own places and in the package caches, as far as its tool can keep this | A member can meet problems: a build or a program may need more than it gets |

**Built. One mode for all.** When install creates personalisation in a terminal, it asks once after plan approval and preselects Full access. With advance approval or without a terminal it reports Full access and points to Options.

The [Options page](visual-identity.md#options) has the same choice under "Local members":

| Access | Effect |
| --- | --- |
| Full access or Limited | Each tool receives that choice. Its Mode row is locked |
| Custom | Each tool has its own mode, Full access until the owner changes it |

- A new choice counts from the next start.
- The choice is for members on the owner's computer. Windows in which the owner talks to a Guardian keep the settings of their tool. Containers and SSH workers already run apart from the owner's computer.
- Someone who updates Legion is not asked. Their members keep Full access until they choose.

Each tool uses the protection it ships. See [Codex](codex.md#limits), [Claude Code](claude-code.md#limits) and [Copilot CLI](copilot-cli.md#limits) for what each protects. Install and Options show a warning with the Limited choice on Windows and macOS.

Claude Code's Windows shell and commands that tools run outside their sandboxes already have the owner's rights, and Legion uses the same commit procedure for their Limited builds.

## What Limited protects

| | A member must not | Protected |
| --- | --- | --- |
| 1 | Change files outside its own places | Yes, as far as its tool can |
| 2 | Give itself more rights, or change Legion and its settings | Partly. A member that can read your files and use the network can still control Legion and write in your name |
| 3 | Act in the owner's name: push, merge, send messages | Partly. Its copy of the repository has no remote (**Built**). A program that is still signed in can act |
| 4 | Read passwords, keys and sign-ins | Depends on the tool |

Network access follows the tool's sandbox. Limited helps prevent accidents. Use a container to isolate unknown code.

## The places a member writes

| Place | Why |
| --- | --- |
| Its copy of the repository, with Git access set by the tool | The work |
| The folder of its report | The report |
| A temporary folder of its run | Tools need one |
| The package caches | Cached packages can be reused |

Legion finds the caches of NuGet, npm and uv and tells the member's programs where they are. A missing folder is left out, as is a relative path, a drive root, or a path that equals or contains the user's home, Legion's home, an account folder, the repository or the run folder. A member can change shared packages. Changing a uv cache file can also change existing environments that share that file. Sharing NuGet caches with builds that use a different temp folder can cause restore errors.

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
    opt Limited build
        L->>L: Makes the commit
    end
    L-->>G: Build commits and report
```

1. **The tool sets the limits.** Legion uses the protection that a tool already ships. Only the script of the tool knows its words. Legion gives it the places to open.
2. **Legion commits Limited builds after the run.** Before the member starts, Legion copies the admitted Git metadata outside the tool's write grants. After the member stops, Legion uses that copy to stage the member's files and return at most one commit on the admitted commit, even if the run failed. Staging skips `.legion/` and respects the host Git ignore and line-ending rules. Legion refuses nested Git repositories and new or edited files reached through filesystem links. On a case-insensitive disk, Legion leaves case-only renames out of the result, so rename through an intermediate name in two runs or have the overseer do it. The member can write a commit message beside its report. Legion uses the task or run name if there is no usable message. See [recovering work](../reference.md#member-security) if Legion cannot commit.
3. **A refused write is a normal error.** The member does not work around it. It names the path in its report and goes on. The Guardian tells the owner.
4. **Legion keeps the selected access.** The tool pages explain what happens when its limits cannot start.

## In the skill

**The modes are shared by name.** A tool with members offers the option `mode` with exactly the values `Full access` and `Limited`, defaulting to `Full access`. Each tool's member script applies its own protections or refuses the run. There is no shared class, and no skill imports another. A repository check verifies the values and default for every member tool.

**Built.** Legion saves the choice for all as `member_mode` in `personalisation.json`. When it is there, a local member script gets this value if it offers `mode`. With Custom, the script gets the tool's own choice. An invalid global mode or saved member mode is a settings error.

Legion finds the available caches before calling the member script once. The local start call gets the resolved run path, a `writable` list of the places above, and a `readable` list with the uv-managed Python folder when present. Both lists are `null` in a container or on a worker.

The answer sets `limited: true` when the script applies limits. Legion provides the cache and run temp environment and adds the Limited instructions to the brief.

## Trials

The trials are recorded under [Codex](codex.md#limits), [Claude Code](claude-code.md#limits) and [Copilot CLI](copilot-cli.md#limits).

Real members of these three tools have tried Limited on Windows and Linux, but not yet on macOS. [Antigravity CLI](antigravity.md#limits) has been tried with complete tasks on macOS only.
