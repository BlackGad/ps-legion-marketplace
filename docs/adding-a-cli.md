# Adding a CLI

Keep CLI specifics in that CLI’s own skill. Legion’s core stays tool-neutral and applies the same checks wherever capabilities match. Legion must stay installable through each tool’s own default marketplace and plugin protocol.

## 1. Collect examples from the client

Record the client version and operating system. Capture the exact arguments, environment variable names, exit codes and output shapes for installation, sign-in, version checks, interactive and unattended runs, fresh and resumed sessions, and account limits. Capture native marketplace and plugin listings, install and update results, startup and stop events, and the rules-file import syntax. Use sample data and strip secrets and personal data before saving anything.

Add failing tests with those samples before writing the skill. Cover missing or malformed login, version, quota, session and plugin evidence as well as success. Check that unsupported placements are refused and a repeat install skips work. Use the [Sample Studio fixture](../tests/fixtures/tools/legion-fixture) and [its tests](../tests/python/legion/test_adding_cli.py) for examples of a distinct executable, opaque conversation ID, nested listings and different event names. Preserve the existing clients’ [launch plans](../tests/python/legion/test_dispatch_plans.py) and [session instructions](../tests/python/legion/test_pack.py) unless a documented behavior change calls for new output.

## 2. Add the skill and its descriptor

Create `plugins/legion/skills/legion-<id>/`. Use a unique lowercase ID beginning with a letter and containing only letters, digits and hyphens. Match the folder, the ID in `tool.json`, and the `name: legion-<id>` front matter in `SKILL.md`. Give the skill a `description` that explains when to use it. Check the [generated tools catalog](../plugins/legion/tools.json) and [helper recipes](../plugins/legion/helpers.json) for collisions. Platform prerequisites refer to helper IDs.

Use the [descriptor schema](../plugins/legion/schemas/tool.schema.json) and compare the [Claude](../plugins/legion/skills/legion-claude/tool.json), [Codex](../plugins/legion/skills/legion-codex/tool.json), [Copilot](../plugins/legion/skills/legion-copilot/tool.json) and [fixture](../tests/fixtures/tools/legion-fixture/tool.json) descriptors. The tables use dotted paths for fields inside an object.

| Required field | What to put there |
| --- | --- |
| `schemaVersion`, `id`, `command`, `configEnv` | Use version `1`, the short ID, a bare executable name and the client’s account-directory variable. The fixture uses `fixture`, `sample-cli` and `SAMPLE_HOME`. |
| `signinArgs`, `loginFiles` | Give sign-in arguments such as `["connect"]` and any supported login file indicators. An empty argument list starts the client directly. A link file alone does not prove sign-in. |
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
| `plugin.defaultConfigDir`, `plugin.installedRoot`, `plugin.manifestPath`, `plugin.rootEnv`, `plugin.listingEnv` | Describe the client’s default profile, relative cache and manifest paths, plugin-root variable, and any environment needed to list plugins. The fixture uses `extensions`, `metadata/extension.json` and `SAMPLE_EXTENSION_ROOT`. |
| `plugin.marketplaceListing.collectionField`, `plugin.marketplaceListing.rootField`, `plugin.listing.collectionField`, `plugin.listing.marketplaceField` | Point to nested arrays where present, such as `workspace.extensions`. Name the source root where reported and the marketplace column if the plugin ID and marketplace come back separately. |
| `hooks.rulesFile`, `hooks.importPrefix`, `hooks.threadEnv`, `hooks.threadMeta`, `hooks.turnEnd` | Give the native rules filename and literal import prefix, including trailing space where required. Declare conversation identity sources and the stop-event match. The fixture uses `STUDIO.md`, `!include ` and `["hook_event_name", "workspaceOpened", "room"]`. The last array item is optional. |
| `install.container`, `install.sshSystems` | Start with local runs. Enable containers only after real guest checks pass. List only SSH systems with evidence. Legion also checks the existing SSH protocol roster, which a descriptor cannot extend. |

## 3. Write the instructions and client readers

Keep the flow in `SKILL.md`. Put commands, paths and flags in the skill’s references. Use [Claude’s skill and references](../plugins/legion/skills/legion-claude) as a layout example.

- `references/accounts.md` covers isolated profiles, sign-in and what counts as signed in.
- `references/install.md` covers supported systems, prerequisites, version checks and approved installation.
- `references/limits.md` covers what can be measured and how to read quota, reset and unavailable results.
- `references/run.md` covers interactive and unattended runs, reports and the conditions for resuming a session.
- `references/plugins.md` covers the native marketplace, plugin management and hook trust.

In `plan.py`, read a JSON request on standard input with the staged `brief`, `report`, `worktree`, `run`, `model` and `resume` values. The last two may be `null`. Print one JSON object with `args` (the argument list without the executable), `stdin` (`"brief"` or `"none"`) and `fallback` (the report fallback path). Echo the requested ID in `session` for a resume and pass it to the client’s actual resume argument. On a fresh run, supply `session` only for a client configured to take a caller-supplied UUID. Use the [Codex plan](../plugins/legion/skills/legion-codex/plan.py) for brief input and the [Copilot plan](../plugins/legion/skills/legion-copilot/plan.py) for file input and caller-supplied IDs. Legion resolves the executable, checks the plan, and verifies the account, checkout and recorded session before resuming a run. A local interactive conversation ID can be opaque. Member resume requires a UUID.

