---
name: legion-codex
description: Use when Codex CLI is the member's assigned tool, the overseer dispatches Codex CLI work, or the owner asks about Codex accounts, resuming work, limits, Foundry, or reasoning effort with local providers.
---

# Codex CLI tool

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, use only the [member contract](../legion-member/SKILL.md) and the staged brief. Stop on an incomplete contract. Report if the assigned Codex launch mode is unavailable. End this skill's flow here.

## Owner operations

Start with [owner communication](../legion-personalisation/SKILL.md#owner-communication) and use [durable choices](../legion-personalisation/SKILL.md#durable-choices) for decisions the owner wants to keep. The owner signs in and handles credentials. Ask before installing or using paid capacity.

- **Dispatch, review or resume.** Use [the Codex run guide](references/run.md) for launch requirements, evidence and the shared workflow, and [local provider guidance](references/run.md#local-providers-and-reasoning-effort) for local reasoning questions.
- **Wait for a member or reopen an overseer session.** Read [the run guide](references/run.md).
- **Check limits.** Read [Codex quota windows](references/limits.md).
- **Set up or open an account.** Read [login and Foundry setup](references/accounts.md) and [plugin setup and hook trust](references/plugins.md). Use [install.md](references/install.md) for a requested CLI-only install and legion-personalisation for the interactive launcher.

## Stop and verification

Stop and report a missing account, task prompt or report path, an unsupported launch, or a resume that changes the account or checkout. If the placement cannot apply the required unsandboxed profile, stop without substituting a sandbox or provisioning tools.

- [ ] After dispatch, check the exit status and report evidence.
- [ ] After account changes, [validate personalisation](../legion-personalisation/SKILL.md#use-the-owners-settings).
- [ ] For an interactive launch, verify the selected account and Guardian receipt.
