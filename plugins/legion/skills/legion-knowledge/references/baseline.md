# Import the Legion baseline

Use the hub announced by the session-start hook or resolve it as in [consult.md](consult.md). If the hub or wiki plugin is missing, report the pending result below and stop the import. The hook displays this notice with a 12-digit hex ID.

```text
Legion baseline <id> (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".
```

The bundle is `baseline/docs/knowledge/legion-baseline/` under the installed `legion-knowledge` skill directory. The helper is `bin/llm-wiki` under the installed wiki plugin root. Use the named wiki workflows or their conversational equivalents.

1. Run `llm-wiki checkpoint verify <bundle> --json`. Require success, audience `public` and status `passed`. Compare the full `checkpoint_id` from the verified `checkpoint.json` with `checkpointId` in `<hub>/topics/legion-baseline/.legion-baseline.json`. A match means the import is complete.
2. Finish any interrupted archive of this managed topic. If the active topic exists, run the wiki `archive topic legion-baseline` workflow on it whole. This includes any unfinished topic with a missing or unreadable marker. Archive the old topic before starting the new import so withdrawn rules leave active guidance.
3. Free the fixed slug for init. The wiki archive workflow uses `<hub>/topics/.archive/legion-baseline/` and reserves the slug in `<hub>/wikis.json`. Choose an unused suffix such as `legion-baseline-1`. Re-key the archived entry and update its path to that name, then rename the archived directory to match. Keep its archived status and refresh the hub index. If interrupted, finish the archive registry update or the pending directory rename before trying to archive or initialise again. Limit these repairs to the managed baseline and its archives.
4. Run the wiki `init legion-baseline` workflow. Follow `checkpoint import` with `ingest-collection` scoped to the new topic. Ingest `index.md`, `project-knowledge.md`, and `sources.md` as one collection. Carry the checkpoint ID, audience, source IDs, trust and staleness as provenance. Scope deduplication to the new topic so archived copies cannot prevent a retry.
5. Add the following instruction under `## Compile Guidance` in the new topic's `schema.md`. Then run the wiki `compile` workflow for `legion-baseline` only.

   > Cite the imported baseline for its rules. Link to relevant owner articles for exceptions and read the cited articles before applying those exceptions within their stated scope. Link to the Method index in the imported `project-knowledge.md` so it can be read on its own.

   Keep all compile writes, including backlink edits, in the baseline topic.
6. Check that compilation finished and the new topic is active. Write `<hub>/topics/legion-baseline/.legion-baseline.json` last with `{"checkpointId": "<id>"}`. Re-read it and confirm it matches the verified ID.

## Report the result

Record the result in the handoff. For every pending import, record what will let it resume. Use the console and connected channels as the owner directs.

- **Success** Say `Legion baseline <id> imported.` if the owner's notes ask for knowledge updates.
- **Pending** Tell the owner whether the hub or wiki plugin is missing and that research continues without baseline evidence. Point to [setup](llm-wiki-setup.md) for a missing hub. Resume import in a session with both.
- **Failure** Tell the owner which step failed and that import is pending. Continue research without baseline evidence.
