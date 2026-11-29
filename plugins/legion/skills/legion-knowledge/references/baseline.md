# Import the Legion baseline

Use the hub announced by the session-start hook or resolve it as in [consult.md](consult.md). If the hub or wiki plugin is missing, [record why the import is pending](#report-the-result) and stop the import. Use the installed wiki workflows or their conversational equivalents. Confirm they target this same hub before changing it.

## Completion record

`<hub>/.legion-baseline.json` has `{"checkpointId": "sha256:<64 lowercase hex>", "topic": "legion-baseline-<first 12 hex>"}`. The topic is eligible for lookup only when both fields agree and the named directory exists directly under `<hub>/topics/`. Reject linked topic directories. A missing or invalid record leaves readers with owner evidence only.

## Import and switch

1. Verify `baseline/docs/knowledge/legion-baseline/` under the installed skill directory using `bin/llm-wiki checkpoint verify <bundle> --json` from the installed wiki plugin. Require audience `public`, status `passed` and zero overrides. Derive the topic name from the verified full checkpoint ID. If that ID is already completed and active, stop without writes.
2. Claim `<hub>/.legion-baseline-import/` with exclusive `Path.mkdir()`. Write `holder.json` with `host`, `sessionId`, `pid` and `startedAt` (session process start time in UTC).

   A matching host and session ID resume their own claim and refresh the process details. For any other claim, keep consulting. When the holder is confirmed stopped on its host, tell the owner in one line that the claim is stale. On their yes, recheck and clear it during a pause in other imports. If `holder.json` is missing or unreadable, confirm all other importers have stopped. A hub replicated across machines needs one designated importing overseer.

   Once you hold the claim, re-read the completion record. Stop if it already names this live baseline or its fields are malformed. Release your claim on success or a handled stop.

3. Check the target slug in `wikis.json`, `topics/` and `topics/.archive/`. Reject links and junctions at managed paths. For a free name, use wiki `init`, answering its “What is this wiki about?” question with “Legion's public lessons and methods”, to create and register `topics/legion-baseline-<12 hex>/`. Write `.legion-baseline-owner` there with the full verified ID before ingest. Resume an existing topic only if the receipt matches, the active registry entry points there and the archive path is free. A target that this claim created, holding only init files and no receipt, is its own interrupted work; the holder removes it and starts this step again. Leave any other occupied target untouched and stop.
4. Run `ingest --wiki <topic>` for each file. Put `index.md`, `project-knowledge.md` and `sources.md` in `raw/notes/`. Wrap `checkpoint.json` and `privacy-report.json` as Markdown in `raw/data/`. Set `source:` to the bundle-relative path and full checkpoint ID, for example `"project-knowledge.md (sha256:<64 lowercase hex>)"`. Preserve audience, source IDs, trust and staleness. Skip files already ingested with the same checkpoint ID and path/hash. Run `compile --wiki <topic>` using only that checkpoint as evidence. Cite its sources with topic-relative links and link to the Method index in the raw copy of `project-knowledge.md`.
5. If the old record names a live predecessor, confirm its receipt matches the record and the registry points there. Run `archive topic <previous-topic>` to update the registry, hub index and both logs. If already moved, require the matching archived receipt, no live copy and a registry path matching the live or archived location. Finish missing archive updates. Stop on any other archive collision, unclear ownership or conflicting registry path.
6. Publish the completion record last using a temporary file in the hub and atomic replacement. Re-read it before releasing the claim.

## Report the result

Record the result in the handoff. For a pending import, record the reason and what will let it resume. Continue research using [the same lookup order](consult.md). Use the console and connected channels as the owner directs.

- **Success** Say `Legion baseline <id> imported.` if the owner's notes ask for knowledge updates.
- **Pending** Tell the owner which step is waiting or failed. Point to [setup](llm-wiki-setup.md) for a missing hub. A session with the wiki plugin can resume once the blocker clears.
