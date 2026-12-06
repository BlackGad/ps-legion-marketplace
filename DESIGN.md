# Legion design

For developers who change legion. The [README](README.md) explains how to use it, and the [technical reference](docs/reference.md) lists exact commands, files and options.

## The idea

Legion turns several agent CLIs (Claude Code, Codex CLI, Copilot CLI) and several accounts into one team. One session, the **overseer**, talks to the owner, plans the work, hands each task to a **member** session on another account, reviews what comes back and keeps a handoff so the next session can continue. Members do one task each, commit locally and write a report.

The shape follows one principle: **workflows live in skills; a small Python app holds only what must be deterministic.** How to plan, dispatch, review and talk to the owner is written as Markdown that every agent CLI can read and that can change without a release of code. Installing, starting processes, holding the lease, editing strategy state and reporting status are done in Python, because they must behave the same way every time.

## How a request flows

```mermaid
flowchart LR
    Owner(["Owner"]) <-->|console| Overseer
    Owner <-->|Telegram| Channel["Channel plugin or bridge"]
    Channel <--> Overseer

    subgraph Session["Overseer session (one per repository)"]
        Hook["Session-start hook"] -.->|mode and context| Overseer["Overseer agent<br/>follows skills"]
    end

    Overseer -->|dispatch MCP tool| Members["Member sessions<br/>other accounts and CLIs"]
    Members -->|commits in a worktree| Repo[("Code repository")]
    Members -->|report file| Overseer
    Overseer -->|review, then pull request| Repo

    Overseer <-->|strategy tools| MCP["Legion MCP server"]
    Members -.->|read goals and backlog| MCP
    MCP <--> State[(".legion/state<br/>strategy, history")]
    Overseer -->|handoff, while holding the lease| State
    CLI["legion CLI"] -->|install, setup, launch, lease, status| Session
```

The owner starts `legion` in a repository. The CLI picks an account, prepares the repository and starts the overseer, with the Guardian’s channels supported by the chosen tool. The hook tells the session which mode it is in. The overseer splits the request into tasks, starts members with the `dispatch` MCP tool, collects and closes each dispatch, reviews the diff with a different agent and delivers through a pull request.

## The parts

### Skills

Skills in `plugins/legion/skills/` hold every workflow: the overseer's loop, the member contract, setup conversations, reviews, channels and one skill per agent CLI. `SKILL.md` holds the flow and the conversation in plain words; commands and flags go in `references/`.

Why: all three CLIs load the same skills, so one text serves every host, and an agent can follow a changed rule as soon as it is installed. The cost is that skills are instructions, not enforcement, so anything that must never go wrong is checked in code as well.

What must stay true: one home for each rule, and every rule says why it exists. The repository tests check links, required phrases and that skills stop when a skill they need is missing.

### Python app and CLI

The package in `plugins/legion/src/legion/` has entry points (`cli/`, `mcp/`, `hook/`) on top of `services/` (installation, accounts, repository, strategy, channels, limits, status) on top of `core/` (home and path rules, settings models, schemas, atomic writes, process helpers). Dependencies point downwards only.

Why: one tested place for each deterministic job, and entry points that stay thin. Keep the app small: before adding code, ask whether a skill or a note would do.

What must stay true: scripts are safe to run again and report `skip: <what> (already done)`; installs wait for the owner's yes; no secrets in records or output; paths are resolved and compared through `resolve_directory` and `same_path` so aliases and Windows case variants mean one folder, while checks that refuse links stay lexical so resolving cannot hide a junction before a write.

### Session-start hook

Every session waits for the hook, so it is small, uses only the standard library and runs offline through uv with an existing Python. It decides the mode: member (when `LEGION_ROLE=member` and `LEGION_TASK` are set), overseer on request in an orchestrated repository, or ad hoc. It adds the lease, update and knowledge notices. If uv or Python is missing it prints an installer hint and the session still starts.

### Turn-end hook

