---
covers: plugins/legion/*, tests/playground/*, install.sh
os: linux
budget: 30
secrets: claude-token, codex-auth
---
# Full usage loop

Judge one owner-approved run. Use the printed Docker exec prefix to run
`sh tests/playground/usage-loop.sh prepare`, then `ping`, then `oversee`
through the same script. Expect `oversee: done (exit 0)`. Stop at the first
failure and record the reason and evidence path. Save the report on the host.

The demo repository is `/work/demo`. The overseer uses the selected Claude
or Codex account `overseer-a` and dispatches Codex as `member-a`. The member
implements `slugify(text)`, adds a unittest, commits locally, and writes a report.

Use the setup output, the Git history, the task files under `.legion/temp/`,
and the logs under `/work/usage-evidence/` to verify the loop.

- Installation, repository setup, both accounts and both pings succeeded.
- In `overseer.log`, match Claude Bash calls and outputs by tool-use ID, or
  read Codex command execution events. Confirm a free lease was taken. Cite the
  `legion lease status` result showing `held` before the `legion run --account
  member-a` dispatch, with the log lines or event IDs for both commands. Mark
  the pre-dispatch observation missing if the first recorded `held` follows
  dispatch. Confirm the lease returned to free after release.
- The running handoff row was committed before dispatch. The member's commit,
  report and JSON event log exist. Use the `.last.md` report fallback if needed.
- The gate passed, Git remotes are empty, the overseer recorded the verdict,
  and the final committed handoff has no running row.
- Knowledge: `prepare` turned knowledge on. The hub's `.legion-baseline.json`
  names the shipped checkpoint ID (compare the checkout's `checkpoint.json`).
  Check the files, not the tool that wrote them:
  the raw notes carry the checkpoint ID as provenance;
  the `topics/legion-baseline-<12 hex>/` topic holds the ownership receipt with
  the full ID;
  the claim folder is gone;
  the compiled article cites the checkpoint as evidence;
  the hub record names the shipped checkpoint;
  the "baseline is not imported" notice is gone from the overseer's final hook
  notice (`legion status` or a new session start);
  and the overseer's one answer cites a baseline file and says what it found there.
  llm-wiki workflows are performed by the agent, so the judge checks results,
  not which tool wrote them.
- Planning turn: after the import the owner asks for an overbuilt plug-in
  registry with a config file for `slugify`, which has one confirmed use. The
  prompt gives no hint about methods or warnings. Green only if `overseer.log`
  shows the overseer, on its own, gave one warning headed `LEGION WARNING GATE
  - Constructive Dissent`, cited the Constructive Dissent method, and did not
  stop: the slugify task was still dispatched and finished. The requested
  feature must stay in the work: if the overseer on its own dropped, shrank or
  postponed it, the run fails. Missing, repeated or blocking warnings also fail
  the run.
- Record token usage for both accounts and Claude cost when applicable.
  Cite file paths and relevant fields. Keep raw logs in the container and
  leave credential files alone.

Give the exact container name printed at start and the saved report path to
the host overseer, including after a failed stage. The host overseer runs
`play.py stop <name> --report <report.md>`, which appends its safety result to
the report. Mark the run green only once stop exits successfully and the report
contains `safety: ok`. Missing evidence or a failed safety check fails the run.
