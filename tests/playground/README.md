# Lifecycle playground

A local, extra check before pushing at a stop point. An AI agent tries install, update and uninstall like a real owner inside a disposable container and reports what is not smooth. CI on Windows, macOS and Linux stays the required gate. Lifecycle playgrounds are credential-free. The owner-started usage loop is the only exception and uses its own dedicated credentials.

Needs Docker Desktop. It runs one mode at a time; the tool says which mode it needs and switches only with `--switch`. Only the committed branch (`HEAD`) is copied in, so commit first.

To stay within the host's memory limit, run one Windows playground container or up to three Linux playground containers at a time. `play.py stop` accepts the exact slot names printed by `play.py start`, including for containers that Docker has stopped.

## Run a playground

1. Pick what to run. `python tests/playground/play.py select --base main` lists the intents whose `covers:` paths the diff touches. Run them when lifecycle code changed.
2. `python tests/playground/play.py start linux` (or `windows`, with `--switch` if Docker is in the other mode). The first start builds the image. It prints the container name and the `docker exec` prefix.
3. Hand an agent three things: the intent file (`intents/<name>.md`), the exec prefix, and `report.md`. Tell it to act only through the prefix, stay within the intent's `budget:` minutes and write the filled report. Run Linux intents in parallel within the limit and Windows intents one at a time.
4. `python tests/playground/play.py stop <name>` deletes the container. A failed `start` deletes its own container.
5. Read the report. Switch Docker back to Linux when finished.

In Git Bash on Windows, set `MSYS_NO_PATHCONV=1` before `docker exec -w /work/legion ...`, or the path is rewritten.

## Intent files

One flow per file in `intents/`: front matter with `covers:` (comma separated path globs; `*` also matches `/`), `os:` (`linux`, `windows` or `both`) and `budget:` (minutes), then plain text: the goal, who the agent plays and what to watch. An intent declaring `secrets:` is excluded from `select`.

## Usage run with real accounts

1. Run `python tests/playground/play.py codex-login` from the checkout. If prompted by ChatGPT, enable device code authorization in your security settings. Open the printed URL and enter the displayed code yourself. This saves the separate ChatGPT login in `.legion/temp/usage-secrets/codex/auth.json` under the main checkout, even if you run the command from a worktree.
2. Choose the overseer. For Codex as both overseer and member, run `python tests/playground/play.py start linux --intent usage-loop --overseer codex`. This requires only `codex/auth.json`. For the default Claude overseer, generate a token with `claude setup-token`, save the token on one line in `.legion/temp/usage-secrets/claude-token` under the main checkout, and run `python tests/playground/play.py start linux --intent usage-loop`.
3. To use a separate scratch folder outside the repository, add `--secrets <folder>` to the start command and put the selected credentials at the same paths relative to that folder. Keep the scratch folder private.
4. Give the judge the printed exec prefix, [usage-loop intent](intents/usage-loop.md) and [report template](report.md). Run the three stages in order using `sh tests/playground/usage-loop.sh prepare`, `ping` and `oversee` via the exec prefix. `prepare` stops before the first model request. Claude's print calls use turn and dollar caps. Codex uses one `exec` turn per call, with a 60-tool-call instruction for the overseer, and has no dollar cap. Codex-only model calls share a 30-minute hard deadline. The watchdog stops the container after 32 minutes, allowing two minutes for cleanup.
5. Save the judge's report to a local scratch path and run `python tests/playground/play.py stop <name> --report <report.md>`. Append the safety line to the report. Stop halts the container before scanning its files, Docker logs, Docker environment and labels, and the report. A leak or incomplete scan leaves the container stopped. After inspection and any necessary credential rotation, run `stop <name> --force` to discard it. A watchdog exit fails the run even when the scan is clean.

The credentials are mounted as read-only files during the run. The sign-in
container alone mounts the dedicated Codex folder read-write. In the run,
each Codex account uses its own disposable copy of that login and can refresh
it inside the container. If the saved login becomes invalid, remove the dedicated
`codex/auth.json` and run `codex-login` again. The owner's regular CLI config
folders are outside the containers.

## From a fault to a test

A fault in a report (a hidden question, a silence, a wrong exit code) becomes a deterministic test first: copy the command, the answers and the expected line or exit code from "Suggested fixed tests" into `tests/python/legion/test_lifecycle.py`, watch it fail, then fix.

The tests for `start`, `select` and intent parsing are in `tests/python/test_playground.py`. Pytest never starts a container.