Claude Code and Codex `Stop` and Copilot `agentStop` run the hidden `legion _turn-end` command from the hook manifests; it trusts the same `legion` on PATH as the MCP server and the wait recipes; a five-second timeout is the backstop for a stalled read. It reads the hook JSON from stdin and answers `{}` unless every condition holds: no member marker, the event name is exactly the tool's main-agent turn end (`Stop`, or `agentStop` for Copilot; a missing or other name allows), `stop_hook_active` is explicitly false, the session holds the repository lease (a Codex lease also needs the event's session ID as its thread), the launch receipt names this repository, the launch has no stop marker and no update stop is raised, and the dispatch attention check names a run. The member markers and the launch receipt are checked before any repository file is read. Then it answers `{"decision":"block","reason":<attention reason>}`, once per turn, and the continuation starts the waits or collects. Any error, unreadable lease, busy journal or expired budget allows the turn to end; one three-second budget runs from process start, so startup, reading the input and the lease check spend it before the attention check gets the rest. The attention scan reads only processes of the same user that are still running and compares the home path from a wait's command line as text, never resolving it. The reason names only run IDs shaped like dispatch IDs and counts the rest. The three-second budget cannot interrupt a single slow read, and a missing receipt or lease alias can hide a run, so under heavy load or in such a case the hook lets the turn end without a reminder; an alias in a wait's home can make it name a run that already has a wait, which costs one redundant wait. The hook stores nothing and never waits, reconciles, closes rows or uses the network. It sees a missed wait at a normal turn end; it does not prove that a running wait will deliver its result to this conversation.

### MCP server and strategy store

Goals, milestones, tasks and the backlog live under `.legion/state/`. Code writes the structured JSON. When adding a goal, milestone or backlog item, the strategy service commits the owner's intent in an editable Markdown companion alongside the JSON. The MCP server and the `legion goals` and `legion backlog` commands share this service.

Why: agents are good at prose and bad at keeping structured files consistent. Each write holds a short file lock, rereads the item, refuses a stale revision and commits only its own paths, so two writers cannot silently overwrite each other and Git always holds the last good state. Closing an item leaves a receipt in yearly history files.

What must stay true: members can read goals and backlog. The strategy service refuses member writes, and the MCP server refuses member requests for account status and limits. The strategy service holds the repository's takeover guard through the write and commit. A free lease permits the write. An unreadable lease blocks the write because ownership cannot be established.

### Takeover brief

After an explicit lease take, the overseer reads one brief through the CLI or MCP. The collector verifies the repository-matched launch receipt and strict lease state before reading context and rechecks the lease before returning. MCP sends the request's Codex thread to the isolated CLI child and clears any inherited thread when the request has none.

The collector shares the settings, strategy and dispatch readers, the hook's bounded knowledge block and the inbox's pending-file predicate. It checks pending files without draining the inbox and renders the launch account's saved usage through the same snapshot reader as status. The standalone limits command counts running members. File previews are bounded at 16 KiB apiece. Accounts, dispatches and strategy lists have `partial` and `full_read` fields for continuing a capped read. The knowledge block points to the hub index. [CLI and MCP contract](AI.md#takeover-brief)

### Shared memory

The CLI and MCP `remember` entry points share one writer and reuse the takeover brief's lease and launch-receipt checks. The writer refuses members and checks the calling Codex thread. The repository lease guard serializes workflow saves and holds the lease steady through replacement. The notes and lesson-candidates files each have a lock that serializes saves across repositories. Before atomic replacement, the writer rechecks authority and the original file contents.

