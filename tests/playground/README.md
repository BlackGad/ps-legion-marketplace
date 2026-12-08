# Lifecycle playground

A local, extra check before pushing at a stop point. An AI agent tries install, update and uninstall like a real owner inside a disposable container and reports what is not smooth. CI on Windows, macOS and Linux stays the required gate. Lifecycle playgrounds are credential-free. The owner-started usage loop is the only exception and uses its own dedicated credentials.

Needs Docker Desktop. It runs one mode at a time; the tool says which mode it needs and switches only with `--switch`. Only the committed branch (`HEAD`) is copied in, so commit first. In credential-free Linux runs, `owner` can edit the disposable checkout at `/work/legion`.

To stay within the host's memory limit, run one Windows playground container or up to three Linux playground containers at a time. `play.py stop` accepts the exact slot names printed by `play.py start`, including for containers that Docker has stopped.

## Run a playground

1. Pick what to run. `python tests/playground/play.py select --base main` lists the intents whose `covers:` paths the diff touches. Run them when lifecycle code changed.
2. `python tests/playground/play.py start linux` (or `windows`, with `--switch` if Docker is in the other mode). The first start builds the image. It prints the container name and the `docker exec` prefix.
3. Give the agent the intent file (`intents/<name>.md`), the exec prefix and the [report template](report-template.md). Tell it to act only through the prefix, stay within the intent's `budget:` minutes and write the filled report. Run Linux intents in parallel within the limit and Windows intents one at a time.
4. `python tests/playground/play.py stop <name>` deletes the container. A failed `start` deletes its own container.
5. Read the report. Switch Docker back to Linux when finished.

For a Linux container from Git Bash on Windows, copy the printed `Git Bash exec prefix`. It sets `MSYS_NO_PATHCONV=1` so Docker receives `/work/legion` unchanged.

## Intent files

One flow per file in `intents/`: front matter with `covers:` (comma separated path globs; `*` also matches `/`), `os:` (`linux`, `windows` or `both`) and `budget:` (minutes), then plain text: the goal, who the agent plays and what to watch. An intent declaring `secrets:` is excluded from `select`.

## Usage run with real accounts

1. Run `python tests/playground/play.py codex-login` from the checkout. If prompted by ChatGPT, enable device code authorization in your security settings. Open the printed URL and enter the displayed code yourself. This saves the separate ChatGPT login in `.legion/temp/usage-secrets/codex/auth.json` under the main checkout, even if you run the command from a worktree.
2. Choose the overseer. For Codex as both overseer and member, run `python tests/playground/play.py start linux --intent usage-loop --overseer codex`. This requires only `codex/auth.json`. For the default Claude overseer, generate a token with `claude setup-token`, save the token on one line in `.legion/temp/usage-secrets/claude-token` under the main checkout, and run `python tests/playground/play.py start linux --intent usage-loop`.
3. Give the judge the container name, printed exec prefix, [usage-loop intent](intents/usage-loop.md) and [report template](report-template.md). The judge runs `sh tests/playground/usage-loop.sh prepare`, `ping` and `oversee` in order via the exec prefix. `prepare` turns knowledge on and streams setup output and filters the wrapped accounts' login hints. To call Legion outside this script, use `/home/owner/.local/bin/legion`.

`oversee` writes Claude stream-json or Codex JSON events to `/work/usage-evidence/overseer.log`. Both `ping` and `oversee` print a fixed-text heartbeat every 30 seconds during account calls. The overseer imports the shipped knowledge baseline, dispatches the ad hoc task, then resumes the same session for each owner message. The turns cover parking two requests, choosing scope, linking a larger request, cutting and picking up work, refusing member and stale writes, and closing the milestone and goal. Each turn has a separate log. In `finalise`, the overseer dispatches a separate fresh-context Judge on `member-a` and runs Reflect after acceptance. In `reflect`, the owner answers any proposals and asks for close-out. Hub snapshots show what changed across the two turns. Use the Claude overseer and Codex member for the full strategy proof so the Judge is on a different provider. `oversee` runs the gate, checks for empty Git remotes, and prints `oversee: done (exit 0)`. The [intent](intents/usage-loop.md) tells the judge what to verify in the logs, files and commits. A failed stage prints a reason and its evidence path.

4. The judge gives the host overseer the exact container name and the saved local report path, including after a failure. The host overseer runs `python tests/playground/play.py stop <name> --report <filled-report.md>`. The command halts the container, verifies the host credentials against the start-time SHA-256 fingerprints, scans files, decoded Git objects, Docker logs, Docker environment and labels, and the report, then appends its safety result to the report. The scan prints a fixed-text heartbeat every 30 seconds. Git objects are staged in a temporary directory for decoding and removed after the scan. A leak, changed credential source or incomplete scan leaves the container stopped. After inspection and any necessary credential rotation, run `stop <name> --force` to discard it. A container that had already stopped or was OOM-killed fails the run even when the scan is clean.

Claude Sonnet's print calls use turn and dollar caps. Codex accounts use their
CLI default models and one `exec` turn per call. The Codex overseer receives a
60-tool-call instruction.
The watchdog stops either container after 32 minutes, allowing two minutes for cleanup.

The credentials are mounted as read-only files during the run. The sign-in
container alone mounts the dedicated Codex folder read-write. In the run,
each Codex account uses its own disposable copy of that login and can refresh
it inside the container. If the saved login becomes invalid, remove the dedicated
`codex/auth.json` and run `codex-login` again. The owner's regular CLI config
folders are outside the containers.

## From a fault to a test

A fault in a report becomes a deterministic test first. Put lifecycle fixes in
`tests/python/legion/test_lifecycle.py` and playground fixes in
`tests/python/test_playground.py`. Watch the test fail before fixing it.
The offline pytest gate never starts a container.

## Fresh Contained runs on Linux Docker

Use a reachable Linux Docker engine, the installed Dev Container CLI, and a local stock Legion member image built from the current checkout. Set `LEGION_PLAY_MEMBER_IMAGE` to that image's tag. On native Linux use UID 1000 so the disposable account bind is writable by the member.

```text
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -n 0 --no-cov -s -o "pythonpath=tests/python/legion tests/python" tests/playground/contained_runs.py
```

This qualification uses real Docker and a fixture coding tool. It dispatches two builds through the Dev Container CLI, times each run, and checks that each has a distinct container with one start, one stop and one removal. Both runs deliver their commits and reports. The account marker survives, and each run starts with fresh checkout, input, output, home and temp paths.
