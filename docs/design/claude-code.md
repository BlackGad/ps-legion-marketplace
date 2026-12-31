# Claude Code

This document says how Claude Code does what Legion needs from a tool. The needs are the same for every tool and stand in [Tools, roles and accounts](tools.md) and [Tool roles, scripts and options](tool-roles.md). The skill is [legion-claude](../../plugins/legion/skills/legion-claude/).

**Built** means the code does this. **Not built** is approved design. Except where a part says Not built, everything here is built.

## Roles

| Role | It can |
| --- | --- |
| Overseer | Open a window, continue a chat, show a name, be woken |
| Member | Run on this computer, in a container and on Windows, Linux and macOS workers. Continue a session |

**Built.** The [role sections](tool-roles.md#the-manifest) and the start and wake calls.

## A window

| Legion needs | Claude Code's way |
| --- | --- |
| The account's profile | `CLAUDE_CONFIG_DIR` |
| A new chat | `--session-id` with an ID that the skill chooses |
| Continue a chat | `--resume <id>` when the transcript is in the account's `projects` folder. Otherwise a new chat in the same session of Legion |
| A name | `--name`, for new and continued chats |
| The first message | The last word of the command line |
| Legion's tools | The plugin starts Legion's MCP server and passes the launch ID from the environment |
| Rules of the repository | It reads `CLAUDE.md` and the files that it imports |
| The start hook | `SessionStart`. It gives the call ID to the model and records the chat's ID, also after `/clear` and after a chat was shortened |
| The turn end | The `Stop` hook. It can keep the turn open with a reminder |
| A cancelled turn | The `Interrupt` hook |
| News from a run | A background command reports by itself when it ends |

Claude Code added the `StopFailure` hook in 2.1.78 and the `Interrupt` hook in 2.1.335 ([changelog](https://code.claude.com/docs/en/changelog), [hooks](https://code.claude.com/docs/en/hooks)).

The start script puts the chat and name first, then the owner's arguments and the prompt.

## Waking

**Built.** The skill's start hook makes and registers a watched file for each Guardian window. Claude Code watches it between turns. The `FileChanged` hook uses `asyncRewake` to give the pointer to the chat with exit code 2. An idle chat starts a turn. A busy chat can read it after the present step.

```mermaid
sequenceDiagram
    participant S as overseer.py
    participant F as File of this window
    participant H as Hooks of the skill
    participant C as Claude Code
    C->>H: SessionStart
    H->>F: Make the file
    H-->>C: watchPaths names the file
    Note over C: Watches the file, no program waits
    S->>F: wake saves a pointer and signals the watch
    C->>H: FileChanged
    H->>H: Take the pointer and check the chat ID
    H-->>C: The message, code 2
    Note over C: Starts a turn
```

### The file of a window

- The file lies in the account's folder. Its name has the launch ID, so two windows of one chat do not share it.
- `wake` writes the pointer beside the watched file before signalling it, so the change hook can take the pointer with one rename even when a write raises two events.
- The hook runs for a Legion launch outside member work and pairing. A direct account run can make a watch file, but Post only asks registered Guardian windows to wake.
- When the window closes, a hook removes the file. The start hook makes a fresh watch after `/clear`, so Claude Code can wake right away. A crash can leave files for the ended window.
- A Windows trial verified that a second start hook can register the watch, an idle chat wakes, `/clear` can register a new watch and a different chat ID is ignored. The packaged hooks need a live check on each system.

## A member

```text
claude -p [--model <model>] --permission-mode bypassPermissions --strict-mcp-config
       --output-format stream-json --verbose [--resume <id>]
```

| Legion needs | Claude Code's way |
| --- | --- |
| The task | Standard input |
| No questions | `bypassPermissions` |
| No Legion tools | `--strict-mcp-config` starts it without any MCP server |
| Something to read when the member wrote no report | Legion keeps the end of the printed output beside the missing report. It is Claude Code's raw stream |
| The session ID | Read from the output |
| A limit during the run | Read from the output. A final usage error fails the run. A window that is only reported as used up does not. An unknown model has no message of its own, so the run fails in the general way |

## Account and limits

| Legion needs | Claude Code's way |
| --- | --- |
| Sign in | The owner starts it with the account's profile. In a container and on a worker too |
| Proof of a sign-in | `.credentials.json`, on Windows and Linux. macOS can keep it in the Keychain, so a missing file proves nothing there |
| Limits | The skill asks Anthropic with the account's own sign-in for the five-hour and weekly windows, windows for one model, and paid usage. A window for one model blocks only tasks for that model. When the sign-in is too old, it lets Claude Code renew it once |
| Accounts with the same subscription | `claude auth status` gives the organization and email |
| Foundry | Variables for the endpoint and the models, and the model list in `settings.json`. Claude Code renews the token itself. No channels |
| Settings that Legion adds | For accounts on this computer: the permission to start members, and no attribution text in commits and pull requests, in `settings.json`. Existing choices stay |
| The plugin | `claude plugin` commands, for the user scope |

## Options

**Built.** Member Mode can be Full access or Limited and defaults to Full access. A window uses the owner's own Claude Code settings.

## Limits

**Built.** The mode [Limited](safety.md) for local members, including on resume, requires Claude Code 2.1.314 or later. Legion passes `--add-dir` for the writable places and `--settings` with `permissions.blockWritesOutsideWorkingDirectories` and Git edit deny rules. On Windows, seen in a trial:

| | |
| --- | --- |
| Claude Code's own file edits outside the member's places, and in the Git folder | Refused |
| Shell commands | Keep full access |

See [how Legion commits a Limited build](safety.md#how-it-works).

On macOS and Linux the settings enable the shell sandbox and require it to start. They allow local binding, allow shell commands inside the sandbox automatically, and disable unsandboxed commands. Claude Code's file-edit rules protect Git config and Git hooks. The owner's `excludedCommands` and Claude Code hooks run outside the sandbox, and writes to `.claude` settings, `.mcp.json`, `.vscode` and `.idea` can also be refused. Legion sets no read limits.

On Ubuntu 24.04, Limited needs `bubblewrap` and `socat`. The sandbox shows character device placeholders for names such as `.bashrc`, `.gitconfig`, `.mcp.json` and `.vscode` in the checkout. Git refuses to stage them with `git add -A` because they are not regular files. The placeholders disappeared after runs that ended on their own. Stopped runs have yet to be tried. **Not tried:** macOS.

## In the desktop app

**Not built.** The app needs what [every desktop app needs](tool-roles.md#desktop-apps). To try first: whether its chats run the same hooks and hear the watched file.
