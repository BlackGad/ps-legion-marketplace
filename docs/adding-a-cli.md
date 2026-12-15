# Adding a CLI

Keep CLI specifics in that CLI’s own skill. Legion’s core stays tool-neutral and applies the same checks wherever capabilities match. Legion must stay installable through each tool’s own default marketplace and plugin protocol.

Run the commands from the repository root. Set `UV_PROJECT_ENVIRONMENT` to an absolute path outside the plugin tree so uv keeps its `.venv` out of the shipped plugin.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.legion/temp/python/env'
```

```sh
export UV_PROJECT_ENVIRONMENT="$PWD/.legion/temp/python/env"
```

## 1. Collect examples from the client

Record the client version and operating system. Capture the exact arguments, environment variable names, exit codes and output shapes for installation, sign-in, version checks, interactive and unattended runs, fresh and resumed sessions, and account limits. Capture native marketplace and plugin listings, install and update results, startup and stop events, and the rules-file import syntax. Use sample data and strip secrets and personal data before saving anything.

Add `tests/python/legion/test_<id>.py` before writing the skill. Use the shipped catalog and a temporary `Agent` profile. Copy the setup from `client_environment` in [test_adding_cli.py](../tests/python/legion/test_adding_cli.py), with a stand-in for your executable on a temporary `PATH` and a matching `shutil.which` stub. Patch process calls at the boundary. Cover these cases through Legion’s entry points:

- Account and version checking use the selected profile, sign-in evidence and version arguments. Check rejection of an unsupported placement. See `test_version_probe_uses_the_skills_defaults` and `test_account_add_refuses_ineligible_placements`.
- Launches distinguish interactive from unattended arguments. Assert the fresh member arguments, brief and report paths, and resume arguments and ID when supported. Check that the hook accepts matching conversation evidence and refuses wrong or missing evidence. See `test_modes`, `test_fixture_prepares_local_member` and `test_conversation`.
- Quota probes use the selected profile and exact arguments. Check the parsed windows and resets, and the result for signed-out, malformed and timed-out replies. See `test_limits` and `test_limit_probe_reports_why_it_could_not_run`.
- Discovery and generation need the tests described in steps 4 and 5.

Run your new file before adding the skill and check that it fails on the missing behavior. Substitute your ID for `quill`.

```sh
uv run --project plugins/legion --frozen --extra mcp --group dev pytest tests/python/legion/test_quill.py
```

Keep sanitized event, quota and listing replies in `tests/fixtures/tools/legion-<id>/formats.json` with a `README.md` explaining them. In [fake_cli.py](../tests/python/legion/fake_cli.py), add a `<id>_listing(args)` function beside `sample_listing`. Check the native list arguments, print the matching fixture JSON, fill any temporary paths, and return `0`. Add a `sys.argv[1]` branch for the new executable under `__main__`, before the existing `main()` dispatch, and pass `sys.argv[2:]` to your function. Use [limits_fake_cli.py](../tests/python/legion/limits_fake_cli.py) when a test needs a fake quota process.

[Sample Studio (`legion-fixture`)](../tests/fixtures/tools/legion-fixture) is the test-only skill for the end-to-end rehearsal. A shipped skill already lives in the plugin, so its tests can use it without staging `packaged_fixture` or `sample`. [`legion-fourth`](../tests/fixtures/tools/legion-fourth) is a descriptor-only fixture with skill front matter for generator tests of literal arguments.

## 2. Add the skill and its descriptor

Create `plugins/legion/skills/legion-<id>/`. Match the lowercase ID in the folder, `tool.json`, and the `name: legion-<id>` front matter in `SKILL.md`. Start the ID with a letter and use only letters, digits and hyphens. Give the skill a `description` that explains when to use it. The generator rejects duplicate tool IDs and IDs shared with [helper recipes](../plugins/legion/helpers.json). Platform prerequisites refer to helper IDs. [The manifest tests](../tests/python/repository/test_manifests.py) check the front matter.

Check `command` and `configEnv` collisions by comparing each value with the same field in the [catalog](../plugins/legion/tools.json), ignoring case. This is a manual check. Generation validates their syntax.

Use the [descriptor schema](../plugins/legion/schemas/tool.schema.json) and compare the [Claude](../plugins/legion/skills/legion-claude/tool.json), [Codex](../plugins/legion/skills/legion-codex/tool.json), [Copilot](../plugins/legion/skills/legion-copilot/tool.json) and [fixture](../tests/fixtures/tools/legion-fixture/tool.json) descriptors. The tables use dotted paths for fields inside an object.

| Required field | What to put there |
| --- | --- |
| `schemaVersion`, `id`, `command`, `configEnv` | Use version `1`, the short ID, a bare executable name and the client’s account-directory variable. The fixture uses `fixture`, `sample-cli` and `SAMPLE_HOME`. |
| `signinArgs`, `loginFiles`, `loginFiles.ready`, `loginFiles.link` | Give sign-in arguments such as `["connect"]`. An empty list starts the client directly. Use `{}` if there are no file indicators. The only allowed keys are `ready` for a sign-in file, for example `{"ready": "session.json"}`, and `link` for a file Legion checks for filesystem links before reopening a run, such as Copilot’s `config.json`. |
| `foundry`, `overseerArgs` | Use `null` for no Foundry support. Give the arguments for opening an interactive coordinating session, such as `["studio"]`. Use `[]` if the default invocation already opens one. |
| `install`, `install.check`, `install.hint`, `install.windows`, `install.macos`, `install.linux` | Give a check beginning with the executable basename, such as `["sample-cli", "--version"]`, and an install hint. Use `null` for Windows when there is no automatic recipe. |
| `install.macos.needs`, `install.macos.commands`, `install.macos.docs`, `install.linux.needs`, `install.linux.commands`, `install.linux.docs` | List helper IDs, commands as argument arrays, and the install documentation. Empty command arrays can accompany manual instructions. |
| `plugin`, `plugin.marketplaceAdd`, `plugin.marketplaceAddRef`, `plugin.marketplaceRemove`, `plugin.marketplaceUpdate`, `plugin.marketplaceList` | Give the client’s native marketplace arguments. The add commands use `{source}` and the pinned form also uses `{ref}`. |
| `plugin.install`, `plugin.uninstall`, `plugin.update`, `plugin.list`, `plugin.marketplaceListing`, `plugin.listing` | Give the native plugin arguments and describe both JSON listings. The list command can use `{marketplace}`. |
| `plugin.marketplaceListing.format`, `plugin.marketplaceListing.nameField`, `plugin.listing.format`, `plugin.listing.idField`, `plugin.listing.enabledField` | Use `json` for both formats and name the keys observed in the replies. The fixture identifies installed plugins by `name` and reads `active` for their enabled state. |
| `hooks`, `hooks.hint` | Explain any first-run hook approval. Use an empty hint if the client needs none. |

Add the fields below when the corresponding behavior is supported. Follow the schema for the required fields inside each block.

| Conditional field | When to use it |
| --- | --- |
| `versionBanner`, `versionCheckArgs`, `minimumMemberVersion` | Match the observed banner with a regular expression containing `{version}`. Add flags the client needs before `--version`, such as Copilot’s `--no-auto-update`. Set a minimum when older releases lack features the run needs. |
| `install.windows.wingetId`, `install.windows.portableCommand`, `install.windows.download`, `install.windows.npmWhenAvailable` | A Windows recipe needs the first three. Choose the supported download form for each entry using the schema. Add the npm path when the client supports it. |
| `identityEnvironment.prefixes`, `identityEnvironment.configVariable`, `identityEnvironment.directory`, `identityEnvironment.reserved`, `identityEnvironment.clearOnLaunch` | Declare the names and directory the client uses for identity, plus names that need protection or clearing. The fixture declares `SAMPLE_LOGIN_`, `SAMPLE_LOGIN_DIR` and `sample-login`. |
| `identityEnvironment.probeDefaults`, `identityEnvironment.guestDefaults`, `identityEnvironment.localPresenceOnly`, `identityEnvironment.requiresTerminal` | Give non-secret probe or guest defaults where needed. Use `localPresenceOnly` with `loginFiles.ready` when file presence is your check. If only the quota reply proves sign-in, use `loginFiles: {}`, leave `localPresenceOnly` off, and raise `ProbeError("not signed in")` from the quota reader when indicated. `identityEnvironment` is optional unless the client needs isolation settings or terminal sign-in. |
| `accountSettings`, `allowRules`, `foundry.deploymentPrefix`, `foundry.aliases`, `foundry.preferredToken` | Supply profile settings or permission rules only if the skill’s profile reader uses them. A Foundry recipe needs the deployment prefix and alias list and can prefer a token from a deployment name. |
| `overseerNameArgs.arguments`, `overseerNameArgs.onResume`, `memberResume.directory`, `memberResume.argumentPrefix` | For session naming, use an argument template such as `["--name", "{name}"]` and specify if it applies on resume. For a client that takes a caller-supplied run ID, give both the session directory and exact argument prefix, as Copilot does. |
| `plugin.defaultConfigDir`, `plugin.installedRoot`, `plugin.manifestPath`, `plugin.rootEnv`, `plugin.listingEnv` | Give the default profile and any listing environment when needed. Use the cache path relative to the profile for standard installed-copy discovery, or `installed_manifests` in `plan.py` for a different layout. Set the manifest path relative to the plugin root when it differs from `plugin.json`. Declare the root variable the client exports and use it in the hook. The generator checks that the variable used to reach `hooks/` matches `plugin.rootEnv`. Legion uses it to detect a stale loaded copy. |
| `plugin.marketplaceListing.collectionField`, `plugin.marketplaceListing.rootField`, `plugin.listing.collectionField`, `plugin.listing.marketplaceField` | Point to nested arrays where present, such as `workspace.extensions`. Name the source root where reported and the marketplace column if the plugin ID and marketplace come back separately. |
| `hooks.rulesFile`, `hooks.importPrefix`, `hooks.threadEnv`, `hooks.threadMeta`, `hooks.turnEnd` | Give the rules filename and literal import prefix, including any trailing space. In `turnEnd`, item 1 is the top-level stdin JSON key and item 2 is its required value. Item 3, when `threadEnv` is set, is the JSON key holding the conversation ID. Set `threadMeta` separately to the MCP request key if available. |
| `install.container`, `install.sshSystems` | Start with local runs. Enable containers only after real guest checks pass. List only SSH systems with evidence. Legion also checks the existing SSH protocol roster, which a descriptor cannot extend. |

For example, `"turnEnd": ["hook_event_name", "Stop", "session_id"]` with `"threadEnv": "QUILL_THREAD_ID"` matches `{"hook_event_name": "Stop", "session_id": "room-17", "stop_hook_active": false}` when `room-17` is the lease’s conversation ID. `threadEnv` names the shell variable used to record that ID. The hook requires `stop_hook_active` to be explicitly false.

## 3. Write the instructions and client readers

Keep the flow in `SKILL.md`. Link to all five references and give readers the actual commands, paths and flags they need. Use [Claude’s skill](../plugins/legion/skills/legion-claude) as a layout example. The [skill tests](../tests/python/repository/test_skills.py) check links. Review each reference for this minimum content:

- `references/accounts.md` gives the profile path or variable, sign-in command and sign-in check.
- `references/install.md` gives prerequisites and the approved install and version-check commands for each supported system. Name any manual steps.
- `references/limits.md` gives the quota check command and explains the windows, resets and signed-out or unavailable results.
- `references/run.md` gives interactive and unattended invocations, where the report goes, and the same-account and checkout rules for any resume command.
- `references/plugins.md` gives the native marketplace and plugin list, install, update and remove commands, plus the hook approval steps if required.

In `plan.py`, read a JSON request on standard input with the staged `brief`, `report`, `worktree`, `run`, `model` and `resume` values. The last two may be `null`. Print one JSON object with `args` (the argument list without the executable), `stdin` (`"brief"` or `"none"`) and `fallback` (the report fallback path). Echo the requested ID in `session` for a resume and pass it to the client’s actual resume argument. On a fresh run, supply `session` only for a client configured to take a caller-supplied UUID. Use the [Codex plan](../plugins/legion/skills/legion-codex/plan.py) for brief input and the [Copilot plan](../plugins/legion/skills/legion-copilot/plan.py) for file input and caller-supplied IDs. Legion resolves the executable, checks the plan, and verifies the account, checkout and recorded session before resuming a run. A local interactive conversation ID can be opaque. Member resume requires a UUID.

Export `INTERACTIVE_MODES` as a tuple of allowed first arguments or aliases. An empty invocation also qualifies. `NONINTERACTIVE_MODES` is a set of exact tokens checked anywhere before `--`. For `run --print`, list `run` if every `run` is unattended, or list `--print` if it is the flag that makes an interactive `run` unattended. In the latter case include `run` in `INTERACTIVE_MODES`. Either collection may be empty. Export `PROFILE = None` when setup needs no edit. Otherwise describe the scope, filename, encoding, error hint and function that proposes replacement bytes, change messages and warnings. Add `overseer_session`, `reported_session_id`, `marketplace_ref`, `installed_manifests` or `FOUNDRY` where needed. See the [Claude plan](../plugins/legion/skills/legion-claude/plan.py) and [fixture plan](../tests/fixtures/tools/legion-fixture/plan.py).

In `limits.py`, define `CONFIG_ENV` to match the descriptor’s profile variable. List any extra probe identity prefixes in `PROBE_IDENTITY_PREFIXES` so Legion clears inherited values. Define `LABEL`, `TITLE` and `ICON` for display. Use `BAR_WINDOWS` for the three columns (short window, week, month), with a tuple of accepted names or `None` for each. `BAR_SCOPES` maps limit IDs to allowed windows or `None` for all windows. Use `{}` if the bars only need rows without a limit ID.

Import `LimitRow`, `Measurement` and `ProbeError` from `legion.services.limits.limit_probes` and `Stdio` from `legion.services.limits.limit_probes._stdio`. Set `ARGUMENTS` to the probe arguments and `FRAMED` to `True` for `Content-Length` frames or `False` for newline-delimited JSON. From `read_pipe(pipe: Stdio)`, return `Measurement(rows, observed_at, blocks)`. Use the observation time in Unix seconds. `blocks` maps `None` for an account-wide block or a model ID for a scoped block to its reset `datetime`. Use `{}` when no block with a known reset was observed. Pass verified identity separately as `identity=` when available. Legion owns deadlines, cleanup and admission. Report unknown measurements as unknown.

For a command that prints one JSON object and exits, use `ARGUMENTS = ("usage", "--json")` and `FRAMED = False`. In `read_pipe`, call `pipe.receive()` once without sending a request, then convert the fields into rows. The client must end the JSON object with a newline. See [the fixture reader](../tests/fixtures/tools/legion-fixture/limits.py). [Claude](../plugins/legion/skills/legion-claude/limits.py) shows `probe_command` for a custom command. Add `local_provider` for a recognized local provider and `check_login_stdio` or `probe_guest` for supported worker checks.

Read client-specific quota or model failures with `stderr_hit` or `unavailable_model`. Use `Hit` from `legion.core._limit_hit` for quota blocks. For streamed results, point `OUTPUT_STREAM` at a skill file that implements `OutputStream`, as in [Claude’s stream reader](../plugins/legion/skills/legion-claude/stream.py). Test timeout, malformed output, expired resets and failures scoped to one model.

Skill Python is included in the repository gate’s Ruff lint and format checks and Pyright type check. Legion runs the plan script with Python isolation, so keep its command-line entry point independent of sibling imports and `PYTHONPATH`.

## 4. Wire up native discovery and placement

Put the native hook JSON template in the skill’s `hooks/` directory. Use a unique lowercase filename beginning with a letter and containing only letters, digits and hyphens before `.json`. Generation copies it into [the plugin’s hook directory](../plugins/legion/hooks). Use the exact event names and entry structure the client supports. Legion has no list of allowed names for templates. Claude and Codex use `SessionStart` and `Stop`, and Copilot uses `sessionStart` and `agentStop`.

Run `session_start.py` offline from the installed plugin root. Use `--format text` for plain text or `--format context-json` if the client needs an `additionalContext` JSON object. The stop entry passes the event on stdin to `legion _turn-end` and reads its JSON decision. Use `{}` to let the turn end if the command fails. Here is a minimal POSIX example for a client with Claude-style hook entries and `plugin.rootEnv` set to `QUILL_PLUGIN_ROOT`:

```json
{
  "hooks": {
    "SessionStart": [{
      "hooks": [{
        "type": "command",
        "command": "uv run --no-project --no-python-downloads --offline --quiet --python \">=3.12\" \"${QUILL_PLUGIN_ROOT}/hooks/session_start.py\" --format text"
      }]
    }],
    "Stop": [{
      "hooks": [{"type": "command", "command": "legion _turn-end || echo '{}'", "timeout": 5}]
    }]
  }
}
```

Use `test_hook_commands_use_the_required_root_and_format` in [test_manifests.py](../tests/python/repository/test_manifests.py) as the model for asserting native command strings and root-variable expansion syntax. Use `test_conversation` and `test_lease_uses_the_skill_environment` in [test_adding_cli.py](../tests/python/legion/test_adding_cli.py) for accepted and rejected turn-end identity. Test actual root expansion in the real client. Test which rules file wins when one imports the other and refusal when both import each other.

For a shipped skill, adapt `test_discovery` in `test_adding_cli.py`. Load its entry from the generated catalog and start with an empty temporary profile. At `_plugins.run_command`, check the native commands and replay the new listing function’s reply. Fake install by copying the plugin to the client’s actual cache layout inside that profile, including its expected manifest and version. Assert install, repeat skip and update. For refusal cases, change the native replies or cache to supply malformed or ambiguous listings, wrong marketplace origin or a linked root, and assert the error from `_plugins.registered_copy`.

Use the native artifacts the client expects. See the [Claude marketplace](../.claude-plugin/marketplace.json), [Codex marketplace](../.agents/plugins/marketplace.json) and the [Claude](../plugins/legion/.claude-plugin/plugin.json), [Codex](../plugins/legion/.codex-plugin/plugin.json) and [Copilot](../plugins/legion/plugin.json) plugin manifests.

For proven container support, add a `Dockerfile` in the skill, using the [existing tool image](../plugins/legion/skills/legion-claude/Dockerfile) as a model for installing and recording the executable and version. Verify the [shared guest image](../plugins/legion/containment/Dockerfile) with the dedicated account, version and member UID checks. The local fixture has no tool image and stays local. Check the [placement rules](reference.md#member-placement) before claiming SSH or container support.

## 5. Generate, package and test

Add the shipped CLI to the [reference Skills table](reference.md#skills) before running the gate. Update the affected [CLI guides](reference.md#prerequisites-and-cli-guides) and skill references. Add the client to the “Register accounts for” bullet in [AI.md’s Capabilities](../AI.md#capabilities) and the opening sentence of [DESIGN.md’s The idea](../DESIGN.md#the-idea). For supported hooks, update the event list in [AI.md’s Configuration and guarantees](../AI.md#configuration-and-guarantees) and [DESIGN.md’s Turn-end hook](../DESIGN.md#turn-end-hook), and the output format in [Session-start hook](../DESIGN.md#session-start-hook). Update the container or SSH sections only for placements your client supports, along with the placement guidance and any affected container files. See [AGENTS.md](../AGENTS.md#rules).

Write a generation round-trip test for your shipped skill using `test_fixture_generation_round_trip` as a model. In a temporary repository copy, move the new skill out, run the generator and save the baseline bytes. Restore the skill, generate twice, check the new catalog entry and verify identical output on the second run. Within the plugin, expect changes to the skill, `tools.json` and its generated hook. Schemas change only if you also add an enumerated value to a schema model. Remove the skill in the copy, check that `--check` fails, then regenerate and verify the baseline bytes and removal of its hook. Use `CliRunner` with the generator pointed at the temporary plugin, or give the copy its own `UV_PROJECT_ENVIRONMENT` if you run uv there.

Run the [generator](../tools/generate.py), check freshness, then run the [repository gate](../AGENTS.md#tests). Run `pytest -m integration` on the process test files you touched. For example, use `test_hook_commands.py` for hook commands, `test_turn_end_hook.py` for stop handling and `test_dispatch_plans.py` for launch plans. Supply the absolute path to `pwsh` in `LEGION_TEST_PWSH` to include the PowerShell 7 cases.

```sh
uv run --project plugins/legion python tools/generate.py
uv run --project plugins/legion python tools/generate.py --check
uv run --no-project python tools/check.py
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -m integration tests/python/legion/test_hook_commands.py tests/python/legion/test_turn_end_hook.py tests/python/legion/test_dispatch_plans.py
```

Run the fixture rehearsal and the [wheel smoke test](../tests/python/test_wheel.py) directly. Expect zero `XFAIL` or `XPASS` entries in the rehearsal summary. The limits legend test checks for Sample Studio anywhere in the legend, since catalog order can change. Keep fixture skills out of the shipped catalog and wheel.

```sh
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -rxX tests/python/legion/test_adding_cli.py
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -m wheel tests/python/test_wheel.py
```

For real clients only, add cases to the [installed-client suite](../tests/integration/run.py) and its [CI matrix](../.github/workflows/integration.yml) for each supported system. Exercise the native marketplace and plugin lifecycle, skill and hook discovery, root expansion and supported run paths with the real executable.
