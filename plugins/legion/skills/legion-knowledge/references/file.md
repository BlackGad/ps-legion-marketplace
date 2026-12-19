# File a reusable lesson

For milestone lessons, the only filing decision is Reflect in [legion-overseer](../../legion-overseer/SKILL.md). Use the same criteria for a hard problem just solved. Keep ideas that change future work in any project. Leave out slips, recorded facts and one-off accidents. If the owner states a lesson in passing, [save it as a candidate](../../legion-personalisation/SKILL.md#durable-choices) for Reflect. Get the owner's yes before filing a lesson in the hub.

Write the general problem, the cause or decision with its reason, the solution, and when to use it again. Tag it with the neutral knowledge label in repository workflow. For an approved lesson, ask the [wiki skill](consult.md#use-the-wiki-skill) to ingest it into an owner topic and compile it, or use the [Markdown filing fallback](no-plugin.md). Re-read the stored note and fix or remove unsafe content before reporting completion.

Before and after writing, check:

- [ ] No client names or identifying project names.
- [ ] No source code or proprietary snippets.
- [ ] No hosts, domains, URLs, IP addresses, or physical/email addresses that identify a client.
- [ ] No secrets, credentials, tokens, or credential file contents.
- [ ] The project tag is only the neutral `label`.

Replace specifics with roles such as “the service” or “the readiness signal.” If removing specifics destroys the lesson, drop it. Save a behavior-changing lesson in the [owner's notes](../../legion-personalisation/SKILL.md#durable-choices) too, so workflow rules are available without the wiki.

After the note passes the checks, commit it in the [configured hub](consult.md). Commit only if the hub is its own git repository, meaning `git -C <hub> rev-parse --show-toplevel` prints the hub itself; otherwise skip the commit and say so. Stage by path only the files this filing changed (the note, its indexes, the log) with `git -C <hub> add -- <paths>`, never `git add -A`, then `git -C <hub> commit -m "file: <note title>"`.

## Offer a lesson upstream

Members flag a general lesson in their report so the overseer can make the offer. Check the handoff for a previous offer for the filed note. Write a fresh Markdown lesson with a stable ID, the condition, the action, the reason and a public evidence path in the Legion repository. Leave out all personal details, private sources and local paths. Skip the offer if the lesson needs private evidence.

Show the full diff for the new file and name the destination, `docs/knowledge-sources/legion-baseline/<lesson-id>.md` in `BlackGad/ps-legion-marketplace` on `main`. Record the offer against the filed note in the handoff and ask for one yes using the [owner communication rules](../../legion-personalisation/SKILL.md#owner-communication). Open a normal pull request with the approved addition only after a yes. A decline or silence closes the offer and keeps the lesson local.

## Move knowledge

Get the owner's yes to the exact transfer step, audience and destination before pushing a hub or creating a checkpoint. Keep private knowledge out of public transfers.

- **Whole hub for the same owner.** The owner pushes the hub repository to a private remote with `git -C <hub> push` and clones it as the hub on the other machine.
- **Checkpoint for another person or project.** Ask the [wiki skill](consult.md#use-the-wiki-skill) to create a sealed bundle in the destination repository after a privacy scan for its private, team or public audience. The recipient uses the wiki skill to import it into their chosen topic as source evidence. Their own articles stay intact.
