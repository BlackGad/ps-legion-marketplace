---
name: legion-personalisation
description: Use when an owner-side Legion session starts, setup is missing or invalid, or the owner asks to check setup, add, change or remove an agent or account, change preferences or channels, add a minion, extend the legion, or retire a minion.
---

# Owner personalisation

## Identity and hard rules

Stop before reading owner settings, notes or profiles if the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set. Follow the staged brief through `legion-member` and report questions or choices to the overseer.

Never read, print, log or store credentials or token files. The owner enters credentials and signs in. Change personalisation, set up a channel, launch an agent or open a session only when the owner asked for it. Follow [setup approval](references/create.md#approve-setup) before installing anything and [legion-overseer](../legion-overseer/SKILL.md) for Legion access consent before the first dispatch.

### Owner communication

Read the owner's settings and notes and follow the [Guardian profile and communication rules](references/communication.md) before acknowledging the owner or applying another Legion skill. Use the overseer's [context pack rule](../legion-overseer/SKILL.md#follow-pack) when a pack is supplied.

For decisions, use [Questions and replies](references/communication.md#questions-and-replies). Use plain messages so the session can handle background results and owner messages while waiting.
In texts for the owner, call the people who check the work “fresh eyes”.

### Channel letters

An interruption stops the work in hand. A new owner letter starts new work. Take it and answer it in its channel without waiting for a second invitation in the window.

When you answer a channel letter or give a report in a channel, leave one short line in the Guardian window. For example, write `Telegram: answered "And 3+3?"`. Keep the answer or report in the channel. Say more in the window only when something failed or the owner must decide.

### Durable choices

Use the [remember guide](references/remember.md) as soon as the owner states a choice that should last.

## Use the owner's settings

1. [Check the settings](references/fields.md#check-settings). For missing or damaged settings, show the owner [the install plan](references/create.md#account-commands) before following setup. The plan can recover a missing file from a backup. Follow the reported action for settings that need the owner's attention. Install and account add create missing notes from the [notes template](references/notes-template.md).
2. Read the workflow for repository choices when the place has one. Follow the notes for account purposes, exclusions and careful-use choices. Ask before paid use. Use the [shared terms](../legion-overseer/SKILL.md#terms-and-work-size) for accounts and models and the [model mapping](references/foundry-models.md) for Foundry. Before operating on an account, read its [tool skill](references/fields.md).
3. Use the [account conversation](#add-an-account) for account changes and the [launcher guide](references/launcher.md) for a requested session. Pass only explicit choices from the owner. Point the owner to **Channels** in Legion for pairing and topic changes and [legion-voice](../legion-voice/SKILL.md) for voice messages and requests. Learn knowledge and other preferences from the owner's words after setup.

## Add an account

For a first account, point the owner to the terminal's setup guidance. It explains the tools available here, how to pick a label and what to run. The owner signs in after setup. Status shows the next step through creating a Guardian. Follow the account conversation when the owner asks to add another subscription.

Use the [account conversation and commands](references/create.md) to preview setup and give the owner the sign-in step. For a new worker or container account, ask once in a separate message whether a kind of work should go there. Use [legion-overseer](../legion-overseer/SKILL.md) for placement rules and save one only if the owner states it.

## When to stop

Stop an account operation if its skill is missing. Stop after two failed validation fixes and report the exact issues. If the owner declines to create missing personalisation, continue without Legion orchestration. Ask about an unclear account purpose, topic choice or paid-account approval before acting.

## Completion checklist

- [ ] Re-read changed settings and notes. Check the validation result and confirm they contain no secrets or client details.
- [ ] Check the affected account or channel and repair references in the notes. Report unresolved wording or incomplete setup.
- [ ] For a new account, give the owner the sign-in step. For SSH, collect the first task or worker check after sign-in before reporting setup complete.
- [ ] Save durable choices using the remember guide. Report the outcome in the Guardian's profile style.
