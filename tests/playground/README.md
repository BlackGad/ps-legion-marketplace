# Lifecycle playground

A local, extra check before pushing at a stop point. An AI agent tries install, update and uninstall like a real owner inside a disposable container and reports what is not smooth. CI on Windows, macOS and Linux stays the required gate. Lifecycle playgrounds are credential-free. The owner-started usage loop is the only exception and uses its own dedicated credentials.

Needs Docker Desktop. It runs one mode at a time; the tool says which mode it needs and switches only with `--switch`. Only the committed branch (`HEAD`) is copied in, so commit first. In credential-free Linux runs, `owner` can edit the disposable checkout at `/work/legion`.

To stay within the host's memory limit, run one Windows playground container or up to three Linux playground containers at a time. `play.py stop` accepts the exact slot names printed by `play.py start`, including for containers that Docker has stopped.

## Run a playground

1. Pick what to run. `python tests/playground/play.py select --base main` lists the intents whose `covers:` paths the diff touches. Run them when lifecycle code changed.
2. `python tests/playground/play.py start linux` (or `windows`, with `--switch` if Docker is in the other mode). The first start builds the image. It prints the container name and the `docker exec` prefix.
3. Give the agent the intent file (`intents/<name>.md`), the exec prefix and the [report template](report-template.md). Tell it to act only through the prefix, to pipe each answer to a prompt as a line of input with `docker exec -i`, to install the version under test from the copied source, stay within the intent's `budget:` minutes and write the filled report. Run Linux intents in parallel within the limit and Windows intents one at a time.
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

Use the approved engine and isolated scratch roots described below, with the installed Dev Container CLI. The test builds from Legion's default base and fixed layer with a fixture tool installer. On native Linux use UID 1000 so the disposable account bind is writable by the member.

```text
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -n 0 --no-cov -s -o "pythonpath=tests/python/legion tests/python" tests/playground/contained_runs.py -k fresh_containers
```

This qualification uses real Docker and a fixture coding tool. It dispatches two builds through the Dev Container CLI, times each run, and checks that each has a distinct container with one start, one stop and one removal. Both runs deliver their commits and reports. The account marker survives, and each run starts with fresh checkout, input, output, home and temp paths.

## Named and default image qualification without sign-in

Use an owner-approved Linux Docker engine and builder. A dedicated engine makes teardown simpler. On a shared engine, isolate the run with fresh home and repository roots and track the resources it creates. Give the run an identifier and name its scratch roots for it. Select the engine in the owner terminal, record its ID with `docker info --format '{{.ID}}'`, and record the initial image and container IDs with `docker image ls -aq --no-trunc` and `docker ps -aq --no-trunc`. Capture the image-store type and cache state, `docker version`, `docker buildx version`, `docker buildx inspect` and `devcontainer --version`. On Windows, verify Buildx lookup through a successful named Dockerfile lock launched with Legion's filtered Docker environment. Use only synthetic grant values and omit them from the report.

Set `LEGION_QA_HOME_ROOT` and `LEGION_QA_REPO_ROOT` to the two existing scratch roots and `LEGION_QA_ENGINE_ID` to the recorded engine ID before running either test command. The stock test requires both installed host CLIs, builds their images, checks base sharing and times an in-process warm lookup. It runs the guest version probes with networking disabled. The named test runs two builds with one credential-free fixture account, checks the marker while the container is running and checks the sole profile mount and run artifacts. Record skipped tests. Sign-in, review, resume, separate account mounts, fresh-process lookup and registry-blocked preparation require separate checks.

```text
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -n 0 --no-cov -s -o "pythonpath=tests/python/legion tests/python" tests/playground/contained_runs.py -k "default_tool_isolation or named_runtime_grant"
```

Run the owner command checks in an empty scratch checkout initialized with `git init`. Use `legion --home <scratch-home>` for every CLI call, or invoke the checkout's `legion.cli` module with the project Python. For scripted CLI checks, supply the terminal predicate at the command boundary and keep Docker calls real.

