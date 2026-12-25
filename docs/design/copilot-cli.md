# Copilot CLI

This document says how Copilot CLI does what Legion needs from a tool. The needs are the same for every tool and stand in [Tools, roles and accounts](tools.md) and [Tool roles, scripts and options](tool-roles.md). The skill is [legion-copilot](../../plugins/legion/skills/legion-copilot/). What was observed on each system stands in [Copilot members](../../DESIGN.md#copilot-members).

**Built** means the code does this. **Not built** is approved design. Except where a part says Not built, everything here is built.

## Roles

| Role | It can |
| --- | --- |
| Overseer | Open a window, continue a chat, show a name on a new chat. **Not built.** Be woken |
| Member | Run on this computer, in a container and on Windows, Linux and macOS workers, with version 1.0.125 or later. Continue a session |

**Not built.** The [role sections](tool-roles.md#the-manifest) with `overseer.py` and `member.py`. Today the manifest and `plan.py` hold this.

## A window

| Legion needs | Copilot's way |
| --- | --- |
| The account's profile | `COPILOT_HOME` |
| A new chat | `--session-id=` with an ID that Legion chooses |
| Continue a chat | `--resume=<id>` when the folder `session-state/<id>` is in the account. Otherwise a new chat |
| A name | `--name=` for a new chat. A continued chat keeps its name |
| The first message | `-i` and the message |
| Legion's tools | The plugin starts Legion's MCP server and passes the launch ID from the environment |
| Rules of the repository | It reads `AGENTS.md` and the files that it imports |
| The start hook | `sessionStart`. It gives the call ID to the model and records the chat's ID |
| The turn end | The `agentStop` hook, only for the stop reason `end_turn`. It can keep the turn open with a reminder |
| After a chat was shortened | Copilot reports nothing. The Guardian is told to read its context again |
| News from a run | No reliable notice. The Guardian waits in the foreground for a limited time |
| Owner messages on the old [channels](channels.md) | None. The owner works at the console |

## Waking

Copilot has no command that reaches an open chat. An extension of the plugin runs inside the window and can send a message into its chat.

**Not built.** The extension makes a file for its window in the account's folder and watches it:

- `wake` in `overseer.py` writes the chat's ID and the message into the file. The extension passes the message on when the chat is its own.
- An idle chat starts a turn. A busy chat reads the message after the present step.
- `wake` does not make the file. Without it the window cannot be woken.
- The extension does nothing in a member, during pairing and in a window that Legion did not open.
- It removes the file when the window closes. After a crash a few bytes stay, and nothing reads them.
- Extensions need Copilot's experimental mode, `--experimental`. Copilot can ask once whether the extension may start, and it keeps the mode for the whole account, members included.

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
| A report when the member wrote none | The printed answer |
| The session ID | Legion chooses it. The printed text could quote another ID, so it is not read there. Before a session continues, its folder is checked where the member runs |
| A limit or an unknown model during the run | The error output. It names no time for the reset |

## Account and limits

| Legion needs | Copilot's way |
| --- | --- |
| Sign in | On this computer the owner starts it with the account's profile. In a container and on a worker `copilot login --device-code`, which needs a terminal |
| Proof of a sign-in | No file proves it. Legion asks Copilot who is signed in. In a container and on a worker it compares the answer with the one from the sign-in before each run |
| A linked sign-in file | A `config.json` that is a link is refused before a session continues |
| Limits | Copilot in its server mode answers with the monthly amount and any other windows. The chat for this stays empty |
| Accounts with the same subscription | The same answer gives the host and login |
| The GitHub CLI | Its sign-in and variables are kept out of the account |
| Foundry | A file for one start with a token that ends. Claude deployments only. After the token ends, the owner starts the window again |
| The plugin | `copilot plugin` commands |

## Options

**Not built.** `OverseerOptions` and `MemberOptions` start empty. Today a member asks nothing and may do everything except `git push` from its shell. A window uses the owner's own Copilot settings.
