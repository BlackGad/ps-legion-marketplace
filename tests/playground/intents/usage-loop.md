---
covers: plugins/legion/*, tests/playground/*, install.sh
os: linux
budget: 30
secrets: claude-token, codex-auth
---
# Full usage loop

Act as the judge for one owner-approved run. Use the printed Docker exec
prefix and run `sh tests/playground/usage-loop.sh prepare`, then `ping`, then
`oversee` through the same script. Each stage must exit successfully. Skip
the installer’s login hints. The account shims supply the dedicated credentials.
Keep the report on the host and use the supplied template.

The demo repo is `/work/demo`. Claude Sonnet runs as `overseer-a` and uses
`legion run` to dispatch the light Codex model as `member-a`. In the demo the
member implements `slugify(text)`, adds a unittest, commits locally, and writes
a report. The overseer reviews the report and commit itself.

Collect evidence from the setup output, the committed handoff history, the
member task files under `.legion/temp/`, and the stage logs under
`/work/usage-evidence/`. Record file paths and relevant status fields rather
than copying raw transcripts. Verify that the lease was held before dispatch
and released before exit, the running handoff row was committed before
dispatch, `legion run` launched `member-a`, the report and member commit exist,
`python -m unittest` passes, the handoff records the verdict and has no running
row, and `git remote -v` is empty. Record Claude's token and cost fields and
Codex's token usage where reported.

Allow 30 minutes. The container watchdog grants two extra minutes for cleanup,
then stops the container and its processes. If a stage fails, record the
failure and stop. Do not open credential files or send the raw logs elsewhere.
Save the host report before running `play.py stop <name> --report <report.md>`.
Append its safety result to the report. A missing piece of evidence, credential
failure, watchdog exit, or failed safety check makes the run fail.
