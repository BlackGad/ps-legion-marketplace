# Antigravity CLI

**Built** in [legion-agy](../../plugins/legion/skills/legion-agy/) under the [tool contract](tools.md).

## Roles

| Role | Support |
| --- | --- |
| Member | Fresh local builds and reviews, version 1.6.7 or later |
| Overseer | None |

## A member

Legion starts `agy -p` in the private checkout with closed input, `--no-server` and an optional `--model`. The prompt names the staged brief and both packaged skills and asks the member to report every refused action. The tool reads `AGENTS.md`.

There is no visible progress during the run. With `--output-format json`, agy prints one answer at the end. Legion collects `../out/report.md` and keeps the usual stream tails. The answer supplies no report fallback or resume ID.

## Account and limits

The owner installs the CLI and runs `agy login`. One [fixed profile](tools.md#one-fixed-profile) serves the login. Changing `HOME` can trigger a macOS keychain prompt. Legion sets `AGY_CLI_DISABLE_AUTO_UPDATE=true` for the process.

For `agy usage --json`, the helper forwards stdout on success and checks stderr for the sign-out message only on exit 1. The reader shows each group's weekly and five-hour windows, including percentages without reset times. Empty groups add no rows. Group names do not identify individual models for a dispatch block.

## Options

Both modes set `useG1Credits` to false through `--settings`. Full access adds the run as a workspace with `--add-dir <run>` and skips prompts with `--dangerously-skip-permissions`. It assumes a trusted login. There is no verified per-run switch to disable separately configured plugins or MCP servers.

Limited suits reviews and small edits. Legion [commits Limited builds](safety.md#the-places-a-member-writes).

## Limits

Limited keeps only the checkout as a workspace. Adding the whole run would let Auto mode write beside the brief. Legion sets `toolPermission` to `request-review` and `allowNonWorkspaceAccess` to false. It rejects ambiguous folder patterns and leaves the ask list empty.

- Allow `read_file` for the run and the two packaged skill folders. Ignore extra `readable` paths.
- Allow `write_file` only for the run's `repo`, `out` and `tmp` folders present in `writable`. Folder rules include descendants. No package cache grants are needed because commands are blocked.
- Deny `command(*)`, `mcp(*)`, `read_url(*)` and `execute_url(*)`.
- On macOS and Linux, deny `write_file(/tmp)` and `write_file(/private/tmp)`. Omit each denial whose folder contains the run because a denial overrides even a narrower grant.

**Known gaps.** Trials with agy 1.6.7 on macOS only confirmed that commands and writes outside the grants were refused with these rules. Without the explicit temp denials, agy could write in `/private/tmp`. The member reported explicit command and temp refusals. The command refusal still returned exit 0, JSON status `SUCCESS` and empty stderr.

Another outside write stopped the run immediately. Headless mode could not prompt for `write_file`, so agy reported an automatic denial on stderr and exited 0 without a report. The prompt warns about that outcome before giving the task.
