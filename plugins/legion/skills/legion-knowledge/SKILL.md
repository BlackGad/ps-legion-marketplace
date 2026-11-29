---
name: legion-knowledge
description: Use when the session says the Legion baseline is not imported, the owner asks about the baseline or lessons learned elsewhere, overseer research begins, two attempts fail, a failure looks familiar, or a milestone closes.
---

# Cross-project knowledge

## Identity and hard rules

For any agent tool operation, read the selected account's tool skill using [consult.md](references/consult.md). Stop if that tool skill is missing; do not guess commands or capabilities.

Use this planner to decide when to consult or file durable, cross-project lessons. Load `legion-personalisation` and its notes first. Read `knowledgeEnabled` in personalisation and the neutral label in the repository workflow using [consult.md](references/consult.md). Speak to the owner in plain words. Show commands only when asked or when they must run them themselves.

- The session start lists the hub (topics and note titles) when knowledge is on; consult from that list. Members open only the notes whose titles match their task.
- Consult at research before planning, after two failed attempts at one problem, or when a failure looks familiar.
- File at milestone close-out and immediately after a hard problem is solved.
- Before filing, generalise and remove client names, source code, hosts, addresses, and secrets. Tag the entry with the project's neutral label. Rewrite an unsafe example or drop it.
- A lesson that changes future behavior also goes into the owner's notes using [file.md](references/file.md); no workflow rule may depend only on the wiki.
- Only the overseer imports the baseline or offers a lesson upstream. The import runs without owner questions and leaves the owner's topics untouched.
- Never install llm-wiki or dependencies yourself.

If `knowledgeEnabled` is missing or false, stop.

## Baseline

When the hook says the baseline is not imported or the owner asks to import it, the overseer follows [baseline.md](references/baseline.md). Without the wiki plugin, leave the import pending and continue quietly. Explain the pending import if the owner asks.

Verify the shipped checkpoint, archive the previous baseline whole, then create a fresh topic, import and compile. On a retry, clear the unfinished topic and start again. Write the import marker last. Record the result in the handoff and give one plain result line on the console and connected channels only if the owner's notes ask for knowledge updates.

## Consult or file

1. Confirm the configured hub exists. Report a missing hub and refer to [setup](references/llm-wiki-setup.md).
2. Read the owner's notes and relevant owner topics first. Consult the active baseline for gaps. An owner lesson wins within its stated scope without a question. Cite the source that decided the issue. Codex and Copilot can read both as Markdown without the wiki plugin. See [consult.md](references/consult.md).
3. File new lessons in an owner topic using [file.md](references/file.md) and the installed wiki skill, or use [no-plugin.md](references/no-plugin.md). Re-read the stored note and fix or remove unsafe content before reporting completion.
4. When a filed lesson applies generally, the overseer prepares a fresh public rewrite, shows the exact diff and destination, and asks once. A yes authorizes a normal pull request. A decline or silence keeps the lesson local. Follow [file.md](references/file.md#offer-a-lesson-upstream).

## Stop conditions

Stop a lookup or filing if the hub is missing. If the lesson cannot be expressed without client details, do not file it.
Stop the import if the marker already matches the verified checkpoint or an import step fails. Leave a failed import pending. Stop the upstream offer if the rewrite lacks public evidence or owner approval.

## Verification

- [ ] Lookup cites the note actually read, or accurately reports no match.
- [ ] Filed lesson is general, tagged with the neutral label, and re-read for sensitive details.
- [ ] Behavior-changing lessons are also in the owner's notes.
- [ ] The active baseline was compiled before the marker was written, and the owner's topics stayed untouched.
- [ ] An upstream pull request matches the public diff the owner approved.
