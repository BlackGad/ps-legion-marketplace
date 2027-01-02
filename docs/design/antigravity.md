# Antigravity CLI

This document says how Antigravity CLI (`agy`) does what Legion needs from a tool. The needs stand in [Tools, roles and accounts](tools.md) and [Tool roles, scripts and options](tool-roles.md). The skill is [legion-agy](../../plugins/legion/skills/legion-agy/).

**Built** means the code does this. **Not built** is approved design. This page has only facts about `agy` and the values that its skill declares. What Legion does with a value is the same for every tool and stands in [Capabilities and what Legion does](tools.md#capabilities-and-what-legion-does). A local member works with the configuration of the owner's own `agy`.

## Roles

| Role | Support |
| --- | --- |
| Member | **Built.** Fresh local builds and reviews, version 1.6.7 or later. **Not built:** continuing a session |
| Overseer | None |

Containers, SSH workers and Guardians are later steps. Nothing below stands in their way, and nothing here designs them.

## What the skill declares

These values describe [tool.json](../../plugins/legion/skills/legion-agy/tool.json):

| Capability | Value | Status and design |
| --- | --- | --- |
| Folder by argument | `"configArgument": "--gemini_dir={folder}"` | Legion supports the field. The Antigravity skill has yet to declare it. [Own folder](#own-folder-shared-sign-in) |
| One sign-in for the computer | `"sharedSignin": true` | **Built.** [Shared sign-in](#own-folder-shared-sign-in) |
| Manual sign-out guidance | `sharedSigninHint` | **Built.** Type `/logout` in the CLI window. The app and editor extensions share the sign-in. |
| Sign-out | `"signoutArgs": ["logout"]` | Legion supports the field. The Antigravity skill has yet to declare it. [Another Google account](#another-google-account) |
| Sign-in steps | `"signinHint": ["Sign in in the browser, if it opens.", "Choose a plan, if it asks.", "Answer its first questions.", "Type /quit to come back."]` | Legion supports the field. The Antigravity skill has yet to declare it. [First sign-in](#first-sign-in) |
| Notice about a result | `OutputStream.notice` in `stream.py`, named by `OUTPUT_STREAM` in `limits.py` | [Honest results](#honest-results) |
| Install | `install.windows` with `wingetId` `Google.AntigravityCLI` and Google's `install.ps1`. `install.macos` and `install.linux` use Google's `install.sh` | **Built.** [Installing](#installing) |
| Sign | `"icon": "icon.svg"`, `"iconText": "◉"` | [The sign](#the-sign) |

The sign-in check is **built**. After the local window closes, Legion uses `limits.py` to check whether Antigravity is signed in.

Sign-out, the skill's sign-in steps, notices and the sign are planned.

## Own folder, shared sign-in

Legion supports account folders given by an argument. Antigravity still uses its fixed profile until the skill declares the option. The one-account rule and its choices are **built** in the add command and in Status → **+ Add an account**.

```mermaid
flowchart LR
    subgraph user["One user of one computer"]
        L["Legion's account"] --> F["~/.legion/agents/id<br/>settings, skills, plugins,<br/>hooks, MCP servers, chats"]
        O["The owner's own agy"] --> G["~/.gemini<br/>the owner's configuration"]
        L --> S["One sign-in<br/>in the system's store"]
        O --> S
    end
```

`agy` takes its folder from `--gemini_dir=<folder>`. Without it, it uses `~/.gemini`, which Legion neither reads nor changes. The option is not in the help or the documentation of `agy`. If a later version drops it, Legion is adapted then.

The sign-in is not in the folder. `agy` keeps it in the store of the operating system, one for each user of the computer, and shares it with the owner's own `agy`, the Antigravity app and its editor extensions. Signing in or out in one of them changes it in all.

**An account made before this.** Its registration already names its folder under Legion's agents folder. `agy` creates the folder at the next run. The owner does nothing. Old chats and settings stay in `~/.gemini`. Plugins and MCP servers that the owner added there no longer reach the member.

### What was checked

Version 1.6.7 on Windows with a personal account, with empty folders:

| With the option | Result |
| --- | --- |
| Sign-in status, models, limits | Work. The account is the one that the computer's user has |
| A run with a file, a command and an MCP tool | Works. `AGENTS.md` is followed |
| Start hook, stop hook, skill and MCP server of a plugin in the folder | All are used |
| Installing and listing a plugin, `settings.json` in the folder | Stay in the folder and count |
| Continuing a chat | Works. Another folder does not know the chat |
| The folder does not exist | `agy` creates it |
| The usual folder | No name, size or time changed |
| Skills of the owner in `~/.agents` | Not offered to the member |

**To check** before release: the same on macOS and Linux, including a Linux computer without a system store; a window; the sign-in of a work account.

## Installing

**Built.** The skill supplies these recipes for the latest version.

| System | Recipe |
| --- | --- |
| Windows | winget `Google.AntigravityCLI`. Without winget, Google's `install.ps1`, as the owner chooses |
| macOS, Linux | Google's `install.sh`. It puts one file in `~/.local/bin`, where Legion finds it without a new terminal |

Both scripts check the download against Google's SHA512. Linux needs glibc.

On Windows an open terminal does not see the new command.

The skill sets `AGY_CLI_DISABLE_AUTO_UPDATE=true` for Legion's processes, so the program does not change under a running member. The owner updates it with `agy update` or winget. The minimum version is 1.6.7.

## First sign-in

What happens in the window of `agy`:

1. `agy` opens the browser, unless this computer is already signed in.
2. A work account also asks for a plan. With one plan the owner presses 1. A personal account is not asked.
3. In a new folder `agy` shows its first questions. Members do not need them answered. A window does, so the owner answers them here once.
4. The owner types `/quit`.

`agy` notes in `antigravity-cli/cache/onboarding.json` of the folder whether its first questions are done. A later Guardian start can look there. Legion does not read it for members.

### Another Google account

`agy logout` signs out and clears the saved sign-in.

Signing out has to come first. Google's guide says that `agy` takes a saved sign-in silently, without opening a browser, and that `/logout` comes first to change the account. So opening `agy` alone keeps the account in use. A trial on Windows showed that a second `agy login` from another home folder replaced the sign-in for the whole user. Nobody tried it from the same folder.

**To check** before release: `agy logout` with the own folder, that the next start offers the choice of an account, and what a running task does after it.

## The sign

**Not built.** The picture is Legion's own drawing of a planet with a ring. The character `◉` is one cell wide. It is in Cascadia Mono and Cascadia Code, the fonts of Windows Terminal. With Consolas, Windows takes it from another font, as it does for the sign of Claude Code.

## A member

**Built.** Legion starts `agy -p` in the private checkout with closed input, `--no-server` and an optional `--model`. The prompt names the staged brief and both packaged skills and asks the member to report every refused action. The tool reads `AGENTS.md`. Legion collects `../out/report.md`. The report is the only answer.

**Not built.** The output format is `stream-json`. It shows progress during the run and gives the chat's ID in its first line. A continued session has `--conversation <id>`. A chat that the folder does not have ends with exit 1.

The member loads no plugin from Legion. Its skills come from the running Legion package and always have its version. A plugin with hooks and MCP servers comes with the Guardian. Installing one into the folder was tried and works.

## Honest results

`agy` ends with exit 0 and `SUCCESS` after a refused action, sometimes with [an empty answer](https://github.com/google-antigravity/antigravity-cli/issues/794).

**Built.** Without a report the run is failed.

**Not built.** The skill reads the output and makes the [notice](tools.md#a-notice-from-the-output):

| The output has | The notice |
| --- | --- |
| A tool step with state `ERROR` whose message starts with `permission check failed`, or a `denied_actions` entry | `Not allowed in this task: run a command, write a file.` |
| `permission_mode` `proceed-in-sandbox` in the first line. Legion never asks for this mode | `Your organisation's Antigravity rules limited this task.` |

When both apply, the notice has both sentences, the rules first.

`denied_actions` alone is not enough. It lists only actions that `agy` would have asked about. An action refused by a deny rule, as in Limited, is missing there.

**An administrator's rules** come with a work account. They can force the sandbox and refuse MCP calls and writes outside the opened folders. Legion respects them, adds no way around them and names them. Inside the sandbox a command can also fail with its own error, which looks like any failed command and gives no notice.

**To check** with a work account: whether the first line shows the forced mode. If it does not, the notice is left out and only refused actions are named.

**Open, for the work on the notice:** Legion reads it from the saved output, which keeps only the last 8 MB. A longer run loses the first line, and with it the organisation's sentence. The reader beside the running member sees every line.

**Allowing a refused action** is not a button. The Guardian says in its question that it is done in the window and, for a task in Limited mode, means Full access for later tasks of the tool too. See [the notice](tools.md#a-notice-from-the-output).

## Limits of the subscription

**Built.** `agy usage --json` gives a group for each model family with its windows.

| Account | Windows |
| --- | --- |
| Personal, as seen | One group, weekly |
| Work, as seen | Several groups, each with five hours and weekly |

The reader shows each group's windows, including percentages without reset times. A reported window with a missing or invalid `remaining_fraction` shows as unknown. A known group with no recognized window also shows as unknown, including Gemini with an empty list. An empty Third-Party list means the plan excludes those models, so Legion omits that group. Group names do not identify individual models for a dispatch block.

The helper forwards stdout on success and checks stderr for the sign-out message only on exit 1.

**Not built.** The identity for [shared limits](tools.md#shared-limits). The usage reply names no account. `agy login --status` prints the address. The reader passes it on as the identity, and Legion keeps only a keyed fingerprint of it. This is needed when a second place exists, so it comes with the first container or SSH account.

## Options

**Built.** Both modes set `useG1Credits` to false through `--settings`. Full access adds the run as a workspace with `--add-dir <run>` and skips prompts with `--dangerously-skip-permissions`. An organisation's administrator can force the sandbox. Full access then reaches only the run folder, and other actions are refused.

**Not built.** Full access also allows reading the two packaged skill folders, as Limited does, so a member in a forced sandbox can read its skills when the administrator's rules permit that.

## Limits

**Built.** Limited keeps only the checkout as a workspace. Legion sets `"agentMode": ""` to select Default mode. Since 1.5.7, even `-p` uses Auto mode by default. Since 1.5.16, Auto can create files outside the workspace without asking. Setting `toolPermission` to `request-review` alone leaves Auto on.

Legion uses `request-review`, sets `allowNonWorkspaceAccess` to false, rejects ambiguous folder patterns and leaves the ask list empty.

- Allow `read_file` for the run and both packaged skill folders.
- Allow `write_file` only for the run's `repo`, `out` and `tmp` folders present in `writable`. Folder rules include descendants. Extra readable folders and package caches receive no grants.
- Deny `command(*)`, `mcp(*)`, `read_url(*)` and `execute_url(*)`.

**Trials.** On macOS, agy 1.6.7 edited the checkout, wrote a report and created a file in the run's temporary folder. It refused new files in the run root, the home folder and a subfolder, `/var/tmp`, the user's temporary folder and `/tmp`. It also refused an outside overwrite, a link in the checkout pointing outside and a path containing `..`. A refused command let the run continue and the member reported it.

On Windows, the same settings with a personal account let a run write its report, refused a command and went on, and refused a file outside the run. A complete Limited task on Windows, Linux and a work account remains to be tried. [Issue #687](https://github.com/BlackGad/ps-legion-marketplace/issues/687) tracks the open points.