The takeover brief reads repository choices from the workflow file and cross-repository choices from owner notes. It also previews the owner-home list of lesson candidates for Reflect. Reflect uses the existing owner approval step before filing a candidate in the hub. Reflect reads the current candidates file and removes each handled line after the owner answers. [CLI and MCP contract](AI.md#shared-memory)

### Accounts and `legion run`

Each account is its own config folder under `~/.legion/agents/<id>`, selected through the CLI's config variable, so several logins of one CLI live side by side. Each CLI is described by a `tool.json` next to its skill (command, config variable, plugin commands, install hints), which is how the Python code stays the same for every host.

The account launcher (`legion run --account <id>`) starts the account's program with the right folder and registers the run, so update can find and stop it and `legion limits` can count live members. For members it also saves usage readings from the output. Member work reaches it through the `dispatch` tool, whose detached runner uses the same launcher with the arguments from the tool skill's plan script; overseers do not build these commands.

The account launcher watches the global update stop and the stop marker for its launch ID. It checks both before starting receivers and again before spawning the client. It emits one stop reason for an update or a Guardian transfer, then uses the same process-tree shutdown path. Receiver supervisors and launch-result reporting observe the launch marker too.

Explicit limits selects accounts before opening their native clients. Each subscription check attempts one metadata-only stdio exchange in a neutral working folder with bounded replies and a five-second deadline that covers teardown. The transport accepts a selected command and environment independently of CLI and MCP selection. A client must support the request and return account-bound evidence to supply a current reading. Foundry answers locally. Provider retry deadlines are stored separately from usage evidence.

Codex rollouts and Claude rate-limit events in member streams also supply readings. The reading writer checks the account under the settings lock and atomically replaces its evidence file. The dated whole-account block with the latest reset is stored alongside the latest observation and survives its replacement until that reset. The snapshot reader uses that block while it lasts and otherwise treats saved usage at least five minutes old as history. Failed checks render history with the original observation time.

The runner records confirmed quota hits from the member's own streams in the account evidence file and in the claimed SQLite run. Codex terminal stderr is confirmed at process exit, before rollout lookup. In Contained mode only the member's streams feed hit detection. The runtime keeps the hit reason apart from the process exit and report results, and the journal keeps it when a runner is lost or stopped by an update. Each write keeps its own guard and a persistence error is reported independently. A Codex clock-only reset resolves in the emitting process's time zone, including the guest's zone for Contained. An unresolved reset records the hit without creating a dated account block.

### Guardians

Guardian profiles live in `~/.legion/guardians/<id>/profile.md`. Each directory is one record and uses the same ID pattern as accounts. Creation claims the directory exclusively. Skills read the Markdown profile for the display name and communication preferences; scripts only write it. Every owner-facing message, on the console and every channel, follows the awake Guardian's profile for persona and tone, question and acknowledgement style, message length, format per medium and voice. For those topics the profile wins over the shared notes, and Legion's fixed texts keep their wording. The hook names the profile at session start; a session it marks "No Guardian" follows the notes. Accounts and routing stay shared, and repository state stays in its existing repositories.

The repository assignment is one ID line in the local `.legion/guardian` file. Writing an assignment adds a pattern to the inner Git repository’s exclude in Private mode or the common code repository’s exclude in Shared mode. Launch refuses an assignment tracked by either Git repository. Legion also refuses linked assignment files and malformed IDs.

An overseer launch allows one awake Guardian per repository and one repository per awake Guardian in the Legion home. The console checks admission before choosing an account or opening a Terminal tab. The process that runs the session checks again under `~/.legion/run/guardians.lock`, writes any new assignment before creating its profile, and registers the launch. The lock is released before writing launch history or starting a receiver or client. The registration stays live through receiver shutdown. Its lines are PID, tool, account, launch ID, Guardian ID, and resolved repository key. The update reader accepts the first four lines of either format. Member registrations keep their `member` marker on line four, and limits count those members across the home.

`legion guardian sleep` holds the Guardian and dispatch locks while it checks for active dispatches from the launch, captures the live launcher and its descendants, and writes `~/.legion/run/<launch-id>.stop`. It refuses to stop the caller's launch or a launch with active dispatches. Dispatch admission checks the marker under the same dispatch lock. The launcher handles shutdown, and sleep releases the locks while waiting for the registration, captured processes, and channel receivers to clear. A confirmed sleep removes only that launch's marker. Transfer can then change ownership while the affected Guardians are asleep.

`legion guardian wake` prepares a fresh session from the destination's assignment and the selected account's saved launch arguments. It connects the Guardian's current supported channels and asks the new session to take the lease, read the destination handoff and the report, and present the result on its console; the conductor alone sends chat messages. The detached opener uses a Windows Terminal tab when it can pass the payload. With a channel, it can also use a minimized Windows console or a POSIX pseudoterminal. The child runs ordinary locked admission. Wake confirms success when the lease names the new launch ID.

`legion guardian transfer` applies a move or give under the Guardian admission lock. Move checks the explicit pair and stopped state, arms the moved channels' greetings, exclusively creates the destination assignment, then removes the rechecked source. The same explicit move can finish after an interruption that leaves both assignments. Give rechecks the channel under the settings writer lock, then changes the row's owner and arms its greeting. Bot files and the verified target stay keyed by the same channel ID. `--check` runs the ownership and admission checks without applying the operation.

`legion guardian conduct` checks the lease holder, launch ID, exact approved operation, bindings and both wake routes. The brief supplies both accounts. Preflight and command rendering derive the repositories from the move endpoints or, for a give, use the initiating repository for both. Preflight allows only the initiating live launch and its proven receivers. Dispatch claims `task.md` in the brief directory, renders the packaged conductor instructions with the approved commands, and starts a detached member through the account launcher. Readiness means that launch is registered as a member. An observed dispatch failure removes the task marker, while a repeat that finds the marker skips. The conductor writes `report.md`, wake reads its opening line, and the new Guardian receives the report path in its initial prompt. [Conductor instructions](plugins/legion/skills/legion-overseer/references/conductor.md)

`legion guardian notify` checks the brief's bindings against current settings at send time. Farewell uses the approved text and records each attempt before sending, including when the giver sleeps. It stops at the first unconfirmed send. Report delivery reads the Result section and reaches the bindings that still match. Tool controls follow the selected provider's capabilities. The conductor contract supplies the exact commands and file scope. The Guardian commands enforce their own state checks on each call. [Transfer workflow](plugins/legion/skills/legion-overseer/references/transfer.md)

### Lease and handoff

Before starting the client, the launcher publishes a receipt with the launch ID, tool and account. The overseer launcher owns the Guardian receipt and adds `guardian`, the resolved `repo` and the admitted `channel`. The account launcher publishes receipts for direct account launches. `legion lease take` skips for the current holder or otherwise requires a Guardian receipt for this repository. Codex receives the ID and Legion home in the conversation's shell and MCP server settings, so a shared app server can use the requesting client's launch ID. Claude and Copilot forward the launch ID through their shared MCP manifest. `legion lease take` atomically replaces the previous holder and records the Codex conversation ID when applicable. Repeated take, release, dismiss, self-update and strategy writes use the same holder check. For Codex, shell commands use `CODEX_THREAD_ID`. Strategy writes prefer `threadId` in MCP request metadata, fall back to `CODEX_THREAD_ID`, and accept a matching launch ID when neither thread ID is available. When two Codex conversations share a launch ID, an explicit take from the second conversation transfers the lease to it.

The overseer follows the [lease checks and stop rule](plugins/legion/skills/legion-overseer/references/takeover.md#lease-checks). The lease persists until replaced or released. Launch history writes share a lock. Each repository's saved launch names its Guardian and account. Replacing either clears the saved conversation history. Codex records the exact thread from the lease at exit when the lease and saved entry still name that launch. Self-update uses the launch ID to match the saved launch and find Legion's registered launcher for shutdown. It then waits for the replacement's fresh launch ID in the lease. Only the lease holder edits `.legion/state/handoff.md`, the record that lets any CLI continue the work.

### Channels

Each channel row belongs to a Guardian, with one row per kind. The launcher selects the Guardian's current rows supported by the chosen tool, including when a bare launch restores the saved account, arguments and conversation. `--no-channel` starts a console-only session. Self-update restores the session's admitted channels that the Guardian still owns and that the tool supports. A detached self-update failure sends only to current Telegram rows in the saved channel list that still belong to the saved Guardian, and writes a local result. The console and every channel are equal places to answer the owner.

Channel edits take `guardians.lock` before the settings writer lock. Removal checks for an awake owner while holding both locks. Launch admission takes only `guardians.lock`. It reloads settings, checks the selection against the Guardian, kind and account, then checks the required token file and all declared receiver PID files in the selected folder. These checks precede repository setup, assignment, profile creation, registration and history writes. Self-update resume allows up to 15 seconds for the previous receiver to stop. Status reads the channel from the awake launch's receipt. Home-aware validation checks that each channel names a Guardian with a usable profile in the selected home. File-only validation and settings reads and writes need no Guardian scan.

Status uses the channel descriptors to check for token files under account and outlander config folders. It checks file existence and reports one warning per resolved folder.

The hook observes the pending greeting only for the channel in a matching live launch receipt. After confirmed delivery, `legion channel greeted` verifies that the receipt and registration still name the channel's current owner, then clears the greeting flag under the settings writer lock.

Pairing uses the same Guardian admission and rechecks the unused ID, Guardian ownership and receiver files under `guardians.lock`. The first run persists the repository assignment and creates the folder with an exclusive mkdir. Fast start prints the explicit pairing command to resume after the owner supplies the token. A later run takes the folder's `pairing.lock` without waiting and holds it for the Claude session. The session uses the normal Guardian registration, an empty receipt channel and its own `LEGION_PAIRING` marker. Pairing leaves saved launch history intact. The session hook directs the agent to the Telegram skill, which saves the verified destination with the ordinary channel add command.

A channel kind is a `channel.json` descriptor in its skill. The shared account command removes all descriptor state variables and removal names from the inherited environment, ignoring case. It sets each supported state variable to the admitted folder or a real, empty `.none` folder in that kind's state directory. Console-only sessions, direct runs, members, probes and inbox nudges use the empty folders. Claude members also run with no MCP servers.

Claude uses the official Telegram plugin. For Codex, the launcher registers the Guardian, publishes the receipt, and starts the bridge with that launch ID. The bridge checks the live registration, repository, Guardian binding and receipt before reading the token. It claims the descriptor's Codex PID file in the selected folder and refuses a live receiver. After each poll it checks the launcher's process identity before writing private allowlisted messages to the repository inbox and nudging Codex. On exit it clears its own claim.

The launcher retries a crashed Codex bridge after an interruptible five-second wait, up to five restarts in any rolling ten minutes. Each retry requires the same live Guardian registration. The launcher checks for a stop marker again after opening the bridge logs, immediately before spawning the bridge. A restarted bridge may deliver the last unconfirmed batch again, so delivery is at-least-once. A normal stop, conflict, unauthorized response, or refusal ends supervision. Exhausting the retry limit prints one terminal warning. For Claude, the launcher waits up to 60 seconds for the descriptor's receiver PID file to name a live process, then tracks that process by PID and creation time. After the tracked receiver exits, the watcher allows three seconds for session shutdown. If the session is still running when either wait expires, the watcher prints one terminal warning and sends a plain message to the admitted Telegram target. A failed send prints its error to stderr. The Claude plugin has no automatic restart. The launcher stops and joins receiver supervision before releasing the registration.

On Windows, Legion starts background children such as command probes, MCP commands and unattended installers with `CREATE_NO_WINDOW`. The Telegram bridge inherits the overseer's console so closing the tab also closes the bridge. It bypasses the virtual environment's redirector so the child the launcher owns is the process that claims the PID file. Legion keeps the console attached for the account launcher, sign-in and the self-update processes that host the replacement overseer. The coding clients start their own hooks and MCP servers.

### Knowledge baseline

Public methods and lessons are written under `docs/knowledge-sources/legion-baseline/` and shipped as a sealed wiki checkpoint. With knowledge on, the overseer imports it into the owner's hub as its own topic and switches to it only after the import is complete, so a half-imported baseline is never used. The owner's own lessons win wherever they apply.

### Install and update

The bootstraps `install.ps1` and `install.sh` only obtain uv and then run `legion install`, `update` or `uninstall`; everything else is Python. Legion installs the plugin into each CLI through that CLI's own plugin commands, and installs the `legion` command as a uv tool pinned to the plugin's lockfile.

Each host owns its plugin registry. Update stops registered sessions before replacing the command. An approved plain update reconciles the dispatch journal under the admission lock, waits for registered sessions and verified dispatch runners, then records `stopped` for each surviving active runner whose PID and creation time match the journal before attempting to end its process tree. A retry warns about and attempts to stop any runner that still matches a force-stopped row, including closed rows. Update refuses while a verified runner survives and reports its dispatch ID and PID. The journal entry retires the worktree even if termination fails because a descendant could still write to it. Uninstall and purge refuse while reconciled dispatches are active, including in dry runs. Before removal they recheck under the admission lock and signal registered sessions to stop. On Windows a helper releases the command executable for replacement or removal. After a self-update, the worker runs Legion from uv's tool bin directory. The installed launcher checks that the repository still names the saved Guardian and reads the first line of the self-update log to resume the conversation and supply the lease prompt. Timeouts, logs and recovery are in the references for [running sessions](docs/reference.md#running-sessions-and-the-stop-event) and [overseer self-update](docs/reference.md#overseer-self-update).

The MCP `dispatch` tool runs admission in a worker thread in the server process. After the worker starts, admission continues through call cancellation. Admission reserves one journal row per accepted dispatch and returns refusal reasons to the caller. The detached runner claims the row and records its outcome in the home journal. A Codex lease uses the request's thread ID.

Fresh and repeated MCP dispatch receipts include a read-only attention check. After releasing the admission locks, it reads the repository's active and unclosed finished runs. For active runs it makes one process scan for live Legion waits with the matching home and ID, excluding zero-time polls. The scan skips unreadable candidates owned by another user. The receipt carries either the IDs that need a wait or collection, or an observation error with empty lists.

Admission reads the repository's security level from the checkout's `project.json` and records it in the launch record. `services/dispatch/_security.py` owns the level reader and guest account rules. Standard dispatch uses the host launcher, which refuses guest accounts. After checking identity and lease, Standard dispatch checks the selected account's metadata outside the dispatch and repository locks. Inside the admission guards, a repeat takes precedence, and the settings writer protects the final account binding and block check through reservation. Setup, update and removal skip guest folders.

Admission stages attachment bytes under a randomly named, owner-private directory in the Legion home run folder, outside both checkouts. Standard and Contained both copy after preflight and before taking the dispatch and repository lease locks. Before reservation, MCP sends copy progress to callers that request it, and later attachment messages from the runner stay in its log. The launch record holds the generated directory name, a fingerprint of the unordered source paths and any size warning. A repeat or refusal discards its unused copy after releasing the locks. The Standard runner gives the tool the absolute `LEGION_INBOX` path for that reservation. The copies are read-only to prevent accidental writes. Cancelled calls can recover the same receipt without reading the sources again. A resume makes a fresh snapshot from its own list. Terminal close removes the recorded snapshot before marking the row closed, and can retry after the directory is gone. If admission is interrupted before reservation, the owner can remove an unreferenced staging directory after confirming there is no live admission.

`services/dispatch/toolchains.py` owns recipe selection and the owner lock. It keys the record under the effective Legion home's `.legion/configuration/toolchains/` by the SHA-256 of the resolved host repository path with platform casing. The atomic record holds the full SHA-256 of the committed recipe blob or `stock`. The lock store must stay outside the repository and guest account folders. Recipe selection compares HEAD, the index and the checkout, then parses the committed bytes with `_contained.py`, which owns the recipe format and normalizes the script's line endings for execution. See the [owner workflow](docs/reference.md#contained-toolchain).

Once the repeat and lease checks pass, admission captures the approved toolchain from the checkout that supplies the security level before contacting Docker. The task worktree or review commit supplies the guest's code. Outside the admission locks, `_contained.py` checks the host tools and local engine. The image tag combines the packaged inputs with the approved recipe hash or a stock marker. An earlier journal entry can authorize reuse if the local engine and exact tagged image ID still match, even after container expiry. A change to Legion's packaged layer changes the tag without changing the owner lock.

When a build is needed, preflight renders the pinned base and stages only the packaged inputs and the optional script in a private context. The script comes from the captured recipe or, for the stock image, from the packaged `containment/Dockerfile.legion` in the same format. It runs as root in the image build before the common Legion layer validates prerequisites and installs the guest tooling. Legion overrides inherited startup settings and checks the closed profile and the immutable image ID from `--iidfile` before startup. Admission rechecks the lease, level and account before reserving the run. It renders POSIX guest arguments and records the clean Git target and full commit under the repository guard.

Both security levels use the same saved whole-account block at reservation, including on resume. The Contained receipt records the saved view and indicates the guest check is pending. After verifying the running container and before launching the member, the runner checks metadata as the non-root member with the image's configured client and the admitted account mount. The host owns evidence writes and the guest process has its own deadline within the five-second budget. An active block at this stage is recorded on the reserved run before cleanup. The detached runner owns the running container, and reusable containers are stopped while idle, so explicit limits uses saved guest evidence.

`_contained_git.py` owns capture, bundle exchange and import. The warm container for a repository and account mounts the selected account and keeps a root-owned Git mirror. The runner streams the admitted commit and brief into the stock guest helper. A warm mirror can receive an incremental bundle. The helper stages a fresh independent clone and output folder, runs the tool as the unprivileged member and reaps its descendants. It uses root with the same dropped capabilities to seed the mirror and protect the brief. Startup and reuse check the actual image, user, exact mounts, capabilities, namespaces, ports and attached networks on the recorded engine.

Contained dispatch uses the same admitted host snapshot as Standard. The runner packs the brief, any Git bundle, and the attachments into a temporary archive beside that snapshot and closes the archive after transfer. Attachment entries carry portable basenames, sizes and fixed file metadata. The helper extracts regular files into a read-only inbox beside the guest clone and the runner sets `LEGION_INBOX` to that guest path. Member cleanup leaves the inbox for the existing privileged discard before warm reuse. A resume stages only the new request's attachments.

Both modes can return bounded report files. A successful unstopped build can also return a thin result bundle. The runner stages the output archive, deletes the guest run folder on success, and stops the container before unpacking the archive or importing the bundle under the repository guard. Import refuses added or changed symlinks, new ignored paths, changes under `.legion/`, changed files with Git filters, and changes to paths with `~` followed by a digit in any component. It attempts to restore the host checkout and index if the advance fails. The journal stores fixed exchange failure reasons and UUID-shaped guest session IDs. The runner keeps the first reported Codex session ID and reads Claude Code session IDs from the JSON stream. Staging and logs stay on the host.

Before `up`, a detached process records cleanup and holds a per-container lock through startup and its 60-second command limit. The journal tracks the returned ID and marks a cleaned, stopped container idle. The next run takes ownership in a transaction under the same lock after checking the repository, resolved account folder, definition, image and stopped container profile, then starts the container with `docker start`. Failed checks cause replacement. The original engine must confirm removal after a failed or interrupted run, and pending cleanup reserves the account. A detached timer uses the deadline recorded from `containedIdleSeconds` at admission. The owner stop command, update and uninstall also use the journal to remove idle containers. The owner can clear terminal cleanup after confirmed permanent loss with `legion forget-container <id> --engine-gone`. Conductor preflight refuses Contained repositories.

See [Contained risks](docs/reference.md#contained-risks) in the reference.

Reconciliation fails expired, unclaimed reservations by their claim deadline and frees their worktrees. It checks the runner's process identity for claimed runs and records a disappeared runner as `lost`. While the update stop marker is active, the updater owns the outcome for rows with a recorded runner PID.

`legion wait` collects the result and stays a command because a background command is the only way a host tells the overseer a run ended. The MCP `dispatch_close` tool requires the current lease of the repository recorded in the row, including the request thread for Codex. It reconciles the run and records `closed_at` for terminal rows in a transaction. Status reads active and unclosed finished dispatches for the repository without reconciling the journal, so a restarted overseer finds its running dispatches there. Closed rows retain their outcomes and any worktree retirement. Admission resolves the account and its executable, validates the tool's plan and the worktree, and requires the repository lease and absence of a stop marker. Reviews use the same clean, detached snapshot check at admission and after the run. Model routing and limit decisions stay with the overseer under the owner's notes. Timeouts and recovery are in the reference under [running sessions and the stop event](docs/reference.md#running-sessions-and-the-stop-event).

## Key decisions and trade-offs

| Decision | Why | What it costs |
| --- | --- | --- |
| Workflows in skills, not code | One text for three CLIs; rules change without code | Skills guide, they do not enforce; critical rules need a code check too |
| Small Python app through uv | Same behavior everywhere; uv brings Python | uv is required on every machine |
| One lease per repository | One planner, one handoff, no conflicting edits | No parallel overseers in one repository |
| JSON by code, Markdown by agents | Structured state stays valid; prose stays free | Two files per item to keep together |
| Each strategy write is its own Git commit | Concurrent writers cannot lose work; history is in Git | Many small commits in the state repository |
| Private `.legion` Git repository by default | Notes and history stay out of the code repository | A second history; dismissing removes it |
| Standard workers use the owner's installed tools | Their checks run on the host setup | They use the owner's host access. Contained can isolate member work in a separate Linux checkout |
| One config folder per account | Many logins of one CLI side by side | Each folder is logged in and updated separately |

## Working on legion

- The local gate lives in [tools/check.py](tools/check.py). It runs the same checks as CI and stops at the first failure. See [AGENTS.md](AGENTS.md#tests) for the command and environment settings. In an orchestrated checkout the gate is indexed in `.legion/scripts/index.md`.
- Tests: Python tests with fakes in [tests/python](tests/python), the bootstrap tests that run `install.ps1` in `pwsh` and Windows PowerShell 5.1 and `install.sh` with fakes ([test_bootstrap.py](tests/python/repository/test_bootstrap.py)), the [integration suite](tests/integration) and the opt-in [Linux playground](tests/playground/README.md) for real accounts. The [test workflow](.github/workflows/tests.yml) runs two parallel Windows pytest shards and one job each on macOS and Linux. Lint, format and type checks run once per operating system. The [integration workflow](.github/workflows/integration.yml) runs on Windows, macOS and Linux.
- Generated files: `tools.json` and the shipped schemas come from [tools/generate.py](tools/generate.py); freshness tests fail when they are out of date.
- Releases: the [release workflow](.github/workflows/release.yml) keeps one release pull request with versions and changelog, publishes the tag and advances `stable`. A commit pushed to the release pull request by hand needs a `workflow_dispatch` run to post its `gate` and `integration` statuses.
- New CLI: add `skills/legion-<tool>/tool.json` (see the [tool schema](plugins/legion/schemas/tool.schema.json)) with install, limits and run references, regenerate and cover it in integration. New channel kind: add `channel.json` and test with the [fixture channel](tests/fixtures/channels/legion-fixture-channel/channel.json). New method or lesson: follow the [baseline sources](docs/knowledge-sources/legion-baseline/README.md). New strategy action: agree its input and effect first, then change MCP validation and the strategy service together.
