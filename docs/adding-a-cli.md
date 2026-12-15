# Adding a CLI

Keep CLI specifics in that CLI’s own skill. Legion’s core stays tool-neutral and applies the same checks wherever capabilities match. Legion must stay installable through each tool’s own default marketplace and plugin protocol.

## 1. Collect examples from the client

Record the client version and operating system. Capture the exact arguments, environment variable names, exit codes and output shapes for installation, sign-in, version checks, interactive and unattended runs, fresh and resumed sessions, and account limits. Capture native marketplace and plugin listings, install and update results, startup and stop events, and the rules-file import syntax. Use sample data and strip secrets and personal data before saving anything.

Add `tests/python/legion/test_<id>.py` before writing the skill. Copy the relevant cases from [the Sample Studio tests](../tests/python/legion/test_adding_cli.py), exercise Legion’s entry points with fake replies, and check the expected arguments, results and refusals. Cover missing or malformed evidence as well as success, unsupported placements, and a repeat install that skips work. Use the rehearsal command below with your test file first and verify it fails on the missing behavior.

Keep sanitized event and listing payloads in `tests/fixtures/tools/legion-<id>/formats.json` with a `README.md` explaining the replies. The [Sample Studio fixture](../tests/fixtures/tools/legion-fixture) also contains a test-only skill with `tool.json`, `SKILL.md`, `plan.py`, `limits.py` and a hook template. Use that layout if a test needs to stage a skill. Extend [fake_cli.py](../tests/python/legion/fake_cli.py) with your client’s native marketplace and plugin replies, using `sample_listing` as the model for nested JSON. Use [limits_fake_cli.py](../tests/python/legion/limits_fake_cli.py) when a test needs a fake quota process.

## 2. Add the skill and its descriptor

Create `plugins/legion/skills/legion-<id>/`. Use a unique lowercase ID beginning with a letter and containing only letters, digits and hyphens. Match the folder, the ID in `tool.json`, and the `name: legion-<id>` front matter in `SKILL.md`. Give the skill a `description` that explains when to use it. The generator rejects duplicate tool IDs and IDs shared with [helper recipes](../plugins/legion/helpers.json). [The manifest tests](../tests/python/repository/test_manifests.py) check the front matter. Compare `command` and `configEnv` yourself against the [catalog](../plugins/legion/tools.json). Both should be distinct across clients even when case is ignored. The generator checks their syntax. Platform prerequisites refer to helper IDs.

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
| `identityEnvironment.probeDefaults`, `identityEnvironment.guestDefaults`, `identityEnvironment.localPresenceOnly`, `identityEnvironment.requiresTerminal` | Give non-secret probe or guest defaults where needed. Opt into file-presence checks for local accounts only when supported by evidence. Require a terminal when sign-in depends on one. |
| `accountSettings`, `allowRules`, `foundry.deploymentPrefix`, `foundry.aliases`, `foundry.preferredToken` | Supply profile settings or permission rules only if the skill’s profile reader uses them. A Foundry recipe needs the deployment prefix and alias list and can prefer a token from a deployment name. |
| `overseerNameArgs.arguments`, `overseerNameArgs.onResume`, `memberResume.directory`, `memberResume.argumentPrefix` | For session naming, use an argument template such as `["--name", "{name}"]` and specify if it applies on resume. For a client that takes a caller-supplied run ID, give both the session directory and exact argument prefix, as Copilot does. |
| `plugin.defaultConfigDir`, `plugin.installedRoot`, `plugin.manifestPath`, `plugin.rootEnv`, `plugin.listingEnv` | Give the default profile and any listing environment when needed. Use the cache path relative to the profile for standard installed-copy discovery. For a client without that cache, use `installed_manifests` in `plan.py` to locate the native copy. Set the manifest path relative to the plugin root when it differs from `plugin.json`. Set the root variable when the client exports one, use that variable in the hook command, and let Legion use it to detect a stale loaded copy. The fixture uses `extensions`, `metadata/extension.json` and `SAMPLE_EXTENSION_ROOT`. |
| `plugin.marketplaceListing.collectionField`, `plugin.marketplaceListing.rootField`, `plugin.listing.collectionField`, `plugin.listing.marketplaceField` | Point to nested arrays where present, such as `workspace.extensions`. Name the source root where reported and the marketplace column if the plugin ID and marketplace come back separately. |
| `hooks.rulesFile`, `hooks.importPrefix`, `hooks.threadEnv`, `hooks.threadMeta`, `hooks.turnEnd` | Give the rules filename and literal import prefix, including trailing space where required. The stop rule matches a top-level field in the hook’s stdin JSON against the second item, such as `["hook_event_name", "Stop"]`. The payload also needs `stop_hook_active: false`. For an environment-variable conversation ID, set `hooks.threadEnv` and use the payload’s conversation field as the third `hooks.turnEnd` item. Set `hooks.threadMeta` separately if MCP requests carry the conversation ID. The fixture uses `STUDIO.md`, `!include ` and the payload field `room`. |
| `install.container`, `install.sshSystems` | Start with local runs. Enable containers only after real guest checks pass. List only SSH systems with evidence. Legion also checks the existing SSH protocol roster, which a descriptor cannot extend. |

