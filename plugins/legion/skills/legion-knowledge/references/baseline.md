# Import the Legion baseline

Use the hub announced by the session-start hook or resolve it as in [consult.md](consult.md). If the hub or wiki plugin is missing, [record why the import is pending](#report-the-result) and stop the import. Use the installed wiki workflows or their conversational equivalents. Confirm they target this same hub before changing it.

## Completion record

`<hub>/.legion-baseline.json` has `{"checkpointId": "sha256:<64 lowercase hex>", "topic": "legion-baseline-<first 12 hex>"}`. The topic is eligible for lookup only when both fields agree and the named directory exists directly under `<hub>/topics/`. Reject linked topic directories. A missing or invalid record leaves readers with owner evidence only.

## Import and switch

1. Verify `baseline/docs/knowledge/legion-baseline/` under the installed skill directory using `bin/llm-wiki checkpoint verify <bundle> --json` from the installed wiki plugin. Require audience `public`, status `passed` and zero overrides. Derive the topic name from the verified full checkpoint ID. If that ID is already completed and active, stop without writes.
2. Claim `<hub>/.legion-baseline-import/` with exclusive `Path.mkdir()`. Write `holder.json` with `host`, `sessionId`, `pid` and `startedAt` (session process start time in UTC).

   A matching host and session ID resume their own claim and refresh the process details. For any other claim, keep consulting. When the holder is confirmed stopped on its host, tell the owner in one line that the claim is stale. On their yes, recheck and clear it during a pause in other imports. If `holder.json` is missing or unreadable, confirm all other importers have stopped. A hub replicated across machines needs one designated importing overseer.

   Once you hold the claim, re-read the completion record. Stop if it already names this live baseline or its fields are malformed. Release your claim and discard its unpublished staging on success or a handled stop.

3. Check the target slug in `wikis.json`, `topics/` and `topics/.archive/`. Reject links and junctions at managed paths. If a live target has a `.legion-baseline-owner` receipt with the full verified ID, any registry entry points there and its archive path is free, resume at step 5. Stop on any other occupied target. For a new target, stage it at `<claim>/<topic>/` and put the receipt there before compiling. A receiptless directory under your own claim is your interrupted staging. Resume it or discard it and start again.
4. Use the wiki `init` layout in the staging directory with scope “Legion's public lessons and methods.” Use the workflow steps directly against that directory, skipping registration and hub writes. For this plain folder, run `ingest` separately on `index.md`, `project-knowledge.md`, `sources.md`, `checkpoint.json` and `privacy-report.json`. Keep the checkpoint ID, audience, source IDs, trust and staleness as provenance. Skip files already ingested with the same checkpoint ID and path/hash. Run `compile` only there, using the new checkpoint as evidence and keeping links relative to the topic. Cite its sources and link to the Method index in the raw copy of `project-knowledge.md`.
5. Archive the predecessor named by the old record before registering the new topic. Confirm its receipt matches the record and the registry points to its directory, then use `archive topic <previous-topic>` with the workflow's registry, hub index and both log updates. If already moved, require the matching archived receipt and no live copy. Its registry may still point to the former live path. Finish any missing bookkeeping. Stop on any other archive collision, unclear ownership or conflicting registry path. With no record, skip archival.
6. Move the compiled staging directory with its receipt to `topics/<topic>/` without replacing an existing target, or reuse the already moved topic from step 3. Complete the wiki `init` registration step. Publish the completion record last using a temporary file in the hub and atomic replacement. Re-read it before releasing the claim. Between archival and publication, readers have owner evidence only.

## Report the result

Record the result in the handoff. For a pending import, record the reason and what will let it resume. Continue research using [the same lookup order](consult.md). Use the console and connected channels as the owner directs.

- **Success** Say `Legion baseline <id> imported.` if the owner's notes ask for knowledge updates.
- **Pending** Tell the owner which step is waiting or failed. Point to [setup](llm-wiki-setup.md) for a missing hub. A session with the wiki plugin can resume once the blocker clears.
