# Legion design

## Architecture

Legion is one plugin for Claude Code, Codex CLI and Copilot CLI. Claude Code and Copilot CLI share a marketplace manifest. Codex CLI uses its own, and each host has a plugin manifest. The shared skills hold workflows and owner decisions so they can evolve without changes to the runtime. Python handles work that needs predictable results, such as installation, process lifetime, status and structured state changes.

```mermaid
flowchart TD
    Bootstrap["Windows and POSIX bootstraps"] --> UV["uv"]
    UV --> CLI["Legion CLI"]
    CLI --> Plugin["Claude Code, Codex CLI and Copilot CLI plugins"]
    Plugin --> Hook["Session-start hooks"]
    Plugin --> Skills["Shared skills"]
    Plugin --> MCP["Local Model Context Protocol server"]
    Hook --> Skills
    Skills --> Overseer["Overseer session"]
    Skills --> Members["Member sessions"]
    Overseer -->|Assigns tasks| Members
    Members -->|Returns reports| Overseer
    Overseer -->|Reads and writes| MCP
    Members -->|Reads strategy| MCP
    MCP <-->|Reads and commits| State["Repository strategy state"]
```

## Python package boundaries

Keep dependencies pointing from entry points to services and from services to `core/`. Core owns shared path and home rules, data models, schemas and atomic writes, so it stays independent of services and host entry points. Services share those rules and own operations such as installation, accounts, repository setup, leases and strategy.

`cli/` parses commands and reports results. `mcp/` exposes the same read contracts through the CLI and calls the strategy service directly for writes. `hook/` supplies context at session startup and stays on the standard-library path, including the small cached-update reader it imports from installation. Every session waits for the hook, so it runs offline through uv with existing Python 3.12 or later. Missing prerequisites yield an installer hint and startup continues.

## Installation and session lifetime

- **Bootstrap and targets.** The bootstrap runs before Python is available. It obtains uv with approval, verifies the downloaded asset's SHA-256 digest and fetches over HTTPS, including redirects. It then runs the selected Python command in a temporary uv environment. The runtime comes from the local checkout or an archive of the official repository (`stable` by default, `main` on request). The marketplace source is selected independently. Install, update and uninstall discover stock CLIs on PATH and accounts recorded in personalisation, deduplicating resolved config folders. Target discovery uses those sources even when a host's config environment variable is set. The installed manifest supplies the reported version and the host CLI supplies registration and enabled state. One uv tool install uses the chosen checkout or newest successful plugin copy and constraints from its lockfile. An approved install or setup can also add the uv bin folder to PATH.
- **Stop and replace.** MCP servers and launch wrappers register their process IDs in the Legion home's `.legion/run/`. Wrappers record account identity and mark member runs for limits. Update and full uninstall signal only the registrations in that home. The caller and its ancestors are exempt. Watchers poll about once a second and wrappers end the host process tree. The updater prunes stale registrations and waits up to 30 seconds, including for Windows launchers to release the executable. A timeout clears the stop signal and aborts uv replacement or removal. Uninstall stops sessions before plugin and folder changes. The wrapper emits a Codex session ID on stderr so the overseer can record it in the handoff and resume that member. Other stopped member work can restart from the task file.
- **Windows handover.** An installed command schedules its own replacement or removal through a helper so Windows can release the executable. The helper waits up to 60 seconds, logs the result to `<home>/.legion/temp/uv-tool.log` and cleans up the stop file and temporary constraints. A timeout skips uv and folder deletion. A stop file expires after ten minutes if the helper is interrupted. For uninstall, the bootstrap can provide a temporary verified uv executable that survives bootstrap cleanup. Purge deletion follows a successful removal or an already absent tool. On macOS and Linux, uv replacement and removal run in the foreground.
- **Overseer self-update.** The request requires a saved handoff, the caller's live lease and a registered launcher. The detached worker can run from a copy of the installed uv environment while the command is replaced. It checks for changes and other active sessions before stopping the overseer, then applies plugin changes and replaces the command. It gives update commands three minutes each and ends a timed-out command's process tree before recovery. A failed uv replacement restores the previous command. Completed plugin changes stay applied. Relaunch uses the same account, repository, conversation, channels and arguments. Success requires seeing the replacement take the lease within 90 seconds. The repository's `.legion/temp/self-update.log` records stages and failure results. Worker diagnostics go to `<home>/.legion/temp/self-update.err`. If relaunch fails, the worker attempts delivery to configured Telegram destinations and leaves the handoff available for manual recovery.
- **Mode and lease.** The hook recognizes a member from `LEGION_ROLE=member` plus `LEGION_TASK`. Otherwise it looks for a repository handoff and offers to continue as overseer. It reports the lease record and uses cached update information. The lease records a host and session process identity. Lease commands check liveness before takeover, and a launched session can infer its tool and account from a registration in its process ancestry. Explicit tool and account values take precedence. After self-update the resumed overseer takes the stale lease with its saved identity and reads the handoff.

