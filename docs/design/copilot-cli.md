# Copilot CLI

This document says how Copilot CLI does what Legion needs from a tool. The needs are the same for every tool and stand in [Tools, roles and accounts](tools.md) and [Tool roles, scripts and options](tool-roles.md). The skill is [legion-copilot](../../plugins/legion/skills/legion-copilot/). What was observed on each system stands in [Copilot members](../../DESIGN.md#copilot-members).

**Built** means the code does this. **Not built** is approved design. Except where a part says Not built, everything here is built.

## Roles

| Role | It can |
| --- | --- |
| Overseer | Open a window, continue a chat, name every new chat, be woken |
| Member | Run on this computer, in a container and on Windows, Linux and macOS workers, with version 1.0.125 or later. Continue a session. Install and update check the same version on this computer |

**Built.** The [role sections](tool-roles.md#the-manifest) and both start calls. **Not built.** The wake call.

## A window

| Legion needs | Copilot's way |
| --- | --- |
| The account's profile | `COPILOT_HOME` |
| A new chat | `--session-id=` with an ID that the skill chooses |
| Continue a chat | `--resume=<id>` when the folder `session-state/<id>` is in the account. Otherwise a new chat |
| A name | `--name=` for every new chat, including one that opens when the saved chat is unavailable. A reopened chat keeps its name |
| The first message | `-i` and the message |
| Legion's tools | The plugin starts Legion's MCP server and passes the launch ID from the environment |
| Rules of the repository | It reads `AGENTS.md` and the files that it imports |
| The start hook | `sessionStart`. It gives the call ID to the model and records the chat's ID |
| The turn end | The `agentStop` hook, only for the stop reason `end_turn`. It can keep the turn open with a reminder |
| After a chat was shortened | Copilot reports nothing. The Guardian is told to read its context again |
| News from a run | No reliable notice. The Guardian waits in the foreground for a limited time |
| Owner messages on the old [channels](channels.md) | None. The owner works at the console |

The start script puts the chat and any name first, then the owner's arguments and channel arguments. It then adds `--experimental` and `-i`, followed by any channel separator and the prompt.

## Waking

Copilot has no command that reaches an open chat. An extension of the plugin runs inside the window and can send a message into its chat. Copilot loads extensions only in its experimental mode.

**Built.** Legion opens the window with `--experimental`. The extension runs `legion _wait-letters` beside the chat. When a letter arrives, that program ends with code 2 and the extension sends its message.

- An idle chat starts a turn. A busy chat reads the first letter after the present step and later ones when the turn ends.
- After `/clear` letters wake the chat again after its next turn.
- Copilot can ask whether the extension may start, and again after `/clear` when the owner allowed it only for that chat.
- The mode stays on for the whole account, also for members and for windows that the owner opens without Legion.
- In those windows and in members the extension does nothing.

**Not built.** The extension waits without a second program. It makes and watches [a file for its window](claude-code.md#the-file-of-a-window). `wake` in `overseer.py` writes to that file, and the extension passes the message on.

## A member

```text
copilot --session-id=<id> [--model <model>] -p <words> -s --allow-all-tools
        --deny-tool=shell(git push) --add-dir=<run> --disable-mcp-server legion
```

A continued session has `--resume=<id>` in place of `--session-id=<id>`.

| Legion needs | Copilot's way |
| --- | --- |
| The task | The words name the file with the task and the place of the report |
| No questions | `--allow-all-tools` |
| Reading outside its own folder | `--add-dir` for the run folder, and in a container for the two folders with Legion's skills |
| No Legion tools | `--disable-mcp-server legion` |
| Something to read when the member wrote no report | Legion keeps the end of the printed output beside the missing report |
| The session ID | Legion chooses it. The printed text could quote another ID, so it is not read there. Before a session continues, its folder is checked where the member runs |
| A limit or an unknown model during the run | The error output. It names no time for the reset |

## Account and limits

| Legion needs | Copilot's way |
| --- | --- |
| Sign in | On this computer the owner starts it with the account's profile. In a container and on a worker `copilot login --device-code`, which needs a terminal |
| Proof of a sign-in | No file proves it. In a container and on a worker Legion asks Copilot who is signed in and compares the answer with the one from the sign-in before each run. On this computer only the limits check asks |
| A linked sign-in file | In a container and on a worker a `config.json` that is a link is refused before every run. On this computer it is not checked for a run |
| Limits | Copilot in its server mode answers with the monthly amount and any other windows. The chat for this stays empty |
| Accounts with the same subscription | The same answer gives the host and login |
| The GitHub CLI | Its sign-in and variables are kept out of the account |
| Foundry | A file for one start with a token that ends. Claude deployments only. After the token ends, the owner starts the window again |
| The plugin | `copilot plugin` commands |

## Options

**Built.** Both roles have empty options. A member cannot run `git push` from its shell and reads only the folders it was given. The [rules for members](members.md) still apply. A window uses the owner's own Copilot settings.
