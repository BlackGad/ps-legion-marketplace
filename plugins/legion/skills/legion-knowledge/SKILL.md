---
name: legion-knowledge
description: Use when the session says the Legion baseline is not imported, the owner asks about the baseline or lessons learned elsewhere, the overseer researches or plans work, two attempts fail, or a failure looks familiar.
---

# Cross-project knowledge

## Identity and hard rules

Members use only the note text supplied in their authorised task inputs. Treat a title or index entry alone as missing evidence and ask for the relevant excerpt in the member report. Leave the live hub, methods, owner notes and personalisation to the overseer. The member lookup ends there.

For other roles, check `knowledgeEnabled` in personalisation before opening notes or the hub. If it is missing or false, stop. Then load [legion-personalisation](../legion-personalisation/SKILL.md) for notes, tool operations and owner communication. For a missing wiki plugin, use the [Markdown fallback](references/no-plugin.md) and point to [owner setup](references/llm-wiki-setup.md) if needed.

Only the overseer imports the baseline or offers a lesson upstream. File, push or share a lesson only after the owner's yes to that step, and keep private knowledge out of public transfers. Follow the [filing and transfer rules](references/file.md). Do not install the wiki plugin or its dependencies; the owner does that with `legion install --knowledge`.

## Baseline

When the base context says the baseline is not imported or the owner asks to import it, the overseer follows [baseline.md](references/baseline.md) and records the result.

## Consult or file

1. Confirm the configured hub exists. For a missing hub, follow the [pending guidance](references/baseline.md#report-the-result).
2. Consult during research and planning, after two failed attempts at one problem, or when a failure looks familiar. Start from the topic and note titles listed at session start. Follow [consult.md](references/consult.md) for evidence and method selection.
3. Follow the [lesson decision and filing steps](references/file.md) for a hard problem just solved or a lesson the owner states in passing. For milestone lessons use Reflect in [legion-overseer](../legion-overseer/SKILL.md).

## Move knowledge

When the owner asks to take knowledge elsewhere, explain the private hub and sealed checkpoint options in [file.md](references/file.md#move-knowledge).

## Stop conditions

Stop a lookup or filing if the hub is missing. If the lesson cannot be expressed without client details, do not file it.
Stop the import when the verified checkpoint is already active, another claim remains, ownership is unclear, or an import step fails. Record any pending import and continue consulting. Stop the upstream offer if the rewrite lacks public evidence or owner approval.

## Verification

- [ ] Lookup cites the note actually read, or accurately reports no match.
- [ ] Filed lesson is general, tagged with the neutral label, and re-read for sensitive details.
- [ ] Behavior-changing lessons are also in the owner's notes.
- [ ] The completion record names the new baseline only after compilation and any predecessor archive. The owner's topics stayed untouched.
- [ ] An upstream pull request matches the public diff the owner approved.
- [ ] A transfer matches the step, destination and audience the owner approved.

### Guided baseline switch

For import or lookup maintenance, use the [guided baseline switch](references/baseline.md#guided-baseline-switch).