## State ownership

| Location | Who writes it |
| --- | --- |
| `~/.legion/configuration/` | Setup and account or channel commands maintain personalisation. The owner and their agents maintain plain-language notes. |
| `~/.legion/agents/`, `tools/`, `footprints.json` | Legion prepares account folders, installs portable prerequisites and records their PATH entries. The host CLIs own their settings, logins and conversations. |
| `~/.legion/run/`, `temp/` | Legion processes own their registrations and lifecycle commands own stop signals, cached results and diagnostics. uv owns the installed command and its environment. |
| `~/.legion/knowledge/` | The owner and the wiki maintain owner topics. The overseer manages the shipped baseline when knowledge is enabled. |
| `<repo>/.legion/configuration/`, `scripts/` | Repository setup creates the layout. The overseer maintains agreed workflow choices and the repository's indexed checks. |
| `<repo>/.legion/state/` | Only the lease holder edits the handoff. Strategy tools write structured state and history receipts. The overseer writes accompanying prose and detailed history. |

Private mode stores configuration, scripts and state in an inner Git repository under `.legion/`. Shared mode stores them in the code repository. Both leave local specs, plans and scratch out of Git.

Strategy item JSON holds status, waiting reasons and revisions. Sibling collections use `order.json`. Goals, milestones and backlog items have Markdown companions. Each effective strategy write holds a short lock across the reread, revision check and path-scoped Git commit in the repository that owns state. A rejected revision protects a more recent edit. Closing work saves a receipt in `history/goals-<year>.md` or `history/backlog-<year>.md`. Milestone closure also receipts its remaining dropped tasks. Goal and milestone receipts link to the overseer's detailed history.

The knowledge baseline ships as a sealed wiki checkpoint. The overseer verifies it and creates or resumes an owned topic named `legion-baseline-<12 hex>`, with a receipt containing the full checkpoint ID. It imports and compiles the checkpoint, archives the proven predecessor and publishes the full ID and topic in `<hub>/.legion-baseline.json` last. Readers use the topic named by a valid record while it is live, so a partially imported topic cannot become Legion's baseline. Topics of unproven ownership stay untouched.

## Guarantees to preserve

- Installation requires the owner's approval. Completed repeatable steps leave state alone and report `skip: <what> (already done)`. Keep credentials out of Legion's records and diagnostics. Use neutral account, host and path examples in version control.
- Member sessions have the owner's machine permissions. The MCP server permits them to read goals and backlog and refuses account status, limits and strategy writes when either member marker is present. Strategy writes are independent of the handoff lease.
- Resolve and compare directories through `resolve_directory` and `same_path` so aliases and Windows case variations refer to one target. Keep link-refusal checks lexical so resolving a path cannot hide a symlink or junction before a write or removal.

## Build, test and release

- Run the indexed gate in `.legion/scripts/index.md` in an orchestrated checkout. The gate combines Python checks, pytest with fakes and the temporary PowerShell bootstrap suite. Point the uv environment outside the plugin cache. Keep checkout and temporary test paths short on Windows, where nested fixtures can hit path limits. The bootstrap must parse in Windows PowerShell 5.1 as well as PowerShell 7. Local tests use a fake user PATH sink. Exercise real PATH writes only on disposable CI hosts. [Local test prerequisites](AGENTS.md)
- CI runs the gate and a separate integration suite on Windows, macOS and Linux. Use the opt-in Linux playground for scenarios with real accounts. [CI gate](.github/workflows/tests.yml), [integration](.github/workflows/integration.yml), [playground](tests/playground/README.md)
- Regenerate `tools.json` and the shipped schema files from their source descriptors and Python models. The freshness tests compare the committed artifacts with generated output. [Generator](tools/generate.py), [freshness tests](tests/python/legion/test_generated.py)
- Release Please keeps a release pull request with the changelog and versions in all three `plugin.json` files. Merging it publishes the tag and GitHub Release. The release workflow advances `stable` to the released commit. If a commit is pushed to the release pull request by hand, run the release workflow via `workflow_dispatch` to post the `gate` and `integration` statuses on its new head. [Release workflow](.github/workflows/release.yml)

## Extending Legion

- For a host CLI, add `skills/legion-<tool>/tool.json` under the plugin and its install, limits and run references. Use the tool schema, regenerate the index and cover the host in integration. [Tool schema](plugins/legion/schemas/tool.schema.json)
- For a channel kind, add a `channel.json` descriptor under its skill and use the fixture channel to exercise the boundaries. [Fixture channel](tests/fixtures/channels/legion-fixture-channel/channel.json)
- For a method or lesson, follow the source and checkpoint procedure. [Knowledge baseline sources](docs/knowledge-sources/legion-baseline/README.md)
- For a strategy action, agree on its public input and effect first. Update MCP validation and the strategy service together. Exercise the action at the tool boundary, including stale revisions, history and the scope of the Git commit where applicable.
