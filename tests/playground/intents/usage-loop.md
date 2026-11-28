---
covers: plugins/legion/*, tests/playground/*, install.sh
os: linux
budget: 30
secrets: claude-token, codex-auth
---
# Full usage loop

Act as the judge for one owner-approved run. Use the printed Docker exec
prefix and run `sh tests/playground/usage-loop.sh prepare`, then `ping`, then
`oversee` through the same script. Each stage must exit successfully. The
account shims supply the dedicated credentials. After prepare, plain Docker
exec commands can resolve `legion`.
Keep the report on the host and use the supplied template.

The demo repo is `/work/demo`. Claude Sonnet runs as `overseer-a` by default.
With `--overseer codex` on `play.py start`, Codex runs as `overseer-a` via
`legion run --account overseer-a -- exec`. Both modes use `legion run` to
dispatch Codex as `member-a`. Each Codex account uses its CLI default model.
The Codex-only mode mounts only the
dedicated Codex login and gives each account its own disposable copy. In the demo the
member implements `slugify(text)`, adds a unittest, commits locally, and writes
a report. The overseer reviews the report and commit itself.

Collect evidence from the setup output, the committed handoff history, the
member task files under `.legion/temp/`, and the stage logs under
`/work/usage-evidence/`. Require `oversee: evidence ok` as the script's final
line. Record file paths and relevant status fields rather
than copying raw transcripts. Use `oversee-lease.log` to verify the transition
from free to held, the recorded `legion run --account member-a` with the lease
held, and the transition back to free. Verify that the running handoff row was committed
before dispatch, the report and member commit exist,
`python -m unittest` passes, the handoff records the verdict and has no running
row, and `git remote -v` is empty. Record token usage for both accounts and
Claude's cost fields when using Claude.
If present, `task-slugify.report.md.last.md` is the final response saved by
Codex's `-o` option, a fallback for the member report in the Legion run recipe.

Allow 30 minutes. Claude enforces a one-turn ping and a 60-turn overseer run,
with dollar caps. Codex uses one `exec` turn per call, with a 60-tool-call
instruction for the overseer. Codex has no dollar cap or CLI limit for tool
calls within a turn. The Codex-only model calls use the shared 30-minute hard
deadline. The container watchdog grants two extra minutes for cleanup, then
stops the container and its processes. If a stage fails, record the terminal
reason and evidence path, then skip the remaining stages. Do not open credential
files or send the raw logs elsewhere. Give the exact container name printed at
start and the saved report path to the host overseer, including after a failed
stage. The host overseer runs `play.py stop <name> --report <report.md>` and
appends its safety result to the report. A missing piece of evidence,
credential failure, watchdog exit, or failed safety check makes the run fail.
