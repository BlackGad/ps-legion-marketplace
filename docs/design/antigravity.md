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

## Limits

Only Full access runs. It gives the member the owner's rights, adds the run with `--add-dir <run>`, skips prompts with `--dangerously-skip-permissions` and sets `useG1Credits` to false through `--settings`. There is no verified per-run switch to disable separately configured plugins or MCP servers.

Dispatch refuses Limited before starting a member, whether the choice is global or saved for Antigravity. In macOS trials, agy 1.6.7 blocked commands and writes to the run root, `/tmp` and its own folder. It still wrote outside the grants in the user's temporary folder, in `/var/tmp` and in new folders under the home folder and `~/git`.

Setting `allowNonWorkspaceAccess` to false, specifying `trustedWorkspaces` and giving the run its own `TMPDIR` did not prevent those writes. Named denials worked, but denying `write_file(*)` overrode even explicit grants. Setting `toolPermission` to `strict` blocked every read even with `read_file(*)` allowed. See [issue #687](https://github.com/BlackGad/ps-legion-marketplace/issues/687).

A refused command still produced exit 0, JSON status `SUCCESS` and empty stderr. Check the report for refused actions.