1. Run `container info fresh`, `container lock fresh` and `container info fresh`. Compare the displayed and copied Dockerfile with `containment/Dockerfile.base`. Run `command -v` for Python, Python 3, Node and npm inside the recorded base using `--pull=never --network=none` and confirm all are absent. Save the lock bytes. Append `RUN rm /usr/bin/git` to the scratch Dockerfile. Lock again, check the Git prerequisite error and compare the lock bytes. Restore the Dockerfile and confirm the next lock skips.
2. For a second named Dockerfile, call the first stage `sources` and append the lines below. Write a small `companion` file beside it. Set the synthetic build variable to a nonempty value and lock with `--build-secret QA_BUILD_MARKER --runtime-secret QA_RUNTIME_MARKER`. Check the copied file in the approved image. Edit only the companion and check that info reports `changed` and preflight requests relock before any Docker call. Restore its bytes. For a separate digest environment, put a platform-specific digest for a base satisfying the same prerequisites in `image`. On Linux amd64 one fixture is `docker.io/library/buildpack-deps@sha256:7286017ac31692014459a94b55d8e4278b5dc9a0960ee961a11a44574d82deb8`. Run lock and info, then compare the registry digest and the separately recorded local base ID.

   ```dockerfile
   COPY companion /opt/companion
   RUN --mount=type=secret,id=QA_BUILD_MARKER,required=true test -s /run/secrets/QA_BUILD_MARKER
   FROM sources AS final
   ```

3. Exercise cold and warm preparation with `legion.services.dispatch._contained.preflight`. Pass the scratch owner home, selected tool, and named checkout and selector where applicable. Record full base and final IDs, including the final's exact-ID tag. Count Docker commands by wrapping `_contained.run` and forwarding calls. Record subcommands without logging credential-bearing arguments or environments. Repeat warm preparation in a fresh process. Block registry access after the base and tool inputs are present to check the local handoffs. Change `check.sh` in an isolated copy of the fixed definition and confirm a new derivative, unchanged approval bytes and the same base ID. Remove that verified scratch-owned final by full ID with `docker image rm --no-prune <id>` and confirm derivative-only rebuild.
4. For collection, prepare four distinct finals for the same scratch home, tool and base family, changing `check.sh` between preparations. Immediately after the first preparation, use `docker run --detach --pull=never --network=none --name <run-id>-running --entrypoint /bin/sh <first-image-id> -c 'exec sleep infinity'` and leave the container running. After the second preparation, start another container the same way from the second full ID with a different name, then use `docker stop <second-container-id>` to stop it and retain its container record. Leave the third final unreferenced with only its Legion tag. Before preparing the fourth final, inspect both containers and record the exact `.Image` and `.State.Running` values. Afterward, verify that the two referenced finals and their handles still exist, the container states and image IDs are the same, the third final and its handle are absent, and the base survives. Capture the non-forced ID removal calls. In a separate trial, build a descendant that adds a file and inherits the final's labels. Check that warm preparation returns the original final and that a superseding preparation leaves an untagged descendant alone. Check that a managed final with a foreign tag or digest also survives.
5. For retag and base loss, lock a separate scratch Dockerfile with a unique qualification label. Record the approved full ID and lock bytes. Add a scratch tag and use `container info` to verify that approval still resolves to the same ID. Use this lock-only fixture before any member image preparation creates a retained base handle or dependent images. Inspect the base and verify that the scratch tag is its sole tag, with no digests or container references. Remove the base by full ID with `docker image rm --no-prune <id>`. Require both a successful removal and a subsequent inspect that reports the ID missing on the same reachable engine. With registry access blocked, attempt admission from the unchanged source and verify the relock instruction, unchanged lock bytes, and zero `build` and `pull` calls. Use a separate checkout to check the missing-selector refusal.
6. Run the process test `tests/python/legion/test_container_setup.py -k update_with_a_container_account_makes_no_docker_calls -m integration` via the project pytest environment. It applies an update from a disposable local source with a Docker command trap. Record the result beside the real-engine checks and list every outstanding check, including any owner sign-in.

Capture and redact evidence before teardown, including failed or unsettled runs. Stop and remove only containers created for the identified run, using their recorded IDs on the recorded engine. Check the starting inventory for pre-existing resources and preserve them. Retire the run's dedicated engine and builder or remove only recorded, run-created images and tags by their exact IDs and names after checking references. Use non-forced removal and record any resource Docker retains. Remove only that run's scratch roots after saving the report. Avoid Docker prune commands.
