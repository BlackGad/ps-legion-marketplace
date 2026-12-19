---
name: legion-claude
description: Use when Claude Code is the member's assigned tool, the overseer dispatches Claude Code work, or the owner asks about Claude accounts, resuming work, limits, or Foundry configuration.
---

# Claude Code tool

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, use only the [member contract](../legion-member/SKILL.md) and the staged brief. Stop on an incomplete contract. Claude members have no MCP servers. End this skill's flow here.

## Owner operations

Start with [owner communication](../legion-personalisation/SKILL.md#owner-communication) and use [durable choices](../legion-personalisation/SKILL.md#durable-choices) for decisions the owner wants to keep. The owner signs in and handles credentials. Ask before installing or using paid capacity.

- **Dispatch, review or resume.** Use [the Claude run guide](references/run.md) for launch requirements, evidence and the shared workflow.
- **Wait for a member, or reopen or name an overseer session.** Read [the run guide](references/run.md).
- **Check limits.** Read [Claude quota windows](references/limits.md).
- **Set up or open an account.** Read [login and Foundry setup](references/accounts.md) and [plugin setup](references/plugins.md). Use [install.md](references/install.md) for a requested CLI-only install and legion-personalisation for the interactive launcher.

## Stop and verification

Stop and report a missing account, task prompt or report path, an unsupported launch, or a resume that changes the account, Claude config directory or checkout. If the placement cannot apply the required unsandboxed profile, stop without substituting a sandbox or provisioning tools.

- [ ] After dispatch, check the exit status and report evidence.
- [ ] After account changes, [validate personalisation](../legion-personalisation/SKILL.md#use-the-owners-settings).
- [ ] For an interactive launch, verify the selected account and Guardian receipt.
