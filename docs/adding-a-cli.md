# Adding a CLI

Keep CLI specifics in its own skill and use the client’s native marketplace and plugin protocol. Run commands from the repository root. In **every shell** that runs uv against `plugins/legion`, first set an absolute `UV_PROJECT_ENVIRONMENT` outside the plugin. A stray `plugins/legion/.venv` fails `test_no_pwsh.py`.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.legion/temp/python/env'
```

```sh
export UV_PROJECT_ENVIRONMENT="$PWD/.legion/temp/python/env"
```

## 1. Collect examples from the client

Before writing a descriptor, capture these facts with the client version and tested systems. Record arguments, exit codes and shapes using sanitized replies in `tests/fixtures/tools/legion-<id>/formats.json` with a short `README.md`.

- Install and version commands, profile variable, sign-in arguments and file evidence, interactive and unattended arguments, fresh and resume IDs and arguments, and quota command and wire format.
- Marketplace and plugin commands, both listing shapes, cache and manifest paths, and the exported plugin root variable.
- Native startup and stop event names, the stop payload key and value and any conversation key, shell commands and expected output, and the rules filename and literal import prefix.

Create `tests/python/legion/test_<id>.py`. Use `entry, account, plugin = shipped_tool("quill", tmp_path, monkeypatch)` from [launcher_fakes.py](../tests/python/legion/launcher_fakes.py), as in [test_launch.py](../tests/python/legion/test_launch.py). It registers a fake account in `tmp_path`, sets up PATH and copies the plugin. Run your test file first. It fails until the skill exists and the catalog has been generated. Generate as soon as `tool.json` and `SKILL.md` exist. Use [the Sample Studio tests](../tests/python/legion/test_adding_cli.py) as models for your assertions.

- Account, version and placement. Check profile and version arguments, sign-in evidence and unsupported placements.
- Launch and conversation. Use `run_account_result` to check which interactive modes get a receipt. Unattended modes such as `exec` and exact `NONINTERACTIVE_MODES` tokens before `--` are ineligible. Check fresh and resume arguments, brief and report paths, and acceptance of matching conversation evidence and refusal of wrong or missing evidence.
- Limits. Use `check_account` with a fake process. Check profile, arguments, windows and resets, and signed-out, malformed and timed-out replies.
- Discovery. Use `_plugins.Source.resolve(REPO, "release", True)` (`REPO` comes from `conftest`) and fake `_plugins.run_command`. The helper sets `FAKE_CLI_MARKETPLACE_CHECKOUT` to `REPO`. Make fake install copy `plugin` to the profile’s native cache path. For an update that changes the manifest, point both the source and that variable at the staged checkout (`plugin.parents[1]`). Check install, repeat skip and update, plus refusal of wrong origin, malformed or ambiguous listings and linked roots.
- Hook and catalog round trip. Move the skill out of `plugin` and generate a baseline. Restore it, generate twice and compare bytes, and check the new catalog entry and hook. Remove it again, check that `--check` fails, then regenerate and confirm the baseline and hook removal. Use `generator = test_tools_index.generator` and invoke `generator.main` with `CliRunner` after pointing `generator.PLUGIN_ROOT` at `plugin`. The helper stages both root bootstrap scripts and `tools/` for this.

In [fake_cli.py](../tests/python/legion/fake_cli.py), model `<id>_listing(args)` on `sample_listing`. Serve both native marketplace and plugin list commands from `formats.json`. Supply the temp marketplace path and set the plugin row’s `version` from its installed manifest. Dispatch to the function with `sys.argv[2:]` for your executable under `__main__`, before `main()`.

## 2. Add the skill and its descriptor

Match the ID in `plugins/legion/skills/legion-<id>/`, `tool.json` and the `name` in `SKILL.md`. Start with a lowercase letter and use lowercase letters, digits and hyphens. Generation rejects duplicate IDs and IDs shared with [helper recipes](../plugins/legion/helpers.json). Manually check `command` and `configEnv` against other values in the [catalog](../plugins/legion/tools.json), ignoring case.

Use the [descriptor schema](../plugins/legion/schemas/tool.schema.json) and the [fixture descriptor](../tests/fixtures/tools/legion-fixture/tool.json) as models.

| Required field | What to put there |
| --- | --- |
| `schemaVersion`, `id`, `command`, `configEnv` | Use version `1`, the short ID, a bare executable name and the client’s account-directory variable. The fixture uses `fixture`, `sample-cli` and `SAMPLE_HOME`. |
| `signinArgs`, `loginFiles`, `loginFiles.ready`, `loginFiles.link` | Give sign-in arguments such as `["connect"]`. An empty list starts the client directly. Use `{}` if there are no file indicators. The only allowed keys are `ready` for a sign-in file, for example `{"ready": "session.json"}`, and `link` for a file Legion checks for filesystem links before reopening a run, such as Copilot’s `config.json`. |
| `foundry`, `overseerArgs` | Use `null` for no Foundry support. Give the arguments for opening an interactive coordinating session, such as `["studio"]`. Use `[]` if the default invocation already opens one. |
| `install`, `install.check`, `install.hint`, `install.windows`, `install.macos`, `install.linux` | Give a check beginning with the executable basename, such as `["sample-cli", "--version"]`, and an install hint. Use `null` for Windows when there is no automatic recipe. |
| `install.macos.needs`, `install.macos.commands`, `install.macos.docs`, `install.linux.needs`, `install.linux.commands`, `install.linux.docs` | List helper IDs, commands as argument arrays, and the install documentation. Empty command arrays can accompany manual instructions. |
| `plugin`, `plugin.marketplaceAdd`, `plugin.marketplaceAddRef`, `plugin.marketplaceRemove`, `plugin.marketplaceUpdate`, `plugin.marketplaceList` | Give the client’s native marketplace arguments. The add commands use `{source}` and the pinned form also uses `{ref}`. |
| `plugin.install`, `plugin.uninstall`, `plugin.update`, `plugin.list`, `plugin.marketplaceListing`, `plugin.listing` | Give the native plugin arguments and describe both JSON listings. The list command can use `{marketplace}`. |
| `plugin.marketplaceListing.format`, `plugin.marketplaceListing.nameField`, `plugin.listing.format`, `plugin.listing.idField`, `plugin.listing.enabledField` | Use `json` and name the keys observed in both replies. Each installed plugin row needs a literal `version` string matching the manifest. |
| `hooks`, `hooks.hint` | Explain any first-run hook approval. Use an empty hint if the client needs none. |

| Conditional field | When to use it |
| --- | --- |
| `versionBanner`, `versionCheckArgs`, `minimumMemberVersion` | Match the observed banner with a regular expression containing `{version}`. Add flags the client needs before `--version`, such as Copilot’s `--no-auto-update`. Set a minimum when older releases lack features the run needs. |
| `install.windows.wingetId`, `install.windows.portableCommand`, `install.windows.download`, `install.windows.npmWhenAvailable` | A Windows recipe needs the first three. Choose the supported download form for each entry using the schema. Add the npm path when the client supports it. |
| `identityEnvironment.prefixes`, `identityEnvironment.configVariable`, `identityEnvironment.directory`, `identityEnvironment.reserved`, `identityEnvironment.clearOnLaunch` | Declare the names and directory the client uses for identity, plus names that need protection or clearing. The fixture declares `SAMPLE_LOGIN_`, `SAMPLE_LOGIN_DIR` and `sample-login`. |
| `identityEnvironment.probeDefaults`, `identityEnvironment.guestDefaults`, `identityEnvironment.localPresenceOnly`, `identityEnvironment.requiresTerminal` | Give non-secret probe or guest defaults. Use `localPresenceOnly` with `loginFiles.ready` for file-presence checks. Set `requiresTerminal` if necessary. When the quota reply itself indicates sign-in, use `loginFiles: {}` and raise `ProbeError("not signed in")` when indicated. |
| `accountSettings`, `allowRules`, `foundry.deploymentPrefix`, `foundry.aliases`, `foundry.preferredToken` | Supply profile settings or permission rules only if the skill’s profile reader uses them. A Foundry recipe needs the deployment prefix and alias list and can prefer a token from a deployment name. |
| `overseerNameArgs.arguments`, `overseerNameArgs.onResume`, `memberResume.directory`, `memberResume.argumentPrefix` | For session naming, use an argument template such as `["--name", "{name}"]` and specify if it applies on resume. For a client that takes a caller-supplied run ID, give both the session directory and exact argument prefix, as Copilot does. |
| `plugin.defaultConfigDir`, `plugin.installedRoot`, `plugin.manifestPath`, `plugin.rootEnv`, `plugin.listingEnv` | Give the default profile and listing environment if needed. `installedRoot` is the cache path relative to the profile, for example `plugins/cache/marketplace/legion`. Each copy, including a version subfolder such as `1.2.3`, must contain the manifest at `manifestPath` relative to that copy (`plugin.json` by default). Use `installed_manifests` in `plan.py` for a different layout. Declare the root variable used by the hook in `rootEnv`. |
| `plugin.marketplaceListing.collectionField`, `plugin.marketplaceListing.rootField`, `plugin.listing.collectionField`, `plugin.listing.marketplaceField` | Point to nested arrays where present, such as `workspace.extensions`. Name the source root where reported and the marketplace column if the plugin ID and marketplace come back separately. |
| `hooks.rulesFile`, `hooks.importPrefix`, `hooks.threadEnv`, `hooks.threadMeta`, `hooks.turnEnd` | Give the rules filename and literal import prefix, including any trailing space. In `turnEnd`, item 1 is the top-level stdin JSON key and item 2 is its required value. Item 3, when `threadEnv` is set, is the JSON key holding the conversation ID. Set `threadMeta` separately to the MCP request key if available. |
| `install.container`, `install.sshSystems` | Start with local runs. Enable containers only after real guest checks pass. List only SSH systems with evidence. Legion also checks the existing SSH protocol roster, which a descriptor cannot extend. |

Sign-in verification through a separate command such as `whoami --json` is not supported yet.

For example, `"turnEnd": ["hook_event_name", "Stop", "session_id"]` with `"threadEnv": "QUILL_THREAD_ID"` matches `{"hook_event_name": "Stop", "session_id": "room-17", "stop_hook_active": false}` when `room-17` is the lease’s conversation ID. `threadEnv` names the shell variable used to record that ID.

## 3. Write the instructions and client readers

Start `SKILL.md` with this template. Link each operation to the matching reference and keep commands, paths and flags there.

```markdown
---
name: legion-quill
description: Use for Quill CLI installation, accounts, quota, running or plugin setup.
---
# Quill CLI tool
## Operations
- Install the CLI. See references/install.md.
- Sign in to an account. See references/accounts.md.
- Check quota. See references/limits.md.
- Run or resume a session. See references/run.md.
- Manage the plugin and hooks. See references/plugins.md.
```

- `references/accounts.md` gives the profile path or variable, sign-in command and sign-in check.
- `references/install.md` gives prerequisites and the approved install and version-check commands for each supported system. Name any manual steps.
- `references/limits.md` gives the quota check command and explains the windows, resets and signed-out or unavailable results.
- `references/run.md` gives interactive and unattended invocations, where the report goes, and the same-account and checkout rules for any resume command.
- `references/plugins.md` gives native marketplace and plugin list, install, update and remove commands. If hooks need approval, document the steps and put the first action in `hooks.hint`. Otherwise use `"hooks": {"hint": ""}` and say no approval is needed.

In `plan.py`, read the stdin JSON request with `brief`, `report`, `worktree`, `run`, `model` and `resume` (the last two may be `null`). Print `args` without the executable, `stdin` (`"brief"` or `"none"`) and `fallback` (the report fallback path). For resume, echo the UUID in `session` and pass it to the client. Only supply a fresh `session` for a client with caller-supplied UUIDs. A local interactive ID can be opaque. See the [Codex plan](../plugins/legion/skills/legion-codex/plan.py) for brief input or the [Copilot plan](../plugins/legion/skills/legion-copilot/plan.py) for file input and caller-supplied IDs. The plan entry point runs with Python isolation, without sibling imports or `PYTHONPATH`.

Export `INTERACTIVE_MODES` (allowed first arguments or aliases) and `NONINTERACTIVE_MODES` (exact tokens checked before `--`). A bare invocation qualifies. Either collection may be empty (`()` or `set()`). If `run --print` alone is unattended, put `run` in the tuple and `--print` in the set. Export `PROFILE = None` when setup needs no edit. Use the [Claude plan](../plugins/legion/skills/legion-claude/plan.py) for profile edits and the [fixture plan](../tests/fixtures/tools/legion-fixture/plan.py) for optional session, discovery and provider exports.

In `limits.py`, match `CONFIG_ENV` to the descriptor and declare extra identity prefixes to clear in `PROBE_IDENTITY_PREFIXES`. Set `LABEL`, `TITLE` and `ICON`, and `BAR_WINDOWS` (short window, week, month, each a tuple of accepted names or `None`). `BAR_SCOPES` maps limit IDs to allowed windows or `None` for all windows. Use `{}` for bars using only unscoped rows.

Set `ARGUMENTS` to the probe arguments. Inspect the raw wire output. An LSP-style `Content-Length` header and blank line mean `FRAMED = True`. One JSON object per line means `FRAMED = False`. A one-shot command can call `pipe.receive()` directly. For a request/response server use `Stdio.send()` and `receive()`, or `rpc(pipe, id, method, params)` from `legion.services.limits.limit_probes._shared`. That helper adds the `jsonrpc` envelope for framed pipes. See the [Codex reader](../plugins/legion/skills/legion-codex/limits.py) and [fixture reader](../tests/fixtures/tools/legion-fixture/limits.py). In tests, replace `_shared.open_stdio` with a context manager yielding a fake with `send`, `receive` and `framed`.

In `read_pipe(pipe: Stdio)`, return `Measurement(rows, observed_at, blocks)`. Time is in Unix seconds. `blocks` maps `None` for an account-wide block or a model ID to a reset `datetime`. Use `{}` without a known block and pass verified `identity=` if available. Legion owns deadlines, cleanup and admission. Report unknown measurements as unknown.

Keep Legion imports in skill functions to avoid import cycles. For types used only in annotations, use `TYPE_CHECKING` and postponed annotations. Import `LimitRow`, `Measurement` and `ProbeError` from `legion.services.limits.limit_probes` and `Stdio` from its `_stdio` module. See the [Claude reader](../plugins/legion/skills/legion-claude/limits.py) for `probe_command` and the [Claude stream reader](../plugins/legion/skills/legion-claude/stream.py) for `OutputStream`. Add `stderr_hit` or `unavailable_model` to handle client-specific failures.

## 4. Wire up native discovery and placement

Put the template in the skill’s `hooks/` with a unique lowercase JSON filename that starts with a letter and uses letters, digits and hyphens. The generator copies it into [the plugin’s hooks](../plugins/legion/hooks) and checks `plugin.rootEnv`. Use any event names and entry structure the client supports. Claude and Codex use `SessionStart` and `Stop`. Copilot uses `sessionStart` and `agentStop`.

Run `session_start.py` offline with `--format text` for plain text or `--format context-json` for an `additionalContext` object. Pass the stop event to `legion _turn-end` on stdin and let the turn end with `{}` if the command fails. This POSIX example uses Claude-style entries.

```json
{"hooks": {
  "SessionStart": [{"hooks": [{"type": "command", "command": "uv run --no-project --no-python-downloads --offline --quiet --python \">=3.12\" \"${QUILL_PLUGIN_ROOT}/hooks/session_start.py\" --format text"}]}],
  "Stop": [{"hooks": [{"type": "command", "command": "legion _turn-end || echo '{}'", "timeout": 5}]}]
}}
```

On Windows use the shell and keys the client supports, for example `commandWindows` with `"$env:QUILL_PLUGIN_ROOT\hooks\session_start.py"` in PowerShell (double the backslashes in JSON). See the [shared hooks](../plugins/legion/skills/legion-claude/hooks/hooks.json) for the Windows stop command and [Copilot’s template](../plugins/legion/skills/legion-copilot/hooks/copilot-hooks.json) for `powershell` and `bash` keys. Test the new tool’s command, root and output in its own file. The full-string pin in [test_manifests.py](../tests/python/repository/test_manifests.py) covers the existing hook manifests.

Ship the marketplace and plugin manifests the client expects. For container or SSH support, follow the [placement rules](reference.md#member-placement). Container support needs a skill `Dockerfile`, for example [Claude’s image](../plugins/legion/skills/legion-claude/Dockerfile), and checks of the shared guest, dedicated account, version and member UID.

## 5. Generate, package and test

Update these docs before the gate.

- `docs/reference.md`. Add a [Skills](reference.md#skills) row, add the client to [Tools catalog](reference.md#tools-catalog) and [Modes](reference.md#modes), and link `install.md`, `accounts.md` and `plugins.md` in [CLI guides](reference.md#prerequisites-and-cli-guides). For hooks, update the “Outstanding waits or results” sentence in [Resolve startup and turn-end notices](reference.md#resolve-startup-and-turn-end-notices). Search for `agentStop` and review Telegram and placement for any behavior that applies.
- `AI.md`. Add the client to [Capabilities](../AI.md#capabilities) and update its event in [Configuration and guarantees](../AI.md#configuration-and-guarantees).
- `DESIGN.md`. Update the opening sentence of [The idea](../DESIGN.md#the-idea) and the [start](../DESIGN.md#session-start-hook) and [stop](../DESIGN.md#turn-end-hook) hook descriptions. Update placement sections, container files and skill references where the client adds support. Update README if the quick start or what Legion offers changes.

Run generation, freshness and the gate. Expect `tools.json` and the generated hook to change. Schemas change only if you also add an enumerated value to a schema model. Replace `quill` below with your ID. Run `pytest -m integration` on any process test files you touched, such as the hook and plan files shown here. Set `LEGION_TEST_PWSH` to the absolute path to `pwsh` for PowerShell 7 cases. If the gate fails, run the failing test on a clean checkout of the starting revision with its own uv environment to check whether the failure predates your change.

```sh
uv run --project plugins/legion python tools/generate.py
uv run --project plugins/legion python tools/generate.py --check
uv run --project plugins/legion --frozen --extra mcp --group dev pytest tests/python/legion/test_quill.py
uv run --no-project python tools/check.py
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -m integration tests/python/legion/test_hook_commands.py tests/python/legion/test_turn_end_hook.py tests/python/legion/test_dispatch_plans.py
```

`test_quill.py` proves the new tool. The rehearsal below is for [Sample Studio](../tests/fixtures/tools/legion-fixture) and should have zero `XFAIL` or `XPASS`. [`legion-fourth`](../tests/fixtures/tools/legion-fourth) is a descriptor fixture for generator argument tests. Keep both out of the shipped catalog and wheel.

```sh
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -rxX tests/python/legion/test_adding_cli.py
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -m wheel tests/python/test_wheel.py
```

For real clients only, add cases to the [installed-client suite](../tests/integration/run.py) and its [CI matrix](../.github/workflows/integration.yml) for each supported system. Exercise the native marketplace and plugin lifecycle, skill and hook discovery, root expansion and supported run paths with the real executable.
