# Claude Code

This document says how Claude Code does what Legion needs from a tool. The needs are the same for every tool and stand in [Tools, roles and accounts](tools.md) and [Tool roles, scripts and options](tool-roles.md). The skill is [legion-claude](../../plugins/legion/skills/legion-claude/).

**Built** means the code does this. **Not built** is approved design. Except where a part says Not built, everything here is built.

## Roles

| Role | It can |
| --- | --- |
| Overseer | Open a window, continue a chat, show a name, be woken |
| Member | Run on this computer, in a container and on Windows, Linux and macOS workers. Continue a session |

**Built.** The [role sections](tool-roles.md#the-manifest) and both start calls. **Not built.** The wake call.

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
| News from a run | A background command reports by itself when it ends |
| Owner messages on the old [channels](channels.md) | [Push](channels.md#push), through the provider's own plugin |

The start script puts the chat and name first, then the owner's arguments and channel arguments. The channel separator, if supplied, goes immediately before the prompt.

## Waking

A hook with `asyncRewake` runs beside the chat. When it ends with code 2, Claude Code shows its error text to the model and starts a turn. A busy chat reads it after the present step.

**Built.** The start hook and the stop hook each start `legion _wait-letters`. It waits on [a line to the service](post.md#which-session-gets-the-notice). When a letter arrives, it writes the message and ends with code 2. The newest line for a chat replaces the older one, so two windows of the same chat share one.

**Not built.** The skill does it without a waiting program:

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
    S->>F: wake writes chat ID and message
    C->>H: FileChanged
    H->>H: Is it this chat
    H-->>C: The message, code 2
    Note over C: Starts a turn
```

### The file of a window

- The file lies in the account's folder. Its name has the launch ID, so two windows of one chat do not share it.
- `wake` does not make the file. Without it the window cannot be woken.
- The hook does nothing in a member, during pairing and in a window that Legion did not open.
- When the window closes, a hook removes the file. After a crash a few bytes stay, and nothing reads them.
- Tried with the real tool on Windows: an idle chat, a busy chat, `/clear`, another chat's ID, and a second start hook beside one that gives text. Still to try: macOS and Linux.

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

**Built.** Both roles have empty options. The [rules for members](members.md) and the rights of its login still apply. A window uses the owner's own Claude Code settings.

## In the desktop app

**Not built.** The app needs what [every desktop app needs](tool-roles.md#desktop-apps). To try first: whether its chats run the same hooks and hear the watched file.
