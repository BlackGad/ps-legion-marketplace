# Adding a CLI

Keep CLI specifics in its skill and use the client’s native marketplace and plugin protocol. Run commands from the repository root. Set an absolute `UV_PROJECT_ENVIRONMENT` outside the plugin in **every shell** running uv against `plugins/legion`. A stray `plugins/legion/.venv` fails `test_no_pwsh.py`.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.legion/temp/python/env'
```

```sh
export UV_PROJECT_ENVIRONMENT="$PWD/.legion/temp/python/env"
```

## 1. Collect examples from the client

Record the client version, tested systems, arguments, exit codes and sanitized replies in `tests/fixtures/tools/legion-<id>/formats.json` with a short `README.md`.

- Install and version commands, profile variable, sign-in arguments and file evidence, interactive and unattended arguments, fresh and resume IDs and arguments, and quota command and wire format.
- Marketplace and plugin commands, both listing shapes, cache and manifest paths, and the exported plugin root variable.
- Native startup and stop event names, the stop event’s payload key and value, `"stop_hook_active": false`, and the payload key for the conversation ID if present. Record the hook shell commands and output, rules filename and literal import prefix.

Start with a failing `tests/python/legion/test_<id>.py`. Follow the [test style checks](../tests/python/test_style.py) and run them early. Use `pytest.MonkeyPatch.context()` for scoped patches because `monkeypatch.undo()` lifts the test fence. Use [the Sample Studio tests](../tests/python/legion/test_adding_cli.py) as patterns.

- Account, version and placement. Use `account_command` from `legion.services.accounts._account_command`. See `test_identity` and `test_eligibility`.
- Launch and conversation. Use `run_account_result` from `legion.services.accounts._launch`. See `test_modes` for `before_start` and receipt checks. Cover fresh and resume arguments, brief and report paths, and matching, wrong or missing conversation evidence.
- Limits. Use `check_account` from `legion.services.limits` and `probe` from `legion.services.limits.limit_probes`. See `test_limits` and `test_limit_probe_reports_why_it_could_not_run`.
- Discovery. Import `_plugins` from `legion.services.lifecycle`. `_plugins.install` takes a `Source` and returns `((version, path), message)` or `(None, message)`. Follow `test_discovery` for `Source.resolve`, faking `_plugins.run_command` and testing install, skip, update and refusal. Fake install copies the plugin into the native cache, at `<installedRoot>/<version>` for a versioned cache.
- Hook and catalog round trip. Register `generator` from `test_tools_index` as Sample Studio does and request the pytest fixture as an argument (`def test_round_trip(generator: ModuleType) -> None:`). See `packaged_fixture` for setting `generator.PLUGIN_ROOT` and invoking `generator.main` with `CliRunner`. Follow `test_fixture_generation_round_trip` for byte comparisons, `--check` failure and hook removal.

`entry, account, plugin = shipped_tool("quill", tmp_path, monkeypatch)` from [launcher_fakes.py](../tests/python/legion/launcher_fakes.py) needs a generated catalog. It stages the plugin, bootstraps and `tools/`. Its PATH stand-in prints the profile and arguments and exits 3. For scripted replies use `write_shim(tmp_path / "bin", entry.command, Path(__file__).with_name("fake_cli.py"))` from [fake_cli.py](../tests/python/legion/fake_cli.py).

In `fake_cli.py`, model both list replies on `sample_listing` and `formats.json`. Read `FAKE_CLI_MARKETPLACE_CHECKOUT` for the marketplace path and the tool’s `configEnv` (such as `QUILL_HOME`) to find the installed manifest’s `version`. `shipped_tool` sets both. Use `monkeypatch.setenv` to set them yourself. For an update, point the source and checkout variable at `plugin.parents[1]`. Dispatch by executable name under `__main__` with `sys.argv[2:]`.

## 2. Add the skill and its descriptor

After the first test run, add `tool.json`, `SKILL.md`, the hook template, then the references. Run the generator in step 5. Finish the readers and manifests, then get the tests to pass.

Match the ID in `plugins/legion/skills/legion-<id>/`, `tool.json` and the `name` in `SKILL.md`. Use lowercase letters, digits and hyphens, starting with a letter. Generation rejects duplicate and [helper recipe](../plugins/legion/helpers.json) IDs. Check `command` and `configEnv` for case-insensitive duplicates in the [catalog](../plugins/legion/tools.json).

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
| `hooks.rulesFile`, `hooks.importPrefix`, `hooks.threadEnv`, `hooks.threadMeta`, `hooks.turnEnd` | Give the rules filename and literal import prefix, including trailing space. `turnEnd` holds the event payload key, required value and, with `threadEnv`, the conversation key. The payload must also include `"stop_hook_active": false`. Set `threadMeta` to the MCP request key if available. |
| `install.container`, `install.sshSystems` | Start with local runs. Enable containers only after real guest checks pass. List only SSH systems with evidence. Legion also checks the existing SSH protocol roster, which a descriptor cannot extend. |

Sign-in verification through a separate command such as `whoami --json` is not supported yet.

For example, `"turnEnd": ["hook_event_name", "Stop", "session_id"]` with `"threadEnv": "QUILL_THREAD_ID"` matches `{"hook_event_name": "Stop", "session_id": "room-17", "stop_hook_active": false}` when `room-17` is the lease’s conversation ID. `threadEnv` names the shell variable used to record that ID.

## 3. Write the instructions and client readers

The `SKILL.md` description must start with `Use when`, as checked by [test_manifests.py](../tests/python/repository/test_manifests.py). Keep commands, paths and flags in the linked references.

```markdown
---
name: legion-quill
description: Use when installing Quill CLI, signing in, checking quota, running a session or managing the plugin.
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

- `docs/reference.md`. In Modes, find `can take over later`. In Tools catalog, find `lists the supported coding CLIs`. Add the client to both sentences, the Skills table and the guides for install, accounts and plugins. Review Telegram and placement where applicable.
- `AI.md`. In Capabilities, find `Register accounts for` and add the client to that bullet.
- `DESIGN.md`. Find `Legion turns several agent CLIs` and `Claude and Codex receive UTF-8 text`. Add the client to the opening sentence and describe its startup output. Update placement and skill references as needed. Update README if the quick start or what Legion offers changes.
- Search `agentStop` in all three docs. Update the “Outstanding waits or results” sentence in `docs/reference.md`, the turn-end hook list in `AI.md` and the event and payload paragraphs in `DESIGN.md`.

Expect `tools.json` and the generated hook to change. Schemas change only for new enumerated values in schema models. Replace `quill` with your ID. Run all three named process test files whenever you add or change a hook template or `plan.py`. Set `LEGION_TEST_PWSH` to the absolute path to `pwsh` for PowerShell 7 cases. Recheck failures at the starting revision in a clean checkout with its own uv environment.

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

For real clients, add [installed-client cases](../tests/integration/run.py) and [CI matrix](../.github/workflows/integration.yml) entries for each supported system. Exercise marketplace and plugin lifecycle, skill and hook discovery, root expansion and supported run paths.
