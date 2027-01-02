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

For `agy usage --json`, the helper forwards stdout on success and checks stderr for the sign-out message only on exit 1. The reader shows each group's weekly and five-hour windows, including percentages without reset times. A reported window with a missing or invalid `remaining_fraction` shows as unknown. A known group with no recognized window also shows as unknown, including Gemini with an empty list. An empty Third-Party list means the plan excludes those models, so Legion omits that group. Group names do not identify individual models for a dispatch block.

## Options

Both modes set `useG1Credits` to false through `--settings`. Full access adds the run as a workspace with `--add-dir <run>` and skips prompts with `--dangerously-skip-permissions`. An organisation's administrator can force the sandbox. Full access then reaches only the run folder, and other actions are refused. The member loads the login's installed plugins. There is no verified per-run switch to disable them or the login's MCP servers.

## Limits

Limited keeps only the checkout as a workspace. Legion sets `"agentMode": ""` to select Default mode. Since 1.5.7, even `-p` uses Auto mode by default. Since 1.5.16, Auto can create files outside the workspace without asking. Setting `toolPermission` to `request-review` alone leaves Auto on.

Legion uses `request-review`, sets `allowNonWorkspaceAccess` to false, rejects ambiguous folder patterns and leaves the ask list empty.

- Allow `read_file` for the run and both packaged skill folders.
- Allow `write_file` only for the run's `repo`, `out` and `tmp` folders present in `writable`. Folder rules include descendants. Extra readable folders and package caches receive no grants.
- Deny `command(*)`, `mcp(*)`, `read_url(*)` and `execute_url(*)`.

**Trials.** On macOS, agy 1.6.7 edited the checkout, wrote a report and created a file in the run's temporary folder. It refused new files in the run root, the home folder and a subfolder, `/var/tmp`, the user's temporary folder and `/tmp`. It also refused an outside overwrite, a link in the checkout pointing outside and a path containing `..`. A refused command let the run continue and the member reported it.

**Known gap.** A [refused write](https://github.com/google-antigravity/antigravity-cli/issues/794) ends the run with exit 0, `SUCCESS` and no report. Legion [marks the run failed](tool-roles.md#a-member-starts) because the report is the only answer. Check `denied_actions` in the saved stdout (`<log>.member-stdout`) and the permission named on stderr. Windows and Linux remain untried. [Issue #687](https://github.com/BlackGad/ps-legion-marketplace/issues/687) tracks the open points.