Export `INTERACTIVE_MODES`, `NONINTERACTIVE_MODES` and `PROFILE` in the plan module. Use `PROFILE = None` when setup needs no edit. Otherwise describe the scope, filename, encoding, error hint and the function that proposes edits. That function returns replacement bytes or `None`, change messages and warnings. Legion previews and writes the changes. Add `overseer_session`, `reported_session_id`, `marketplace_ref`, `installed_manifests` or `FOUNDRY` only where the client needs the matching behavior. Compare the [Claude plan](../plugins/legion/skills/legion-claude/plan.py) and [fixture plan](../tests/fixtures/tools/legion-fixture/plan.py) for profile, launch, discovery and provider examples.

In `limits.py`, define `LABEL`, `TITLE`, `ICON`, `BAR_WINDOWS` and `BAR_SCOPES` for status and limit displays. Supply `ARGUMENTS`, `FRAMED` and `read_pipe` for the probe. Read the client’s protocol through the provided pipe and return a `Measurement` with the rows and any proven identity. [Codex](../plugins/legion/skills/legion-codex/limits.py) uses unframed stdio, [Copilot](../plugins/legion/skills/legion-copilot/limits.py) uses framed stdio, and [Claude](../plugins/legion/skills/legion-claude/limits.py) builds a helper command with `probe_command`. Add `check_login_stdio` or `probe_guest` for verified worker sign-in or guest probing where the placement needs them. Use `stderr_hit`, `unavailable_model` or an `OUTPUT_STREAM` reader for client-specific failure evidence. Check timeout, malformed output, expired resets and failures scoped to one model. Report unknown measurements as unknown. Legion owns deadlines, process cleanup and admission decisions.

## 4. Wire up native discovery and placement

Put the native hook JSON template in the skill’s `hooks/` directory. Use a unique lowercase filename beginning with a letter and containing only letters, digits and hyphens before `.json`. Generation copies it by basename into [the plugin’s hook directory](../plugins/legion/hooks). Use the client’s native event and command syntax to run `session_start.py` offline from the installed plugin root. Match the real output format and test root expansion and turn-end identity. Test which rules file wins when one imports the other, and refusal when both import each other. Compare the [Claude template](../plugins/legion/skills/legion-claude/hooks/hooks.json), [Copilot template](../plugins/legion/skills/legion-copilot/hooks/copilot-hooks.json) and [fixture template](../tests/fixtures/tools/legion-fixture/hooks/sample-hooks.json).

Check discovery from a clean profile with the client’s default marketplace and plugin commands. Use the native artifact locations the client expects and review any additional packaging format separately. Check that ambiguous listings, linked roots and a wrong marketplace origin are refused. See the [Claude marketplace](../.claude-plugin/marketplace.json), [Codex marketplace](../.agents/plugins/marketplace.json) and the [Claude](../plugins/legion/.claude-plugin/plugin.json), [Codex](../plugins/legion/.codex-plugin/plugin.json) and [Copilot](../plugins/legion/plugin.json) plugin manifests.

For proven container support, add a `Dockerfile` in the skill, using the [existing tool image](../plugins/legion/skills/legion-claude/Dockerfile) as a model for installing and recording the executable and version. Verify the [shared guest image](../plugins/legion/containment/Dockerfile) with the dedicated account, version and member UID checks. The local fixture has no tool image and stays local. Check the [placement rules](reference.md#member-placement) before claiming SSH or container support.

## 5. Generate, package and test

Run the [generator](../tools/generate.py) from the repository root, then check freshness.

```sh
uv run --project plugins/legion python tools/generate.py
uv run --project plugins/legion python tools/generate.py --check
```

Rehearse in a temporary plugin copy. Inside the plugin, the fixture allows changes only in its own skill, `tools.json`, generated `schemas/*.schema.json` and its generated hook. Generate twice and compare bytes. Remove the added skill from the copy, regenerate, and verify that its hook disappears and the original plugin bytes return. Keep the fixture out of the shipped catalog and wheel.

Review the diff and run the [repository checks](../AGENTS.md#tests), including the [generation tests](../tests/python/legion/test_tools_index.py) and the [wheel smoke test](../tests/python/test_wheel.py). For a real new CLI, update the wheel expectations and check the generated catalog, skill files, hooks and any tool image from an installed wheel after removing the staged source tree. The fourth-tool rehearsal should report zero expected failures. It covers install and repeat, sign-in, startup, instructions, launch, limits, running a task, collecting the result and resume across its test cases.

Fakes prove wiring only. Add real-client proof to [the installed-client suite](../tests/integration/run.py) and its [runner matrix](../.github/workflows/integration.yml) for the operating systems you claim. Exercise the native marketplace and plugin lifecycle, skill and hook discovery, and the supported run paths with the real executable.