## 3. Write the instructions and client readers

Keep the flow in `SKILL.md` and put commands, paths and flags in these five references for a shipped CLI. Use [Claude’s skill and references](../plugins/legion/skills/legion-claude) as a layout example. The generator requires `SKILL.md`. [The skill tests](../tests/python/repository/test_skills.py) check local Markdown links and selected instructions for the existing clients. Review all five references for usable instructions because there is no general content or standalone presence check for them.

- `references/accounts.md` covers isolated profiles, sign-in and what counts as signed in.
- `references/install.md` covers supported systems, prerequisites, version checks and approved installation.
- `references/limits.md` covers what can be measured and how to read quota, reset and unavailable results.
- `references/run.md` covers interactive and unattended runs, reports and the conditions for resuming a session.
- `references/plugins.md` covers the native marketplace, plugin management and hook trust.

In `plan.py`, read a JSON request on standard input with the staged `brief`, `report`, `worktree`, `run`, `model` and `resume` values. The last two may be `null`. Print one JSON object with `args` (the argument list without the executable), `stdin` (`"brief"` or `"none"`) and `fallback` (the report fallback path). Echo the requested ID in `session` for a resume and pass it to the client’s actual resume argument. On a fresh run, supply `session` only for a client configured to take a caller-supplied UUID. Use the [Codex plan](../plugins/legion/skills/legion-codex/plan.py) for brief input and the [Copilot plan](../plugins/legion/skills/legion-copilot/plan.py) for file input and caller-supplied IDs. Legion resolves the executable, checks the plan, and verifies the account, checkout and recorded session before resuming a run. A local interactive conversation ID can be opaque. Member resume requires a UUID.

Export `INTERACTIVE_MODES` as a tuple of explicit interactive modes or aliases, and `NONINTERACTIVE_MODES` as a set of modes or flags that prevent an interactive launch record. Either may be empty (`()` and `set()`). A bare invocation is eligible unless a noninteractive option applies. Export `PROFILE = None` when setup needs no edit. Otherwise describe the scope, filename, encoding, error hint and function that proposes replacement bytes, change messages and warnings. Add `overseer_session`, `reported_session_id`, `marketplace_ref`, `installed_manifests` or `FOUNDRY` where the client needs them. See the [Claude plan](../plugins/legion/skills/legion-claude/plan.py) and [fixture plan](../tests/fixtures/tools/legion-fixture/plan.py).

In `limits.py`, define `CONFIG_ENV` to match the descriptor’s profile variable. If a probe uses additional identity variable prefixes, list them in `PROBE_IDENTITY_PREFIXES` so Legion clears inherited values. Define `LABEL`, `TITLE` and `ICON` for display. Use `BAR_WINDOWS` for the three columns (short window, week, month), with a tuple of accepted names or `None` for each. `BAR_SCOPES` maps limit IDs to allowed windows or `None` for all windows.

Import `LimitRow` and `Measurement` from `legion.services.limits.limit_probes` and `Stdio` from `legion.services.limits.limit_probes._stdio`. These are the supported paths for skill code. Set `ARGUMENTS` to the probe arguments and `FRAMED` to `True` for `Content-Length` frames or `False` for newline-delimited JSON. Implement `read_pipe(pipe: Stdio) -> Measurement`. Return rows, an observation timestamp and any proven resets or identity. Legion owns deadlines, process cleanup and admission. Report unknown measurements as unknown.

For a command that prints one JSON object and exits, use `ARGUMENTS = ("usage", "--json")` and `FRAMED = False`. In `read_pipe`, call `pipe.receive()` once without sending a request, then convert the fields into rows. The client must end the JSON object with a newline. See [the fixture reader](../tests/fixtures/tools/legion-fixture/limits.py). [Claude](../plugins/legion/skills/legion-claude/limits.py) shows `probe_command` for a custom command. Add `local_provider` for a recognized local provider and `check_login_stdio` or `probe_guest` for supported worker checks.

Read client-specific quota or model failures with `stderr_hit` or `unavailable_model`. Use `Hit` from `legion.core._limit_hit` for quota blocks. For streamed results, point `OUTPUT_STREAM` at a skill file that implements `OutputStream`, as in [Claude’s stream reader](../plugins/legion/skills/legion-claude/stream.py). Test timeout, malformed output, expired resets and failures scoped to one model.

