# Import the Legion baseline

Use the hub announced by the session-start hook or resolve it as in [consult.md](consult.md). A missing hub leaves import pending. The hook prints this notice:

```text
Legion baseline <id> is not imported; follow legion-knowledge "Baseline".
```

The bundle is `baseline/docs/knowledge/legion-baseline/` under the installed `legion-knowledge` skill directory. Use the installed wiki plugin's bundled `llm-wiki` helper and its checkpoint, archive, topic init and compile workflows. The commands for those workflows may be conversational in your CLI.

1. Run `llm-wiki checkpoint verify <bundle> --json`. Require success, audience `public` and status `passed`. Take the ID from `checkpoint_id` in the verified output. Compare it with `checkpointId` in `<hub>/topics/legion-baseline/.legion-baseline.json`. A match means the import is complete.
2. Finish any interrupted archive of this managed topic. If the active topic exists, run the wiki workflow `archive topic legion-baseline` on it whole. This includes any unfinished topic with a missing or unreadable marker. Archive the old topic before starting the new import so withdrawn rules leave active guidance.
3. Free the fixed slug for init. The wiki archive workflow uses `<hub>/topics/.archive/legion-baseline/` and reserves the slug in `<hub>/wikis.json`. Choose an unused suffix such as `legion-baseline-1`. Re-key the archived entry and update its path to that name, then rename the archived directory to match. Keep its archived status and refresh the hub index. If interrupted, finish the archive registry update or the pending directory rename before trying to archive or initialise again. Limit these repairs to the managed baseline and its archives.
4. Initialise a fresh `legion-baseline` topic. Follow the wiki checkpoint import workflow for the verified bundle. Ingest all five files as one collection in this topic, preserving the checkpoint ID, audience, source IDs, trust and staleness. Keep deduplication scoped to the new topic so archived copies cannot prevent a retry.
5. Add this instruction under `## Compile Guidance` in the new topic's `schema.md` and compile only `legion-baseline`:

   > Cite the imported baseline for its rules. Link to relevant owner articles for exceptions and read the cited articles before applying those exceptions within their stated scope.

   Keep all compile writes, including backlink edits, in the baseline topic.
6. Check that compilation finished and the new topic is active. Write `<hub>/topics/legion-baseline/.legion-baseline.json` last with `{"checkpointId": "<id>"}`. Re-read it and confirm it matches the verified ID.

A successful import can be reported as `Legion baseline <id> imported.`
