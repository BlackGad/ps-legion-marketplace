# Import the Legion baseline

Use the hub announced by the session-start hook or resolve it as in [consult.md](consult.md). If the hub or wiki plugin is missing, [record why the import is pending](#report-the-result) and stop the import. Use the installed wiki workflows or their conversational equivalents. Confirm they target this same hub before changing it.

## Completion record

`<hub>/.legion-baseline.json` has `{"checkpointId": "sha256:<64 lowercase hex>", "topic": "legion-baseline-<first 12 hex>"}`. The topic is eligible for lookup only when both fields agree and the named directory exists directly under `<hub>/topics/`. Reject linked topic directories. A missing or invalid record leaves readers with owner evidence only.

## Import and switch

1. Verify `baseline/docs/knowledge/legion-baseline/` under the installed skill directory using `bin/llm-wiki checkpoint verify <bundle> --json` from the installed wiki plugin. Require audience `public`, status `passed` and zero overrides. Derive the topic name from the verified full checkpoint ID. If that ID is already completed and active, stop without writes.
2. Claim the hub using one exclusive directory creation (`Path.mkdir()` without `exist_ok`) at `<hub>/.legion-baseline-import/`. If it exists, continue consulting under the current completion record and leave the import to the holder. Record the holder's host and session in the claim. Re-read the completion record and stop if it now matches the active import or if an existing record is malformed.

   Release your claim on success or a handled stop. After a hard interruption, resume the holder's session or have one overseer clear the claim during a pause in imports, after confirming the holder has stopped. A hub replicated across machines needs one designated importing overseer because the claim is exclusive only on a shared filesystem.
3. Check the target in `wikis.json` and under `topics/` and `topics/.archive/`. For a new target, create its directory exclusively, then write `.legion-baseline-owner` inside it with the full verified ID before populating it. For a retry, require this receipt with the exact full ID and require any existing registry entry to point to that live directory. Stop on any other occupied name, including an archive or a reservation whose receipt was never written. Reject links and junctions at managed paths. For a retry, keep completed work and resume the first incomplete step.
4. Use the wiki `init` layout in the owned directory, answering its scope prompt with “Legion's public lessons and methods.” Defer registration until compilation succeeds. Follow `checkpoint import` with `ingest-collection` scoped to the owned topic by its exact path. Ingest all five bundle files as one collection with the checkpoint ID, audience, source IDs, trust and staleness as provenance. Deduplicate within this topic by checkpoint ID and path/hash. Add the following to `## Compile Guidance` in its `schema.md` and run the wiki `compile` workflow on this topic only.

   > Cite the imported baseline for its rules. Link to relevant owner articles for exceptions and read the cited articles before applying those exceptions within their stated scope. Link to the Method index in the imported `project-knowledge.md` so it can be read on its own.

   Use only the new checkpoint for baseline rules. Keep all compile writes, including backlink edits, in the owned topic.
5. Register the compiled topic and archive the predecessor named by the old completion record using `archive topic <previous-topic>`. Before archiving, require a valid record and the matching `.legion-baseline-owner` receipt on the exact topic. Confirm the registry resolves to that path. If a prior attempt already moved it, require the matching receipt at the archive path and no live copy, then finish only its archive bookkeeping. Stop on ambiguous ownership, a conflicting registry path or an occupied archive destination. With no completion record, skip predecessor archival.
6. Confirm the new topic is compiled and registered and the predecessor is archived. Publish the completion record last using a temporary file in the hub and atomic replacement. Re-read it before releasing the claim.

## Report the result

Record the result in the handoff. For a pending import, record the reason and what will let it resume. Continue research using [the same lookup order](consult.md). Use the console and connected channels as the owner directs.

- **Success** Say `Legion baseline <id> imported.` if the owner's notes ask for knowledge updates.
- **Pending** Tell the owner which step is waiting or failed. Point to [setup](llm-wiki-setup.md) for a missing hub. A session with the wiki plugin can resume once the blocker clears.