Skill Python is included in the repository gate’s Ruff lint and format checks and Pyright type check. Legion runs the plan script with Python isolation, so keep its command-line entry point independent of sibling imports and `PYTHONPATH`.

## 4. Wire up native discovery and placement

Put the native hook JSON template in the skill’s `hooks/` directory. Use a unique lowercase filename beginning with a letter and containing only letters, digits and hyphens before `.json`. Generation copies the file by basename into [the plugin’s hook directory](../plugins/legion/hooks) and leaves event validation to client tests. Run `session_start.py` offline from the installed plugin root. Use `--format text` when the hook consumes plain text (Claude and Codex) or `--format context-json` when it consumes an `additionalContext` JSON object (Copilot). The stop hook calls `legion _turn-end` and consumes its JSON decision.

Use `test_hook_commands_use_the_required_root_and_format` in [test_manifests.py](../tests/python/repository/test_manifests.py) as the model for asserting native command strings and root-variable expansion syntax. Use `test_conversation` and `test_lease_uses_the_skill_environment` in [test_adding_cli.py](../tests/python/legion/test_adding_cli.py) for accepted and rejected turn-end identity. Test actual root expansion in the real client. Test which rules file wins when one imports the other and refusal when both import each other.

Check discovery from a clean profile with the client’s default marketplace and plugin commands. Use the native artifact locations the client expects and review any additional packaging format separately. Check that ambiguous listings, linked roots and a wrong marketplace origin are refused. See the [Claude marketplace](../.claude-plugin/marketplace.json), [Codex marketplace](../.agents/plugins/marketplace.json) and the [Claude](../plugins/legion/.claude-plugin/plugin.json), [Codex](../plugins/legion/.codex-plugin/plugin.json) and [Copilot](../plugins/legion/plugin.json) plugin manifests.

For proven container support, add a `Dockerfile` in the skill, using the [existing tool image](../plugins/legion/skills/legion-claude/Dockerfile) as a model for installing and recording the executable and version. Verify the [shared guest image](../plugins/legion/containment/Dockerfile) with the dedicated account, version and member UID checks. The local fixture has no tool image and stays local. Check the [placement rules](reference.md#member-placement) before claiming SSH or container support.

## 5. Generate, package and test

From the repository root, set an absolute `UV_PROJECT_ENVIRONMENT` outside the plugin tree. This keeps the environment’s activation scripts out of the shipped plugin.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.legion/temp/python/env'
```

```sh
export UV_PROJECT_ENVIRONMENT="$PWD/.legion/temp/python/env"
```

Run the [generator](../tools/generate.py), check freshness, then run the [repository gate](../AGENTS.md#tests).

```sh
uv run --project plugins/legion python tools/generate.py
uv run --project plugins/legion python tools/generate.py --check
uv run --no-project python tools/check.py
```

Run the [fixture rehearsal](../tests/python/legion/test_adding_cli.py) and the [wheel smoke test](../tests/python/test_wheel.py) directly. The gate excludes the wheel’s integration marker. The `-rxX` summary should show zero `XFAIL` or `XPASS` entries for the rehearsal.

```sh
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -rxX tests/python/legion/test_adding_cli.py
uv run --project plugins/legion --frozen --extra mcp --group dev pytest -m wheel tests/python/test_wheel.py
```

Use `test_fixture_generation_round_trip` as a model for your own skill. In a temporary repository copy with its own `UV_PROJECT_ENVIRONMENT`, generate without the new skill and save the baseline bytes. Add your skill, generate twice and verify identical output. Inside the plugin, only your skill, `tools.json`, any generated schemas and your generated hook should change. Remove your skill in the copy, regenerate and verify the baseline bytes and removal of your hook. Keep test fixtures out of the shipped catalog and wheel. The wheel test reads the shipped catalog and checks the installed wheel after removing its staged source.

Add the CLI to the [reference Skills table](reference.md#skills) and update the affected [CLI guides](reference.md#prerequisites-and-cli-guides), [AI contract](../AI.md), [design](../DESIGN.md), and skill references in the same change. For container support, keep the skill `Dockerfile`, [shared container files](../plugins/legion/containment) and [placement guidance](reference.md#member-placement) in sync with the behavior. See the docs-in-sync rule in [AGENTS.md](../AGENTS.md#rules).

Fakes prove wiring only. Add real-client proof to [the installed-client suite](../tests/integration/run.py) and its [runner matrix](../.github/workflows/integration.yml) for the operating systems you claim. Exercise the native marketplace and plugin lifecycle, skill and hook discovery, and the supported run paths with the real executable.
