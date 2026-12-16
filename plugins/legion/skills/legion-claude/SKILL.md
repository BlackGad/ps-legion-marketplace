---
name: legion-claude
description: Use when the overseer dispatches Claude Code work or the owner asks about Claude accounts, resuming work, limits, or Foundry provider configuration.
---

# Claude Code tool

Follow owner notes through [`legion-personalisation`](../legion-personalisation/SKILL.md) before choosing accounts or models.

## Identity and hard rules

Use this tool skill for Claude Code operations only. Load `legion-personalisation` and its notes first. Pass a model only as the model tiers in [`legion-overseer`](../legion-overseer/SKILL.md) allow. The overseer chooses the account and task and writes the handoff; this skill only runs the chosen tool. Speak to the owner in plain words; show commands only when asked or when they must run them themselves.

- Legion applies the member settings when it dispatches work. Keep interactive sessions separate. See [run.md](references/run.md) for waiting and collecting results.
- Local members use the owner's installed tools and host rights. Container members use the image's Claude and their dedicated profile. SSH members use the worker login's rights and tools. Follow the [member safeguards](../legion-member/SKILL.md#host-safety).
- Resume only with the same account, config directory, and repository folder. Never read credential files.
- Use the dispatch checklist in [`legion-overseer`](../legion-overseer/SKILL.md) for limits and routing.
- Wait the way the overseer's own tool allows, whichever tool runs the member: see [run.md](references/run.md#keep-the-session-responsive). Do not poll logs. Capture the report and exit status.
- Keep fixed repository checks in the repository's script index. Do not install tools without owner approval.

## Operations

1. **Run or resume:** read [run.md](references/run.md). Supply the task prompt and capture the response in its report. Keep the task environment on that process only.
2. **Limits:** check the selected account's quota. Use [limits.md](references/limits.md) to read the Claude windows.
3. **Accounts:** read [accounts.md](references/accounts.md) for this tool's login and Foundry setup; [`legion-personalisation`](../legion-personalisation/SKILL.md) covers add, register, rename and remove. Setup installs legion before the owner logs in.
4. **Missing CLI:** setup installs it with the owner's yes; use [install.md](references/install.md) only for a CLI-only install the owner asks for.

## Stop and verification

Stop and report when the account is missing from personalisation, the task prompt or report path is unknown, or a resume would switch accounts. After a run, check its exit status and report file; after an account change, validate personalisation.

## Launcher and plugins

Use the launcher route in [`legion-personalisation`](../legion-personalisation/SKILL.md) to open an overseer session with the chosen account and repository.
Use [plugins.md](references/plugins.md) for plugin setup and optional wiki help.
