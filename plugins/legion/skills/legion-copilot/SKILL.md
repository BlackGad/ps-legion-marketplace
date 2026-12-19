---
name: legion-copilot
description: Use when Copilot CLI is the member's assigned tool, the overseer dispatches Copilot CLI work, or the owner asks about Copilot accounts, resuming work, limits, or Foundry configuration.
---

# Copilot CLI tool

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, use only the [member contract](../legion-member/SKILL.md) and the staged brief. Stop on an incomplete contract. Report an unsupported placement or version to the overseer. End this skill's flow here.

## Owner operations

Start with [owner communication](../legion-personalisation/SKILL.md#owner-communication) and use [durable choices](../legion-personalisation/SKILL.md#durable-choices) for decisions the owner wants to keep. The owner signs in and handles credentials. Ask before installing or using paid capacity.

- **Dispatch, review or resume.** Use [the Copilot run guide](references/run.md) for the version floor, session evidence and the shared workflow.
- **Wait for a member, or reopen or name an overseer session.** Read [the run guide](references/run.md).
- **Check limits.** Read [Copilot quota categories](references/limits.md).
- **Set up or open an account.** Read [login and Foundry setup](references/accounts.md). Use [install.md](references/install.md) for Legion plugin setup, the wiki fallback or a requested CLI-only install. Use legion-personalisation for the interactive launcher.

## Stop and verification

Stop and report a missing account, task prompt or report path, an unsupported placement or version, or a resume that changes the account or checkout or has lost its session folder. Stop before any paid use until the owner approves it.

- [ ] After dispatch, check the exit status and report evidence.
- [ ] After account changes, [validate personalisation](../legion-personalisation/SKILL.md#use-the-owners-settings).
- [ ] For an interactive launch, verify the selected account and Guardian receipt.
