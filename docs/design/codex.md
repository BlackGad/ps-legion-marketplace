# Codex

This document says how Codex CLI does what Legion needs from a tool. The needs are the same for every tool and stand in [Tools, roles and accounts](tools.md) and [Tool roles, scripts and options](tool-roles.md). The skill is [legion-codex](../../plugins/legion/skills/legion-codex/).

**Built** means the code does this. **Not built** is approved design. Except where a part says Not built, everything here is built.

## Roles

| Role | It can |
| --- | --- |
| Overseer | Open a window, continue a chat, be woken. Legion cannot give the chat a name |
| Member | Run on this computer, in a container and on Windows, Linux and macOS workers. Continue a session |

**Built.** The [role sections](tool-roles.md#the-manifest) and the start and wake calls.

## A window

| Legion needs | Codex's way |
| --- | --- |
| The account's profile | `CODEX_HOME` |
| A new chat | Codex chooses the ID. Legion learns it from the start hook |
| Continue a chat | `resume <id>` when the transcript is in `sessions` or `archived_sessions` of the account. Otherwise a new chat |
| A name | None. Codex has no option for it yet |
| The first message | The last word of the command line |
| Legion's tools | `-c` settings on the command line name Legion's MCP server and carry the launch ID. A server of Codex that several windows share does not pass on the environment |
| Rules of the repository | It reads `AGENTS.md`. It does not follow imports, so Legion gives the imported rules with the context |
| The start hook | `SessionStart`. It gives the call ID to the model and records the chat's ID, also after a chat was shortened |
| The turn end | The `Stop` hook. It can keep the turn open with a reminder |
| A cancelled turn | The `Interrupt` hook |
| News from a run | No notice. The Guardian waits in the foreground for a limited time |

Codex runs the `async` prompt hook from [0.148.0](https://github.com/openai/codex/releases/tag/rust-v0.148.0) ([hooks](https://learn.chatgpt.com/docs/hooks#run-hooks-in-the-background)); [0.147.0](https://github.com/openai/codex/blob/rust-v0.147.0/codex-rs/hooks/src/engine/discovery.rs) skips that hook and still loads the rest of the file.

Codex added the `Interrupt` hook in [0.150.0](https://github.com/openai/codex/releases/tag/rust-v0.150.0); 0.148 and 0.149 ignore the entry ([their hook settings](https://github.com/openai/codex/blob/rust-v0.149.0/codex-rs/config/src/hook_config.rs#L35)).

The start script puts `resume <id>` first when continuing a chat, then the owner's arguments and the prompt.

**The owner approves the hooks once** with `/hooks` in each account, and again when Codex asks after an update. Without this Legion does not learn the ID of a new chat, so that chat cannot be continued or woken. When the hook has not reported, Legion asks the Guardian to tell the owner.

Codex reports `startup` for the first chat, for `/new` and for a second Codex started inside the window. Legion keeps the first ID then. The new chat gets no call ID, and Legion does not follow it. For a fresh chat that Legion knows, the owner starts `legion` again. A clear or a resume has its own word and can change the ID.

## Waking

```text
codex queue --thread <id> --message <text>
```

The command puts a message into the chat with this ID. When two windows show the same chat, it is not known which one gets it. An idle chat starts a turn. A busy chat reads it at the end of the turn.

Legion gives Foundry token lookup up to 15 seconds and gives the queue command its own 15 seconds. On Windows it sends nothing when a word holds `%`, `!`, `^` or `"`, because a second pass of the command shell could change it.

**Built.** The skill answers `wake` with the arguments for this command.

## A member

```text
codex <settings without Legion's server> exec [-m <model>]
      --dangerously-bypass-approvals-and-sandbox -C <repo> -o <report>.last.md -
codex <settings without Legion's server> exec resume [-m <model>]
      --dangerously-bypass-approvals-and-sandbox -o <report>.last.md <id> -
```

| Legion needs | Codex's way |
| --- | --- |
| The task | Standard input |
| No questions | `--dangerously-bypass-approvals-and-sandbox` in Full access, `approval_policy="never"` in Limited |
| No Legion tools | Settings on the command line switch Legion's server off |
| Something to read when the member wrote no report | `-o` writes the last answer to a file, and Legion keeps it beside the missing report |
| The session ID | Read from the output |
| A limit or an unknown model during the run | The last line of the error output. A time without a day is read in the time zone of the member |

## Account and limits

| Legion needs | Codex's way |
| --- | --- |
| Sign in | On this computer the owner starts it with the account's profile. In a container and on a worker `codex login --device-auth` |
| Proof of a sign-in | `auth.json`. In a container and on a worker Codex must keep the sign-in in a file. Legion sets this in an empty `config.toml` and asks for it in a filled one |
| Limits | `codex app-server` answers with the windows and the bought credits |
| A limit for one model | Blocks only tasks for exactly that model |
| Accounts with the same subscription | The app server gives the email, plan and workspace |
| A local model | No limits are asked |
| Foundry | A provider in `config.toml` with a command that gets the token. **Not proven** with a real deployment |
| The plugin | `codex plugin` commands. Codex has one hook file for this plugin, named in its plugin manifest |

## Options

**Built.** Member Mode can be Full access or Limited. Full access is the default. A window uses the owner's own `config.toml`.

## Limits

**Built.** The choice [Limited](safety.md) for local members on Windows, macOS and Linux. It applies to new and continued sessions.

The write restrictions below apply to the member's checkout. See [how Legion commits a Limited build](safety.md#how-it-works).

Legion leaves reads and network access available.

```text
codex <settings without Legion's server> -c sandbox_mode="workspace-write"
      -c approval_policy="never" -c windows.sandbox="mxc"
      -c sandbox_workspace_write.network_access=true
      -c sandbox_workspace_write.writable_roots=[<places>] exec [resume] ...
```

| Seen in a trial on Windows 11 | |
| --- | --- |
| Builds with the installed .NET, node and uv, with new packages | Work, with the owner's caches open |
| A normal .NET build at the same time | Works |
| Writes outside, by commands and by Codex's own edits | Refused |
| Protected top-level folders | `.git`, `.agents`, `.codex` and `.aws` are closed to writes |
| Links to files and folders | Refused. uv copies packages instead |
| The unit tests of Legion itself | 4,558 pass, 33 fail, nearly all because they link files |
| Codex's own MCP servers | Outside the limits, from its source |

Before starting the member, Legion runs `codex` with the same `-c` settings and `sandbox -- <system cmd.exe> /d /c exit 0` to check that the limits start.

On macOS and Linux the launch uses `sandbox_workspace_write.exclude_slash_tmp=true` in place of `windows.sandbox` and checks with `sandbox -- /usr/bin/true`. Legion sets the run temp and selected cache paths in the environment on each system.

Real Limited runs also work on Ubuntu 24.04 without additional system tools. Codex marks this Windows mode as under development. It needs a recent Windows 11. **Not tried:** macOS and Windows without this mode.

## In the desktop app

**Not built.** The app needs what [every desktop app needs](tool-roles.md#desktop-apps). To try first: whether an open chat of the app hears `codex queue`.
