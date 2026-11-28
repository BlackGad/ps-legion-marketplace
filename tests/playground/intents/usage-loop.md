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
  read Codex command execution events. Confirm a free lease was taken, the
  lease was held when the overseer dispatched through `legion run --account
  member-a`, and the lease returned to free after release.
- The running handoff row was committed before dispatch. The member's commit,
  report and JSON event log exist. Use the `.last.md` report fallback if needed.
- The gate passed, Git remotes are empty, the overseer recorded the verdict,
  and the final committed handoff has no running row.
- Record token usage for both accounts and Claude cost when applicable.
  Cite file paths and relevant fields. Keep raw logs in the container and
  leave credential files alone.

Give the exact container name printed at start and the saved report path to
the host overseer, including after a failed stage. The host overseer runs
`play.py stop <name> --report <report.md>` and appends its safety result to the
report. Missing evidence or a failed safety check fails the run.
