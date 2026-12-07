---
name: legion-personalisation
description: Use when any legion skill starts, setup is missing or invalid, or the owner asks to add/update/remove an agent or account, change preferences or channels, add a minion, extend the legion, or retire a minion.
---

# Owner personalisation

## Identity and hard rules

For any agent tool operation, read the selected account's tool skill using [fields.md](references/fields.md). Stop if that tool skill is missing; do not guess commands or capabilities.

Use the shared [terms](../legion-overseer/references/terms.md) to recognize the owner's words for accounts and model preferences.

This context provider grounds every legion mode. Read both the owner's settings and notes before applying another legion skill. Use [fields.md](references/fields.md) for their locations and validation, and [create.md](references/create.md) for an alternate home. Speak to the owner in plain words; show commands only when asked or when they must run them themselves.

- Read the Guardian's profile with the notes, before the first acknowledgement. Every owner-facing message follows it on the console and every channel. The session-start line names it ("You are Guardian <id>; profile: <path>"). The profile holds persona and tone, how to address the owner, question and acknowledgement style, message length and progress habits, format per medium, and voice; for these it wins over the notes. Read it again at each dispatch, member resume and review round, and after any edit. Legion's fixed texts (launcher questions and errors, update results, receiver warnings) keep their wording. Never show the profile path to the owner. In a "No Guardian" session the notes take the profile's place.
- Never read, print, log, or store credentials or token files. Store account identity, folders and verified channel bindings only.
- Ask the owner exactly one question per message or dialog, then wait for the answer before asking the next. Never bundle questions or offer "accept all recommendations" for a list of choices. Put the recommended option first.
- The session console and each connected channel (for example Telegram) are independent channels with the same priority. Ask every owner question in all of them: in the console as a normal message, and through each connected channel with the same options in plain words (recommended first). An answer from any of them counts; then confirm in the others that it is answered. While a channel is connected, never use a blocking terminal question dialog (for example Claude Code's AskUserQuestion, or any prompt that waits for terminal input): it blocks the session and incoming channel messages go unanswered. Keep the session responsive while waiting. When a request arrives through a connected remote channel, first acknowledge it there at once, then work and send the real answer as a follow-up. If the channel supports reactions (for example Telegram), confirm receipt with an emoji reaction on the owner's message instead of a text message, and vary the emoji, unless the profile specifies another acknowledgement style; send a short text acknowledgement instead only when text better describes the next operation (a long or multi-step job, a wait, the result of a choice). Without reaction support, send the short message. The profile sets the tone of the acknowledgement, reaction included (for example a playful "Your wish is my command."); without a stated tone keep it short and plain. Send progress reports and "done" notices to the console and to each connected channel, in the profile's tone and format. Without a connected channel, ask in the session as usual; a dialog is fine then. A legion member never messages the owner; it reports questions to the overseer, who asks on all channels.
- Change personalisation only when the owner requested it. Keep project facts in the repo and personal habits in notes. Save preferences, rulings and lessons that must persist in shared legion files first so work can continue in any tool; this is the one guide for where each goes. When the owner states one, the overseer saves it at once with `remember`, choosing the scope by meaning, as [remember.md](references/remember.md) says: a choice for this repository (routing, models, workflow) goes to the repository scope; a personal choice for every repository goes to the global scope; a lesson that might help any project goes to the knowledge scope for the next Reflect to propose. Tone, persona, format, question style, message preferences and voice go in the awake Guardian's `profile.md`. Current work state, rulings and next action go in `.legion/state/handoff.md` (overseer only) or the milestone spec/plan. A tool's private memory may hold a copy of a fact, never the only one: whenever writing there, also save the fact with `remember`. A member reports the owner's words and its proposed scope to the overseer and does not write.
- Leave legion access consent to the overseer's [first dispatch](../legion-overseer/references/task-loop.md#first-legion-dispatch). Setup asks only which agents to add and for one yes to install legion into them.
- Use unique account names that do not conflict with installed commands. Create accounts and configure their CLI programs through the matching tool skill. See [fields.md](references/fields.md) for account naming and sign-in.
- Account add prepares the selected profile. Local add installs Legion into that profile if needed. Use approval already given in the conversation for any install on the displayed plan.
- Never install a tool, launch an agent, or open an overseer window without authorization. The session launcher offer asks first; direct launcher invocation is itself a request to launch.

## Use the owner's settings

1. Read and validate existing settings, then read notes. If settings are missing, use [create.md](references/create.md); if invalid, explain the validation issues and make only owner-requested corrections. During setup, create missing notes from [notes-template.md](references/notes-template.md).
2. Read repository workflow for repository choices. Keep repository facts there.
3. Follow account preferences in notes. Pass a model only as [model tiers](../legion-overseer/references/task-loop.md#model-tiers) allow. Save new owner preferences using the shared memory rule above. Follow exclusions and careful-use choices. Ask before paid use. Use the selected tool skill. For new accounts, use the [account conversation](#add-an-account).
4. Set up channels only when the owner asks. Route them through their kind skill. Learn knowledge and other preferences from the owner's words after setup. Use the [launcher guide](references/launcher.md) for commands; follow its launch flow only when a launch is requested. Pass explicit choices derived from the owner's words. Use [legion-voice](../legion-voice/SKILL.md) for voice messages and voice requests on any channel.
5. Re-read changed settings and notes. Check that no secret or client detail entered them.

## Add an account

Read the placement from the owner's words. “Secured”, “isolated”, “sandboxed”, “safe” and “contained” mean a local container. “Remote” means SSH. Use the named SSH worker or the single enrolled SSH worker. If several are enrolled and the owner has not chosen, show the names and ask which to use. For a new SSH worker, get its alias and have the owner verify its host key and prepare a dedicated login. “Simple”, “generic”, “default” and an unqualified account request mean local.

Run a preview. Ask once only if the plan includes installing something, and show the commands and any steps the owner must take. Use the owner's existing add request to apply a plan with no installs. Reuse the ID printed in the plan. The owner performs sign-in. Finish with one plain sentence naming what opens and saying the login stays in the account's folder. Put the exact sign-in command alone on the last line. For Foundry, share the provider sign-in instructions. Follow the [commands and examples](references/create.md).

## Stop and verification

Stop after two failed validation fixes and report the exact issues. If the owner declines to create missing personalisation, continue without legion orchestration. Do not infer a missing account purpose, channel target, or paid-account approval.

- [ ] Settings and notes were both read, or missing files were handled through the create flow.
- [ ] Every settings edit was re-read.
- [ ] New or existing accounts were handled through the selected tool skill, legion was installed with the owner's yes, and no secret was handled.
