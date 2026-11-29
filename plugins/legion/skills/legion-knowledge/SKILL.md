---
name: legion-knowledge
description: Use when the session says the Legion baseline is not imported, the owner asks about the baseline or lessons learned elsewhere, the overseer researches or plans work, two attempts fail, a failure looks familiar, or a milestone closes.
---

# Cross-project knowledge

## Identity and hard rules

For any agent tool operation, read the selected account's tool skill using [consult.md](references/consult.md). Stop if that tool skill is missing; do not guess commands or capabilities.

Use this planner to decide when to consult or file durable, cross-project lessons. Load `legion-personalisation` and its notes first. Read `knowledgeEnabled` in personalisation and the neutral label in the repository workflow using [consult.md](references/consult.md). Speak to the owner in plain words. Show commands only when asked or when they must run them themselves.

- The session start lists the hub (topics and note titles) when knowledge is on; consult from that list. Members open only the notes whose titles match their task.
- Consult during research and planning, after two failed attempts at one problem, or when a failure looks familiar.
- File at milestone close-out and immediately after a hard problem is solved.
- Before filing, generalise and remove client names, source code, hosts, addresses, and secrets. Tag the entry with the project's neutral label. Rewrite an unsafe example or drop it.
- A lesson that changes future behavior also goes into the owner's notes using [file.md](references/file.md); no workflow rule may depend only on the wiki.
- Only the overseer imports the baseline or offers a lesson upstream. The import runs without owner questions and leaves the owner's topics untouched.
- Never install llm-wiki or dependencies yourself.

If `knowledgeEnabled` is missing or false, stop.

## Baseline

When the hook says the baseline is not imported or the owner asks to import it, the overseer follows [baseline.md](references/baseline.md) and records the result.

## Consult or file

1. Confirm the configured hub exists. For a missing hub, follow the [pending guidance](references/baseline.md#report-the-result).
2. Follow [consult.md](references/consult.md) for lessons and for selecting methods when planning.
3. File new lessons in an owner topic using [file.md](references/file.md) and the installed wiki skill, or use [no-plugin.md](references/no-plugin.md). Re-read the stored note and fix or remove unsafe content before reporting completion.
4. When a filed lesson applies generally, the overseer prepares a fresh public rewrite, shows the exact diff and destination, and asks once. A yes authorizes a normal pull request. A decline or silence keeps the lesson local. Follow [file.md](references/file.md#offer-a-lesson-upstream).

## Stop conditions

Stop a lookup or filing if the hub is missing. If the lesson cannot be expressed without client details, do not file it.
Stop the import when the verified checkpoint is already active, the hub is claimed, ownership is unclear, or an import step fails. Record any pending import and continue consulting. Stop the upstream offer if the rewrite lacks public evidence or owner approval.

## Verification

- [ ] Lookup cites the note actually read, or accurately reports no match.
- [ ] Filed lesson is general, tagged with the neutral label, and re-read for sensitive details.
- [ ] Behavior-changing lessons are also in the owner's notes.
- [ ] The completion record names the new baseline only after compilation and any predecessor archive. The owner's topics stayed untouched.
- [ ] An upstream pull request matches the public diff the owner approved.

### Guided baseline switch

For changes to import or consult, the overseer runs this check in an isolated, wiki-capable hub. Seal two synthetic public checkpoints. Give A a rule B replaces and a second rule B withdraws. Add an owner topic with an exception scoped to one case, then checksum the owner topic.

1. Import A and consult inside and outside the exception's scope. Run A again and compare the hub files, including the registry, topic and completion record. Confirm the second import wrote nothing.
2. Put an owner fixture at B's intended name. Attempt B and confirm the fixture and A are unchanged. Set the collision fixture aside yourself, then start two overseers against this hub. Only the claim holder may import. The other must continue its lookup using A.
3. Interrupt the holder after B has been populated but before archiving A. Check the hook listing and consultation with and without the wiki plugin. A is still eligible and B stays hidden. Resume the interrupted import and check that B is the only completed active baseline and A is archived at its original name.
4. Check that the owner exception still wins, B fills the gap outside its scope, and the withdrawn rule is absent in normal query and a fresh compile. Compare owner topic and collision fixture checksums and confirm the claim is gone.
