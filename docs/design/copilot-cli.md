# Copilot CLI

This document says how Copilot CLI does what Legion needs from a tool. The needs are the same for every tool and stand in [Tools, roles and accounts](tools.md) and [Tool roles, scripts and options](tool-roles.md). The skill is [legion-copilot](../../plugins/legion/skills/legion-copilot/). What was observed on each system stands in [Copilot members](../../DESIGN.md#copilot-members).

**Built** means the code does this. **Not built** is approved design. Except where a part says Not built, everything here is built.

## Roles

| Role | It can |
| --- | --- |
| Overseer | Open a window, continue a chat, name every new chat, be woken |
| Member | Run on this computer, in a container and on Windows, Linux and macOS workers, with version 1.0.125 or later. Continue a session. Install and update check the same version on this computer |

**Built.** The [role sections](tool-roles.md#the-manifest) and the start and wake calls.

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

The start script puts the chat and any name first, then the owner's arguments. It then adds `--experimental` and `-i`, followed by the prompt.

## Waking

Copilot has no command that reaches an open chat. An extension of the plugin runs inside the window and can send a message into its chat. Copilot loads extensions only in its experimental mode.

**Built.** The extension makes and watches a file in the account's profile for its window. The skill writes the chat ID and pointer there. The extension compares the chat ID with its current session ID and sends each matching signal once with immediate delivery. An idle chat can start a turn. A busy chat can read the pointer after the present step.

Copilot can ask the owner to allow the extension to start, including after `/clear` when the owner allowed it only for that chat. Legion opens the window with experimental mode, which applies to the whole account. The extension watches in a Legion launch outside member work and pairing. A few bytes stay after exit. Post only asks open Guardian windows to wake, so the old file goes unread. After `/clear`, Copilot can wake again after its next turn, when Legion learns the new chat ID.

## A member

```text
copilot --session-id=<id> [--model <model>] -p <words> -s --allow-all-tools
        --deny-tool=shell(git push) --add-dir=<run> --disable-mcp-server legion
```

A continued session has `--resume=<id>` in place of `--session-id=<id>`.

| Legion needs | Copilot's way |
| --- | --- |
| The task | The words name the file with the task and the place of the report. They also ask for two commands where a folder is created and entered: Copilot refuses to enter a folder that is not there yet |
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

**Built.** Member Mode can be Full access or Limited and defaults to Full access. A member cannot run `git push` from its shell. A window uses the owner's own Copilot settings.

## Limits

**Built.** The mode [Limited](safety.md) for local members, including on resume. Legion passes `--sandbox`, `--no-ask-user` and one `--add-dir` for each writable place. It also grants the run folder and the uv-managed Python folder when present so Copilot can read the brief, inbox and Python. These grants also allow writes. Seen in a trial on Windows 11:

| | |
| --- | --- |
| Builds with the installed .NET, node and uv, with new packages | Work |
| Writes outside, by commands and by Copilot's own edits | Refused |
| Reading outside its places and the folders of its tools | Refused, the home folder included |
| Asking to run a command outside the limits | Refused, because nobody can answer |
| The member's Git folder | Open except its settings and hooks |

See [how Legion commits a Limited build](safety.md#how-it-works).

On Ubuntu 24.04, Copilot's file tool refuses writes outside the allowed places. A shell command that writes to the home folder or `/tmp` can report success. The file stays inside the sandbox and disappears after the run.

On Ubuntu 24.04, Limited needs `bubblewrap`, `slirp4netns`, `iproute2`, `iptables` and `util-linux` for `nsenter`. The programs in `/usr/sbin` must be on `PATH`. The device `/dev/net/tun` must be available.

If the limits cannot start, Copilot runs without executing any shell command. It exits successfully. Only the member's report says that shell commands could not run. **Not tried:** macOS.
