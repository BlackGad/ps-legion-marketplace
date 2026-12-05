---
name: legion-knowledge
description: Use when the session says the Legion baseline is not imported, the owner asks about the baseline or lessons learned elsewhere, the overseer researches or plans work, two attempts fail, or a failure looks familiar.
---

# Cross-project knowledge

## Identity and hard rules

For any agent tool operation, read the selected account's tool skill using [consult.md](references/consult.md). Stop if that tool skill is missing; do not guess commands or capabilities.

Use this planner to decide when to consult or file durable, cross-project lessons. Load `legion-personalisation` and its notes first. Read `knowledgeEnabled` in personalisation and the neutral label in the repository workflow using [consult.md](references/consult.md). Speak to the owner in plain words. Show commands only when asked or when they must run them themselves.

- The session start lists the hub (topics and note titles) when knowledge is on; consult from that list. Members open only the notes whose titles match their task.
- Consult during research and planning, after two failed attempts at one problem, or when a failure looks familiar.
- Keep shared knowledge a treasure, not a pile: file only an idea that changes future work in any project, never a slip or a fact. A milestone's [Reflect](../legion-overseer/references/milestone-flow.md#reflect) stage is where lessons are found and proposed; a hard problem just solved may offer one too, held to the same strictness and the owner's yes. A lesson the owner states in passing is saved to the knowledge scope with `remember`, as the [personalisation guide](../legion-personalisation/SKILL.md#identity-and-hard-rules) says; the closing lesson stage reads those candidates, and nothing reaches the hub without the owner's yes.
- Before filing, generalise and remove client names, source code, hosts, addresses, and secrets. Tag the entry with the project's neutral label. Rewrite an unsafe example or drop it.
- A lesson that changes future behavior also goes into the owner's notes using [file.md](references/file.md); no workflow rule may depend only on the wiki.
- Only the overseer imports the baseline or offers a lesson upstream. Import leaves the owner's topics untouched and asks only before clearing a stale claim.
- Never install llm-wiki or dependencies yourself.
- When moving knowledge, do nothing until the owner says yes to the exact step. Never push the hub or create a checkpoint without that yes, and never publish private knowledge.

If `knowledgeEnabled` is missing or false, stop.

## Baseline

When the hook says the baseline is not imported or the owner asks to import it, the overseer follows [baseline.md](references/baseline.md) and records the result.

## Consult or file

These steps serve the moments in the list above, not a milestone's closing lesson stage, which follows its own pointer on line 16.

1. Confirm the configured hub exists. For a missing hub, follow the [pending guidance](references/baseline.md#report-the-result).
2. Follow [consult.md](references/consult.md) for lessons and for selecting methods when planning.
3. File new lessons in an owner topic using [file.md](references/file.md) and the installed wiki skill, or use [no-plugin.md](references/no-plugin.md). Re-read the stored note and fix or remove unsafe content before reporting completion.
4. When a filed lesson applies generally, the overseer prepares a fresh public rewrite, shows the exact diff and destination, and asks once. A yes authorizes a normal pull request. A decline or silence keeps the lesson local. Follow [file.md](references/file.md#offer-a-lesson-upstream).

## Move knowledge

When the owner asks to take knowledge elsewhere, explain the two ways and follow [file.md](references/file.md#move-knowledge).

- **The whole hub, same owner, another machine.** The owner pushes the hub to a private remote and clones it there.
- **A checkpoint, another person or project.** A sealed bundle, privacy-scanned for a private, team or public audience, that the other side imports as source evidence without overwriting their own articles.

## Stop conditions

Stop a lookup or filing if the hub is missing. If the lesson cannot be expressed without client details, do not file it.
Stop the import when the verified checkpoint is already active, another claim remains, ownership is unclear, or an import step fails. Record any pending import and continue consulting. Stop the upstream offer if the rewrite lacks public evidence or owner approval.

## Verification

- [ ] Lookup cites the note actually read, or accurately reports no match.
- [ ] Filed lesson is general, tagged with the neutral label, and re-read for sensitive details.
- [ ] Behavior-changing lessons are also in the owner's notes.
- [ ] The completion record names the new baseline only after compilation and any predecessor archive. The owner's topics stayed untouched.
- [ ] An upstream pull request matches the public diff the owner approved.

### Guided baseline switch

For import or consult changes, use the shipped baseline as A. Copy its source into scratch, edit one lesson and remove another for B.
Rebuild and seal B as `docs/knowledge-sources/legion-baseline/README.md` describes. Use an isolated hub with a checksummed owner topic that overrides the changed lesson in one case.
Run the check with `HOME` (and `USERPROFILE` on Windows) set to a scratch folder whose `.config/llm-wiki/config.json` names the throwaway hub, so the owner's hub is never touched.

1. Import A and consult inside and outside the exception's scope. Run A again and compare the hub files, including the registry, topic and completion record. Confirm the second import wrote nothing.
2. Put an owner fixture at B's intended name. Attempt B and confirm the fixture and A are unchanged. Set the fixture aside, then pause after B is registered and compiled, before archiving A. You can simulate a holder and a contender. Check that the contender writes nothing and the hook and lookup still use A.
3. Resume the holder. Confirm A is archived under its original name and B is indexed before the record names B.
4. Repeat with the real wiki plugin. Use native `init` and `checkpoint import`, compile and query with `--wiki <topic>`. Verify the archive and that the answer from `query --wiki <topic>` agrees with a direct read of the compiled pages. Check that the owner exception wins in scope, B applies elsewhere, and the withdrawn rule is absent in query and after a full compile. Compare fixture checksums and confirm the claim is gone.
