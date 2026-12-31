# Antigravity CLI

**Built** in [legion-agy](../../plugins/legion/skills/legion-agy/) under the [tool contract](tools.md).

## Roles

| Role | Support |
| --- | --- |
| Member | Fresh local builds and reviews, version 1.6.7 or later |
| Overseer | None |

## A member

| Legion needs | Antigravity's way |
| --- | --- |
| Task and rules | Start in the private checkout with closed input. Pass `-p` with the staged brief and both packaged skill paths. The tool reads `AGENTS.md` |
| Run folder | `--add-dir <run>` and `--no-server` |
| Model | Pass `--model` only when requested |
| Report | The member writes `../out/report.md`. Legion keeps the usual stream tails. The JSON response on stdout supplies no report fallback or resume ID |

## Account and limits

The owner installs the CLI and runs `agy login`. One [fixed profile](tools.md#one-fixed-profile) serves the login. Changing `HOME` can trigger a macOS keychain prompt. Legion sets `AGY_CLI_DISABLE_AUTO_UPDATE=true` for the process. It installs no plugin.

The quota helper turns the sign-in error on stderr from `agy usage --json` into a signed-out reading. The reader shows each group's weekly and five-hour windows, including percentages without reset times. Empty groups add no rows. Group names do not identify individual models for a dispatch block.

## Options

Both modes disable G1 credits. Full access skips permission prompts. Limited suits reviews and small edits. Legion commits Limited builds.

## Limits

Limited uses `request-review`, disables non-workspace access and grants file access to the [supplied places](safety.md#the-places-a-member-writes), with read access to the packaged skills. It refuses ambiguous permission patterns. Commands could write elsewhere, so commands, MCP and URL tools are denied.

**Known gaps.** In a macOS trial with 1.6.7, a denied command stayed blocked. The member named it in its report but returned exit 0, JSON status `SUCCESS` and empty stderr. The prompt asks for every refusal in the report. Check the report before accepting the work. The trial also confirmed reading repository rules and a skill named in the brief. It did not establish a way to disable separately configured plugins or MCP servers for one launch. Full access assumes a trusted login.
