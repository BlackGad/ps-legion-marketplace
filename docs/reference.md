# Technical reference

- **Install or remove Legion** · [Requirements](#requirements) · [Install](#install) · [Bootstrap options](#installer-parameters) · [Update a running installation](#running-sessions-and-the-stop-event) · [Uninstall](#uninstall)
- **Set up an account** · [First run](#first-run) · [Choose placement](#member-placement) · [Container bases](#named-container-base) · [SSH workers](#remote-workers)
- **Operate a repository** · [Command lookup](#legion-commands) · [Modes](#modes) · [Strategy](#strategy-commands-and-tools) · [Teams](#pairing-microsoft-teams) · [Telegram](#pairing-telegram)
- **Run a member** · [Access and consent](#member-security) · [Run lifecycle](#one-run-lifecycle) · [Dispatch and collect](#member-dispatches) · [Account limits](#account-limits)
- **Find configuration and guidance** · [Files and folders](#files-and-folders) · [Knowledge](#knowledge-baseline) · [Skills](#skills)

## Requirements

- [uv](https://docs.astral.sh/uv/) on every machine. Legion runs through uv with Python 3.12.4 or newer.
- On Windows: the built-in Windows PowerShell 5.1 (or PowerShell 7) to start the bootstrap.
- On macOS and Linux: `sh`, `curl` and `tar`.
- For the Guardian, use Claude Code, Codex CLI or Copilot CLI. Antigravity CLI can join as a local member.

To run members in [local containers](#member-placement), the host also needs a working Docker engine and the Dev Container CLI.

## Install

The install one-liners are in the [README](../README.md#quick-start). The bootstrap uses the release track by default. Use `-Ref main` or `--main` to follow main. Install can skip an older enabled plugin, so run an update to refresh it. If Legion cannot read its bundled tool descriptions, use the install line it gives. The bootstrap checks the installed copy and offers to replace it even on the same release.

### Bootstrap and approve the plan

1. If uv is missing, the bootstrap offers to download it over HTTPS and verifies the published SHA-256 digest. Downloading missing Python through uv has its own approval. POSIX needs no sudo.
2. After checking prerequisites, the bootstrap prints `Preparing legion (first run can take a minute)...`. Use `-DryRun` (`--dry-run`) to report missing prerequisites without installing them or printing the notice.
3. The install plan names the marketplace source. See [plan approval and results](#first-run). Use `-Yes` for the PowerShell bootstrap or `sh -s -- --yes` for the piped POSIX bootstrap to approve the questions in advance. For a POSIX bootstrap with a directly supplied yes or no, run the script from a file so its stdin can carry the answer.
4. Open a new terminal if the approved PATH change has yet to take effect. Add the uv tool folder named in the result only if Legion is still unavailable. Update leaves PATH alone.

When install creates your first personalisation file in a terminal, it asks how local members may work after you approve the plan. **Full access** is preselected. Everything works and an agent can change all that you can. With **Limited**, agents write only in their own places, as far as their tool can keep this, and some work may fail. With advance approval or without a terminal, install reports Full access and leaves the global choice unset. Install asks only when creating personalisation. Updates skip the question. Change the choice under **Options → Local members → Access**.

### Install and update targets

Install, update and uninstall use the [selected home](#legion-commands) for the stock CLI folders (`.claude`, `.codex`, `.copilot`) and local account settings. When a tool with a plugin defines a version banner, install and update check that the stock command on PATH reports the expected CLI and meets any minimum version. On install, Legion shows version-check progress for tools with targets that need a plugin copy. If the check fails, Legion skips the stock folder and prints the reason and any install hint. Each registered account that relies on that command fails, while accounts with their own commands continue. With no eligible CLI and no failed accounts, Legion installs or refreshes the `legion` command. When install succeeds and no account is registered, it prints [first-account guidance](#first-run). A tool you already use in its stock folder appears as found and still needs a Legion account.

- **Install** skips completed steps and preserves hook approval. It can create missing account folders.
- **Update** refreshes installed copies, including disabled ones, and installs missing copies across accounts and outlanders. With no changes it prints `Legion is already up to date.`
- **Missing command** — install offers to install a missing CLI for a registered local plugin account. A broken custom command needs repair. Update reports missing commands, and uninstall skips their folders.
- **Install and uninstall results** — completed steps show `skip: <what> (already done)`, an empty plan prints `Nothing to do`, and a failed target shows `failed: <reason>` while others continue. Dry runs show the plan and end with `Nothing changed (dry run).` Install names any known failure in the plan and its dry run exits 1 when it finds one.

Each CLI skill with a plugin supplies the listing and installed manifest formats. Legion checks the marketplace source and the installed copies before reusing them. The default release source refuses an unverified marketplace. With a selected checkout, explicit repository or main ref, Legion can replace an unverified registration after approval. A malformed listing, a linked root or ambiguous copies can stop the affected target.

Approval plans, questions and results appear on standard output. Automatic finish plans and their diagnostics appear on standard error. Progress, warnings and lines beginning with `Error:` appear on standard error. Foreground install shows uv progress as it happens, with private details hidden. An install that applies changes gives any PATH and CLI guidance before `Install completed.` If command replacement is scheduled, the result names the handover log.

### Legion service

Install and update start the Legion service and set it to start at login where available. If the owner command lacks the service or its libraries, install and update replace it even at the same version. A Mac without a desktop login or a Linux host without a systemd user session reports login start as unavailable. Legion prints one skip line and skips registration while login start is unavailable. If registration fails after the availability check, Legion prints the command to try later, including `--home` for a custom home. If only registration is needed, approving it leaves your Legion sessions open. Worker and container installs omit the service.

Run `legion service status` to check the service and its login entry. While the service is answering, status also shows `Post: available` or `Post: unavailable`. `legion service stop` stops it until login or until you run `legion service register`. Registration exits 11 when login start is unavailable and 2 for other registration failures. `legion service unregister` also removes the login entry. The next install or update registers it again where login start is available. If you start a copy by hand while a login entry exists, stop that copy in its terminal. A local program can connect to Post with its own key and find the service address in `<home>/.legion/service/address.json`. If it cannot connect, it reads the file again. [Program setup and HTTP calls](design/post.md#an-own-program)

In Channels, enter a name and fill in the fields for the channel you chose. Select Connect to pair a skill channel or to make a key for your own program. To write that program, run `legion redoc`: it explains the key, the calls and a first example. Legion makes the ID and shows it below the name on the channel's page. [Connect a channel](design/visual-identity.md#connecting-a-channel)

For a channel supplied by an installed Post skill, the service starts the skill's program when the channel connects. If the skill needs Python packages and its environment is missing, a new pairing shows a scrollable package list and asks before installing those packages and what they need. Connected channels prepare missing environments automatically as they start. The package source comes from uv's settings. [Channel program contract](design/skill-programs.md)

If a skill channel loses its entry in the safe, open **Options** on its channel page and enter the required hidden values. The page names the next field it needs. Legion checks the values with the provider when all required fields are filled. [Channel options](design/post.md#changing-a-skill-channels-options)

### Running sessions and the stop event

1. Save your work, close Legion, and run `legion update` from a separate terminal. Windows refuses updates from a registered session. Uninstall and purge first reconcile dispatches and refuse while any are active. Their plans show the session stop step. Only an approved removal waits for sessions. Update and uninstall wait for the dispatch admission lock before raising the stop event.
2. Review the plan for each active dispatch, account and start time. Update shows progress before planning, slow checks and changes. A dry run shows checks and the plan. Tool commands default to three minutes. If a step times out, the result names what could not finish. Earlier steps may have succeeded. Retry `legion update`.
3. On Windows, check the reported replacement or removal log at `<home>/.legion/temp/uv-tool.log` before restarting. For a failed update, the log and Status show the same line with the reason, whether the Legion command works, and the command to run next. Legion hides paths, URLs and credentials from the reason. If files were in use, the line tells you to close open Legion sessions and any Claude, Codex or Copilot windows using Legion before retrying.
4. Legion stops the service before replacing the command and tries to start it again where login start is available, even if replacement fails and the restored command works. The Windows update log shows service login guidance after uv succeeds. If Legion cannot confirm the stop, it keeps the installed command. When the update ends with a relaunch reminder, relaunch open Legion sessions. Run `legion` in the repository to load updated skills. A knowledge hub repair alone needs no relaunch. If the wiki list is damaged, update points you to Status. Choose Repair there when offered to back up and replace the list. Resume or rerun stopped work from the handoff. Bootstrap commands for update and removal are under [installer parameters](#installer-parameters).

#### What the stop event waits for

- MCP servers and `legion run` wrappers register PIDs in `<home>/.legion/run/` and check the stop file about once a second. Update and uninstall signal sessions in that home, exempt the caller and its ancestors, and wait up to 30 seconds.
- An approved update also waits for starting and running dispatches with recorded runner identities. After the wait it records `stopped` with reason `force-stopped by legion update` before attempting to end surviving runner trees with matching PID and creation time, including unregistered runners.
- Unsettled worktrees stay reserved until `legion mcp dispatch -p action collect -p id <id>` clears them. If other registered sessions remain, Legion clears the stop file and stops before replacing the command. An interrupted stop file expires after ten minutes. The Windows helper waits up to 60 seconds for the executable to be released.

### Installer parameters

The Windows and POSIX bootstraps select `legion install`, `legion update` or `legion uninstall`. On macOS and Linux, put options after `sh -s --`.

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh -s -- --update --yes
```

| Shell option | Windows parameter | Legion command or option |
| --- | --- | --- |
| Default | Default | `legion install` |
| `--main` | `-Ref main` | Use the main archive and pass `--ref main` to install or update |
| `--update` | `-Update` | `legion update` |
| `--uninstall` | `-Uninstall` | `legion uninstall` |
| `--purge` | `-Purge` | `legion uninstall --purge` |
| `--source <source>` | `-Source <source>` | Select a marketplace repository or checkout for install or update |
| `--dry-run` | `-DryRun` | `--dry-run` |
| `--yes`, `-y` | `-Yes` | `--yes` |

For options, use the script-block form in Windows PowerShell.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Update -DryRun
```

If the command is unavailable, use the PowerShell bootstrap to update, uninstall or purge.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Update
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall -Purge
```

#### Select the source, track and home

- **Source.** `-Source <source>` or `--source <source>` selects a GitHub marketplace or local checkout for install and update. The default is `BlackGad/ps-legion-marketplace`. To test a checkout on Linux, run `sh /work/legion/install.sh --source /work/legion`. An explicitly selected checkout applies even at the same version. Identical contents and registrations skip.
- **Track.** `-Ref release|main` defaults to `release` (the `stable` branch). Add `-Ref main` to follow main. Select both source and ref explicitly when switching tracks.
- **Home.** `-HomeRoot <folder>` puts `~/.legion` and installer-written files under that folder. The default is your login home. The bootstrap does not read `LEGION_HOME`.

### Version checks and catalog revisions

Run `legion update --check` to compare the installed version with the published release on the `stable` branch. `--force` refreshes the result in `~/.legion/temp/update.json` and reports check failures. The check leaves the installation untouched. An update follows the registered track unless you select a different one.

A plugin update in your coding tool changes the skills. Run `legion update` to update the command, service and Post.

Install and update check the letter store before asking and again before replacing the command. If a new format needs an empty queue, finish or delete open letters and waiting messages in **legion > Inbox > Show all letters**, then run the update again. If Post cannot open the store, install the Legion version that wrote it, or stop the service and move the Post folder named in the error. Moving the folder gives up its letters. When a check detects a format change that can proceed, it lists any channels and own programs to reconnect after Post starts fresh. Stop the old keys of those skill channels at their providers. Finished letters and receipts are removed when the new Post starts.

The default release source uses the bundled `tools.json`. Other remote sources or branches (including `-Ref main`) use their remote catalog. Dry runs read it once. Local checkouts use their own catalog.

With knowledge enabled, update reports plugin accounts whose tools are absent from the selected catalog and continues checking the other targets. A preview with any failed checks exits with an error.

### Tools catalog

Legion discovers tools and their roles from the installed skills. The catalog serves plugin installation, update, checks and removal. The Options page of `legion` shows the options of every tool by role and saves the choices that differ from the default in `tool_options` in `personalisation.json`. Windows read `tool_options.overseer` when they open. Member starts read `tool_options.member`.

Under **Local members**, set **Access** to **Full access**, **Limited** or **Custom**. With Full access or Limited, the Mode row of each member tool shows this choice in grey italic and cannot be changed. With **Custom** you choose the mode of each tool, and earlier choices are back. Changes count from the next start or resume. See [Limits for members](design/safety.md) for what Limited protects.

Contributors can follow [Tools, roles and accounts](design/tools.md) to add and verify a tool skill.

- `plugins/legion/tools.json` lists the CLIs with Legion plugins (claude, codex, copilot): how to find each one, its account folder variable and its plugin and hook commands. It is generated from each tool skill's `tool.json`, never edited by hand.
- `plugins/legion/helpers.json` lists the helper programs `legion tool install --tool <id>` can install, such as Git or the Azure CLI, with their checks and download steps. Skills call it after the owner agrees; it is hidden from `legion --help`.
- `tools/generate.py` refreshes the tools index, repository tools index, editor schemas, role options schemas, bootstrap copies and native hook JSON. Edit the native hook templates in the tool skills and regenerate.
- Run `uv run --no-project python tools/flaky.py` with an authenticated GitHub CLI to find failures across the latest 100 completed runs per workflow. Use `--json` for machine-readable output. `--workflow stress.yml` reads only the stress runs and `--since <sha or YYYY-MM-DD>` counts only runs from that commit or date on; the scan says "zero failures" only when every listed run has results and none is expired or unreadable, and otherwise counts what is missing. A run that did not succeed and that no failed test explains is named, and the command ends with 1; a cancelled run is named without that exit code.

### Prerequisites and CLI guides

For a missing helper such as Git or the Azure CLI, open `legion` and ask to install it; the skill previews `legion tool install --tool <helper-id>` and adds `--yes` only after your yes. See [repository helper sources and approval policy](../plugins/legion/skills/legion-overseer/references/tools.md).

- Claude Code: [installation](../plugins/legion/skills/legion-claude/references/install.md), [accounts](../plugins/legion/skills/legion-claude/references/accounts.md), [plugins and hooks](../plugins/legion/skills/legion-claude/references/plugins.md).
- Codex CLI: [installation](../plugins/legion/skills/legion-codex/references/install.md), [accounts](../plugins/legion/skills/legion-codex/references/accounts.md), [plugins and hook trust](../plugins/legion/skills/legion-codex/references/plugins.md).
- Copilot CLI: [installation and plugin commands](../plugins/legion/skills/legion-copilot/references/install.md), [accounts](../plugins/legion/skills/legion-copilot/references/accounts.md).
- Antigravity CLI (local member only) · [installation](../plugins/legion/skills/legion-agy/references/install.md) · [account](../plugins/legion/skills/legion-agy/references/accounts.md) · [runs](../plugins/legion/skills/legion-agy/references/run.md)

### Manual CLI installation

Run these in the selected account: `legion run --account <id> -- <arguments after the tool name>` ([details](#run-an-accounts-tool-directly)). Account add normally installs Legion before sign-in. The linked tool guides cover account selection and hook approval.

#### Claude Code

```text
claude plugin marketplace add BlackGad/ps-legion-marketplace#stable
claude plugin install legion@ps-legion-marketplace
```

#### Codex CLI

```text
codex plugin marketplace add BlackGad/ps-legion-marketplace --ref stable
codex plugin add legion@ps-legion-marketplace
```

#### Copilot CLI

```text
copilot plugin marketplace add BlackGad/ps-legion-marketplace#stable
copilot plugin install legion@ps-legion-marketplace
```

Codex hooks need trust through `/hooks` in the selected account. Reinstalling preserves trust. Legion reminds you when an update changes the hook file or its script. If Codex asks for review, open `/hooks` in the affected account, inspect the Legion commands and approve them there. In the Codex app, approve them under **Settings → Hooks**, also after an update. Until then the app skips them without a message. When a session's start hook has not checked in, the Guardian tells you that letters may not wake the session. Approve the hooks and start the session again. Codex updates refresh all Git marketplaces in that account, including unrelated ones.

Opening a Copilot Guardian session turns on experimental mode for that Copilot account. This also applies to members and to sessions you open yourself with that account. Copilot may ask you to allow the Legion letter extension to launch, including after `/clear` if you allowed it only for the previous conversation. After `/clear`, Copilot can wake again after its next turn, when Legion learns the new chat ID.

After an update, close and reopen Guardian windows to load the current hooks or extension.

## Uninstall

Run `legion uninstall`, or say "Uninstall legion". Uninstall then install is an upgrade: your settings, notes and account folders stay in place. The bootstrap one-liners are in [installer parameters](#installer-parameters).

### Remove the command and plugins

1. Preview with `--dry-run`, or run uninstall and approve `Apply? [y/N]`. Use `--yes` for an approved plan. Uninstall, purge and their dry runs list active dispatches and exit 1. Let those runs finish before retrying.
2. Uninstall waits for other registered Legion sessions and their Windows launchers. It confirms that the service stopped and its login entry was removed before proceeding. If uv is missing and the home has a service folder, restore uv on PATH and retry. It then removes plugins and marketplaces through each CLI. A failed plugin target leaves the others running and gives exit 1 after the results table.
3. Uninstall removes the command on macOS and Linux or schedules removal on Windows. If the bootstrap downloads uv, its temporary copy stays available to the removal helper after exit. See [running sessions and recovery](#running-sessions-and-the-stop-event).

Settings, notes, account folders, logins, repositories, stock CLIs, uv and its PATH entry survive uninstall.

When knowledge is enabled, uninstall also removes the llm-wiki plugin and marketplace from the registered accounts and keeps the hub and its pointer. Legion manages llm-wiki only in accounts. Outlanders keep any manual wiki installs.

### Purge a home

Run `legion uninstall --purge`, or use `-Purge` (PowerShell) or `--purge` (POSIX). The bootstrap can repeat removal after the command is gone.

- After uv uninstall succeeds or the command is already absent, purge removes recorded portable-tool PATH entries and deletes `<home>/.legion`, including settings, notes, backups, account folders, Legion-made logins and the footprint index. Windows schedules deletion. Purge omits the link to the deleted log.
- If `<home>/.legion/knowledge` exists, answer the separate hub deletion question. Declining or closing input keeps it. `--yes` and `-Yes` approve only the plan.
- Outlander folders and repositories stay. Stock CLIs manage their own plugin caches, which can remain after purge.

## First run

An account lets Legion use one AI subscription that you sign in to yourself. On a fresh home, `legion` points to `legion account add`, which lists the tools and their prerequisites. Install and `legion status` also show first-account guidance. Legion shows an example when it finds a tool or can start its install recipe. Commands in this guidance include `--home` for an alternate home and preserve an explicit `--home`. Choose a tool and give the account your own label, starting with a lowercase letter and using only lowercase letters, digits and hyphens. For example, to add Codex, run

```text
legion account add codex codex-personal
```

Approve the setup, then run the command under `Next: sign in to your account`. After signing in, open a terminal in your project folder and run `legion`. Legion asks the questions it needs to help you create a Guardian, the lasting identity that leads the work for you. Run `legion status` to pick up at the next setup step. If no local account can lead a Guardian, status shows how to add one. With an eligible local account, status shows how to open Legion in the project and includes a conditional sign-in command if none of those accounts is known to be signed in. The first-run guidance ends once a Guardian exists. If you supply an unknown tool, Legion shows the list and suggests putting a recognizable tool name first. One local account with an eligible tool can run the overseer and its members. You can ask the overseer to add more accounts when you want more capacity or another provider's opinion.

### Choose the account and sign in

In the Legion menu, open **Status → + Add an account** to choose a tool and name a local account. Review and approve the add plan. Legion opens sign-in and returns you to Status. For a tool that shares one sign-in and already has an account here, the tool row opens the choices for that account. Choose **Sign in to `<account>` with another account** to open the sign-out question if the tool supports it, or to read the manual sign-out steps.

If the name cannot be used, edit it or press F2 to take the suggested name. Decline the plan to return to Status without applying it. Ctrl+C ends the current add or sign-in step and returns to Status.

From any directory, use `legion account add <tool> [<id>] [--remote <alias>] [--container <name>]`. Omit both placement flags for local, use `--container default` or `--container <name>` for a container, or use `--remote <alias>` for SSH. A local plan includes the installer command if the CLI is missing and its skill has a recipe for this system. Approve the plan to install the CLI and continue adding the account. If the system has no recipe, follow the manual installation guidance and retry. See [member placement](#member-placement).

1. Review the selected ID. For tools with dedicated profiles, adding the same tool again without an explicit ID creates another account. For SSH, Legion verifies the ID at both ends and checks the stock tool on the worker's PATH after Legion prepends its executable folder and `~/.local/bin`. Supply an existing ID to adopt a matching account.
2. Approve the plan when prompted. To apply separately, use the printed command with its ID and approval code. Adding an account can run during an overseer session. The plan names any remote installer and local prerequisite repairs it needs.
3. After setup succeeds, run the printed sign-in command yourself. On failure, follow the printed guidance. An occupied container account folder is preserved. Its retry uses the same home and environment and omits the ID.

For a local account, Legion shows any steps the tool supplies and waits for Enter when input is a terminal. It warns when signing in also affects your own copy of the tool. After the window closes for a local subscription account, Legion checks once and tells you whether it could confirm the sign-in. If it cannot check, follow the choices it prints.

Some tools share one subscription sign-in on this computer or on an SSH worker. If you ask to add a second account, Legion shows how to change the existing sign-in or keep it. Use the displayed `--switch` command when offered, or follow the displayed sign-out steps inside the tool and run the printed sign-in command. Antigravity offers `legion account signin <id> --switch`. The Antigravity app and editor extensions share this sign-in too. If your settings contain several accounts in one place, choose the one to keep and run each command listed under it. Removing a registration leaves its files and your sign-in in place. Provider and container accounts keep separate sign-ins.

For Antigravity CLI 1.6.7 or later, run `legion account add agy agy-a`. The plan offers installation if the CLI is missing. Follow the printed sign-in command to open the login. You can register one account on this computer. Tasks use the Legion account's own folder for settings, plugins, MCP servers and history. Legion supplies its packaged skills directly. Your Antigravity programs share one sign-in and quota. Full access skips prompts where your organisation's rules permit. Removing the account leaves your login and installation in place.

For a local account with a plugin, setup installs the missing stock tool, prepares `~/.legion/agents/<id>`, and installs Legion and the optional knowledge plugin before login. It displays plugin commands and output. The printed `legion account signin <id>` command starts the tool with the account folder variable set.

For a local member tool that declares [a folder option](design/tools.md#a-folder-given-by-an-argument), account setup creates a folder under `~/.legion/agents/<id>`. You can set a custom folder in the account's `configDir`. Sign-in, quota checks, tasks and `legion run` pass the selected folder to the tool.

If CLI installation fails or needs a new terminal, retry the add when the tool is available. If the account exists but plugin installation failed, run `legion install`. Install also covers the command, PATH and whole-home repairs. Run `legion` and choose **New session** to select the account.

### Read and apply the install plan

Install, update, uninstall and `legion account add` show their plans and ask `Apply? [y/N]` once when the plan needs approval. Answer `y` in the terminal or pipe a yes into the command. Pressing Enter or closing input declines. Use `--yes` when you have already approved the plan. Update ends with one result line. The other commands show target results in a table.

- **After a version change.** Launch finishes safe work and names what needs `legion install` or a repair. A failed finishing step keeps the check due. Preview blockers with `legion install --dry-run`.
- **What install checks.** The plan includes eligible CLI plugins, registered local profile repairs, missing notes, and missing or damaged settings. Install removes only unknown fields when the rest of the file has a valid shape. An unknown worker or tool keeps its own Status issue. For missing or damaged settings, the plan can offer the last good copy with its date, accounts and local member access. If a good copy is unavailable, defaults use the same access choice as first setup. Legion keeps the damaged file before replacing it. A newer settings format requires a newer Legion release. A dry run previews the repair. An already complete plan prints `skip:` lines and `Nothing to do.`
- **Version record.** Install updates `<home>/.legion/version` after all steps succeed and the command is installed, even if this terminal cannot find it on PATH.

#### Command installation and PATH

Install gets the command from the plugin copy using `uv tool install` and the plugin's `uv.lock`. It can run `uv tool update-shell` to edit the shell profile or Windows user PATH as part of command setup. Dry runs list the planned command work. Repeating a complete install requires no approval and repeats the PATH instructions if the terminal still cannot find the command. Closing input or declining approval leaves the installation unchanged.

During replacement, Legion saves the previous uv tool and launcher. Install, update and repair check that the new launcher starts before keeping it. If uv fails or the new launcher cannot start, Legion tries to restore the previous command and restarts the service when rollback succeeds, the command runs and login start is available. The result gives the command to run next, or a bootstrap line when Legion cannot start. Both bootstrap lines can repair a damaged launcher of the current version.

If the new command works but Legion cannot record its source, the result identifies the blocked source record. Make it accessible, then run `legion install` or choose Repair in Status to retry. A successful repair clears the Status issue. A leftover temporary folder is reported as a note. If files from the previous command are still held open, a later update can remove them. For a replacement scheduled after exit on Windows, read the log named in the result.

If the `legion` command cannot start after an update, use the install line for your shell with `-Update` in PowerShell or `sh -s -- --update` on macOS and Linux. Existing marketplace registrations keep their track. The bootstrap can reinstall an incomplete uv tool at the same version. If the service could not be stopped, sign out or restart the computer, then run the same command again. For a failed first install, retry the plain install line.

The lock includes prebuilt Windows ARM64 wheels wherever it has Windows x64 ones, for CPython 3.12 to 3.15, and a repository test checks this when the lock changes. If an install stops with a compiler error such as a missing `link.exe`, report your OS, architecture and Python version.

If Legion is installed and unavailable on PATH, install prints the PATH instructions. Open a new terminal and add the named uv tool folder to PATH if Legion is still unavailable. Install offers to reinstall a missing launcher. Windows checks saved user and machine PATH. On macOS and Linux, Legion checks your shell's PATH without the temporary change made by `install.sh`.

The footprint index is `~/.legion/footprints.json`. It records what legion needs to find again: the user PATH entries of the portable tools it installs.

#### Settings and Claude permissions

- `~/.legion/configuration/personalisation.json` holds account folders and runtime settings. Validate edits against `plugins/legion/schemas/personalisation.schema.json`. Keep tokens out of this file. Legion keeps the newest valid save at `~/.legion/backup/personalisation.last-good.json` when it can. An owner command can make the first copy from valid settings already in the home. Creating settings while a backup exists preserves that backup. Legion keeps a separate time-stamped copy when it removes a retired setting or repairs damaged settings.
- `member_mode` is the global choice for local members. It accepts `Full access` or `Limited`. Omit it to use each tool's choice. Saved member `mode` values in `tool_options.member` accept the same two words.
- `finished_letter_days` is how long finished letters can be read. Change it on the Options page.
- Set `service_port` under Options → Service → Port. Enter a whole number from 1024 to 65535 that browsers allow, or clear the field for Automatic. Saving restarts the service and shows the port it is using. Without a login entry, restart the service in its terminal. A taken or blocked port leaves Legion stopped. Options shows the error after a change, and Status shows it while the port is unavailable. Choose a free port or Automatic to start it again through the login entry.
- Set `dashboard_address` under Options → Service → Address for other devices. Enter an `https://` or `http://` address with a host and optional port, or clear it to remove the address. Legion trims spaces around the address and removes an ending `/dashboard` or `/`. This takes effect immediately.
- **Swagger** and **ReDoc** under Options → Service are two switches, both on by default. Swagger lets you try the API in your browser and ReDoc shows it as one page, both on this computer only. A switch counts at once, without a restart. Off, the page answers 404; with both off, the API description is gone too. The settings fields are `swagger` and `redoc`.
- The context reread interval, `reread_hours`, is a nonnegative integer and defaults to 2 hours. Zero disables the timer. The turn-end hook names the base and place answers that need reading because the session has not read them, the text changed or the interval elapsed. It can give those calls alongside a fix for an unreadable rules file. Changes to other Guardians leave a completed base read current.
- `~/.legion/configuration/notes.md`: free-form preferences and lessons.

To apply the port now for a service that starts at login, run `legion service stop` and wait for it to confirm the stop, then run `legion service register`. If you start the service in a terminal, stop it there and start it again the same way.

For local Claude accounts, install and account add supply the permission rule `Bash(LEGION_ROLE=member *)` to `settings.json` so the overseer can start Legion members without a prompt. They also fill missing `attribution.commit` and `attribution.pr` values with empty strings to turn off Claude's default commit and pull request attribution. Both preserve existing permission entries and attribution values. On repeat, it reports `skip: attribution in <folder> (already done)` and leaves the file untouched when no edits are due.

Legion records only what it adds. A pre-existing permission rule stays yours. If Legion reports a symbolic link or hard link in place of the settings file, replace the link with a regular file and repeat the command.

An outlander is the selected home's default `.claude`, `.codex` or `.copilot` folder when that tool's stock command is on PATH. Install puts Legion in [eligible outlanders](#install-and-update-targets) for first setup and your own work. The optional llm-wiki plugin goes into Legion accounts only.

### Read status before making changes

Run `legion status` for the health of Legion, its service, Post, knowledge, accounts, channel connections, the container engine and workers. It reads local versions and sign-in information without starting coding CLIs or contacting workers. Channels appears when Post has channels. If the service is stopped, their state is Unknown and the service is the issue to fix. If the service is running and Post is ready but the channel check fails, Status reports a Channels problem. A channel connection problem shows the reason from the channel's page. Press Enter to open it. Containers appears when a configured account uses a local container. The text command announces the engine check on stderr, and the report gives the reason or repair that applies if the check fails.

Start and Status show one **Repair** row when Status finds issues that need install approval. On Start, look under **Legion views**. If your settings file is missing and install can restore it from the last good copy, you get Repair in place of first-account guidance. Press Enter on it to leave the page and open the install plan. On Windows, the plan can fix the saved PATH as its only step. In Status, press F5 or choose Refresh to read again. Press Enter on another issue to see its details or follow its fix. **Restart** asks before restarting an older running service when login start is available. Otherwise Status explains how to restart it by hand. **Check again** retries removal of a retired setting if it is still present. Status reads again when you return from an issue. The page stays usable and keeps the last successful report visible while it reads and if the read fails. Text prints the command or repair instructions under the affected item and gives first-account guidance in a fresh home.

#### Check that Legion works

`legion status --test` uses three parts of Legion and shows one line for each: it works, or what is wrong and what to do.

- **Post.** The running service writes a letter, reads it back and takes the write back. Nobody sees it. A service that is starting gets up to ten seconds. A running service from an earlier build needs a restart, and the line says how.
- **Start hook.** Legion runs its packaged session-start hook with `uv` for a Guardian session in a temporary empty home, and expects that session's call ID. `uv` must find Python 3.12 or newer without downloading it.
- **Legion's tools.** Legion starts `legion mcp` from uv's tool folder on a temporary empty home, lists its tools and calls `status`. If another `legion` comes first on PATH, the line says so.

The tests stay on this computer, use no quota, send nothing to anyone, start no container engine and touch no session. Each has a time limit. They do not show that a letter reaches a session, that each account's plugin starts, or that the tools work with your settings.

The tests run only when you ask. `legion install` and `legion update` end with a line that names the command. When the command replaces itself after it ends, as it can on Windows, run it once the replacement is done.

`legion status --json` exits 0 when it builds the report. Read `data.issues` for the code, item, message and fix. An empty list means the checks found no problems. [Status issue codes](../AI.md#status-issues)

On Start, open Inbox to see letters that need you. Give letters to another Guardian, put them back or delete them. Use Delete waiting messages to clear the outgoing messages shown on the page. Channel commands stay in the queue. A message the channel already picked up is marked unconfirmed and may still arrive. Save files to a path you choose. Open file asks you to confirm the full file name each time and keeps the copy in Legion's temp folder until the next file is opened. Filter finished letters by date, Guardian and repository. Delete all finished letters includes letters hidden by the filters and leaves letters finished after the page was read. In a talk topic you can ask a Guardian to list and read these letters, and with [Orders](design/post.md#orders) on also to give, put back or delete one that the topic's repository setting covers; otherwise ask for the change at the computer.

Open **Authorization** below **Inbox** to see the dashboard token count, names, rights, creation and last use. Choose **New token** and give it a name of up to 30 characters. Choose **Copy the token** before leaving the page. If the clipboard command is unavailable or fails, select the token text in the terminal. Sign in with it for the first time within ten minutes. A token can see the dashboard and read or download files from all retained letters, including letters between Guardians. A letter's text can hold whatever was sent, so you as the developer decide what goes into letters and who gets a token. The optional **answer** right acts in your name. It lets the device send prepared answers and save letters as artifacts. Open a token to switch that right, change the token or revoke it. Type `yes` to confirm, with either case and optional spaces around it. Esc goes back.

On Start, open **Options** to choose how long finished letters can be read: 1 to 365 days, 3 by default. It counts at once. When fewer days would delete letters, Legion shows their number and size and asks first. It needs the running Legion service to count them.

Status shows the worker's version from the last deploy by this Legion home. An older release offers **Update**. A missing version reads **Unknown**, and a missing operating system still needs a deploy.

Use `legion account list`, `legion guardian list` and `legion session list` for their rosters. Use `legion goals list` and `legion backlog list` for planned work. Choose **Dashboard** in the Legion menu or run `legion dashboard` to open the live view in your default browser. The menu stays open. Open a project to find Goals, Backlog, Documents, Artifacts and History. History groups finished and removed work by local finish day or uses the filing day when the finish time is unknown. Goals shows the milestones, tasks and closing steps. Needs you shows the requests that Guardians saved in their handoffs, such as questions and pull requests ready to merge. The Inbox box shows letters that need you. Choose an Inbox row or open **Letters** in the menu to see the text and files. Letters has filters for Needs you, Waiting and in work, and Finished. Below a letter's files, choose **Save as artifact** to keep its text and files in its project or with its Guardian. The row becomes **Open the artifact**, which a read token can also use. Closing the artifact returns to the letter. This works on the Legion computer and on a device with the answer right. A Guardian can also save a readable letter to its project or its own artifacts. Open a line for the full question. Click its link to open it. Press a prepared answer in the browser row or its details. On another device, use a token with the answer right. The first answer goes to the Guardian who asked. For questions without buttons, answer in your Guardian's chat or in a channel that takes orders. Legion listens on this computer. Under a different host name, sign in with a dashboard token. Opening codes, view keys and artifact pinning use the service address. For recently closed runs, ask a Guardian to read the takeover brief.

A Guardian window keeps its projects when you reopen the same chat. When Legion learns that the chat was shortened, it keeps showing those projects until the Guardian finishes reading a project's context again. That read starts the new list, and later reads add to it. A fresh chat starts under No project.

In a wide browser window, open a goal and choose a milestone to see its tasks in the preview. One milestone opens at a time. A milestone or task link opens the right milestone, and refresh keeps the one you chose. Backlog rows show artifact counts below their dates. Goal and backlog previews link to their artifacts and show how many files each holds. In History, open an entry for its result or reason for removal, the outcome of the parts inside, and its artifacts.

Guardian windows give their story and a short title together as work changes. The title names the work and appears on the dashboard, in the Legion menu and in session lists. A title you set yourself stays in place. Open a conversation to read the full story with its paragraph breaks. The story says where work is going, what is done, what happens now and what the Guardian is waiting for. Telling the story uses a few tokens.

In browser text previews, fenced Mermaid blocks and `.mmd` and `.mermaid` files open as diagrams. Use **Source** to read the text and **Diagram** to switch back.

Open a task to see its number and milestone name. Open a small request to see its number.

In the browser, All work shows Limits below Now and Accounts at work when accounts are configured. Each quota bar shows a live countdown and the local reset time underneath, or `not started` when there is no reset time. Click a subscription box to see every local, container or remote account sharing it. Press the open box again to close it. On a wide screen the open box covers its neighbours. Paid appears on one line when there is a percentage or amount left. Limits refresh every five minutes while the tab is visible.

Status, Limits and the lists fit the terminal width. Set `--width <columns>` after the verb. Set `NO_COLOR` or pass `--no-color` for plain text. JSON keeps original paths and values. [Console output](design/console.md)

For commands with `--json`, read `data` when `ok` is true. A failure exits 1 with the reason in `error.message`. Success can include `warnings`. Usage errors exit 2 with text on stderr. [JSON answer fields](../AI.md#cli)

The browser page list starts at 240 pixels and remembers its width across reloads when browser storage is available. Drag its edge or focus the separator with Tab and press Left or Right. Double-click the separator to reset it. Press a project's or Guardian's name to show its pages, then choose a page. The menu shows one owner's pages at a time and marks the current owner and page. At 700 pixels and below, use the fixed bar to open the menu or tap a section heading to fold it. The signed-in device's token name and Sign out are at the end of the menu. The cyan number counts running work, and the amber number beside ◆ counts current Needs you requests.

#### Open the dashboard on another device

To open the dashboard on another device, first set a fixed port under Options → Service → Port. Automatic takes a new port at each start. Legion listens on this computer only, over HTTP. It does not provide the tunnel, the HTTPS address or its certificate. Point your own tunnel or proxy at the dashboard's port on this computer. Keep the address the browser asked for (the `Host` header) and use HTTPS. Open `/dashboard` there, paste a token and select **Sign in**. **Sign out** forgets the token in that tab. If you see "Run legion dashboard again." there, the `Host` header reached Legion as `127.0.0.1:<port>`: the tunnel rewrote it, or it forwards the same port number on the other device.

Anyone who can reach your address sees the sign-in page. Reading projects, artifacts and letters takes a token that works. Keep a token out of links and chat.

With your own proxy:

- Forward only `/dashboard` and the paths below it.
- Pass `Host`, `Origin` and `Authorization` unchanged. Answers and diagrams are refused when `Origin` does not match `Host`.
- Legion takes a request whose `Host` is `127.0.0.1:<port>` as one from this computer. Forwarding the whole service that way also opens Swagger, ReDoc and `/openapi.json` without a key while their switches are on. They describe the API; the calls that read or change your data still need a key.

To get the link in Telegram, save the address under Options → Service → Address for other devices and choose `/dashboard` from the bot menu. The link contains only the address and `/dashboard`. Paste your dashboard token on the sign-in page.

### Give the overseer a request

- "Continue." / "Next milestone."
- "Add a Codex agent called `codex-a`." or "Summon a minion."
- "Check limits for `codex-a`."
- "Change my notification preferences."
- "Can you hear voice messages or reply out loud?"
- "Add an Azure Foundry agent."
- "What was learned elsewhere?"

Add preferences later in your own words. The overseer saves how it talks to you (tone, format, question style, voice) in its Guardian's profile, `~/.legion/guardians/<id>/profile.md`, and saves choices that apply to this Guardian across repositories in its `notes.md`. A chat opened outside Legion can start a Guardian on request.

A Guardian has a permanent folder ID, a display name and one or more duties. A duty is one line of free text, up to 120 characters. Guardians can share a duty. The terminal asks for a name and duty when they are missing. Press Enter to accept the suggested name or duty. A start without a terminal reports the Guardian ID and the command to finish setup. If a Guardian's record is unreadable, selecting that Guardian names the file and gives the fix. Status names the same file.

Start a Guardian session with `legion` from any folder. The Guardian reads the base through `overseer` and what the repository adds through `context` with the folder path. Saved repository notes, roadmap writes and dispatch need current reads of both. The takeover brief reads the selected place. A linked worktree brief includes dispatches from the worktree and the main checkout. Several Guardians can work in one repository. Each session has its own handoff.

### Legion commands

Run `legion --help` for the owner commands. Use `legion <command> --help` for options.

Put `--home <folder>` before the command to select the parent of its `.legion` folder.
Without that option, every command uses `LEGION_HOME` when set or your login home. When the account list is empty, its suggested command includes `--home` for an alternate home.

#### Install and maintain Legion

| Command | What it does |
| --- | --- |
| `legion install [--source <source>] [--ref release\|main] [--knowledge/--no-knowledge] [--dry-run] [--yes]` | Set up or repair Legion. Use a knowledge flag to choose whether accounts use llm-wiki. See [Knowledge baseline](#knowledge-baseline). |
| `legion update [--source <source>] [--ref release\|main] [--dry-run] [--yes]` | Update Legion-managed installs along the registered marketplace track (release or `main`). If an update needs to replace a shared marketplace, it names the plugin. Remove the marketplace's installs from the other scopes and rerun the update. Run from a terminal after closing the Legion session. The stop warning for an active dispatch gives a collect command to run from the Guardian session for its repository. |
| `legion update --check [--force] [--json]` | Check for a newer release. `--force` refreshes the cached result. JSON puts `installed`, `available` and `newer` in `data` and sends progress to stderr. `--json` requires `--check`. |
| `legion uninstall [--purge] [--dry-run] [--yes]` | Remove Legion once all dispatches have finished. Purge also removes settings, notes and Legion-made logins. |

#### Manage accounts and placement

| Command | What it does |
| --- | --- |
| `legion account add <tool> [<id>] [--remote <alias>] [--container <name>] [--yes]` | Prepare an account and print its sign-in command. |
| `legion account list [--json]` | List account IDs, tools, placement and plugin version, without starting a coding CLI or reading quota. |
| `legion account signin <id>` | Sign in interactively where the account was set up. |
| `legion account signin <id> --switch` | Change the sign-in for a local subscription account and keep its name and folder. When the tool declares a sign-out command, as Claude Code and Codex do, Legion names any active work using the sign-in and waits for your yes before signing out and opening sign-in. For other tools and worker accounts, change the sign-in inside the tool. For Foundry, change the account in Azure CLI. |
| `legion account add <tool> <id> --provider foundry --endpoint <url> --deployment <name> --default <name> [--yes]` | Plan and ask before creating a Foundry account. Use `--list` for read-only discovery. |
| `legion account models --id <id> [--deployment <name> --default <name>] [--alias <a>=<b>] [--standard] [--list]` | Show or change a Foundry account's deployments |
| `legion account rename <id> <new-id>` | Rename an account and keep its folder. |
| `legion account remove <id> [--forget]` | Remove an account and keep its folder. Removal clears remembered quota pool membership and any saved identity pin when the binding is known. `--forget` drops the record of an account on a worker that cannot be reached. |

#### Run an account's tool directly

`legion run --account <id> -- <tool arguments>` runs the account's own CLI with that account's folder, so what you do there (a sign-in, a plugin install, a setting) changes that account only. Put `--` before the tool's arguments.

- Without arguments after `--`, it starts the tool interactively in the current folder. Resume the session of a Foundry-backed Copilot account this way.
- Legion records interactive account runs using the selected tool's mode list. Use the Legion launcher when you need a Guardian session.
- Only accounts on this machine run. An SSH or container account is refused with a message naming where it runs, and nothing starts.
- A missing stock CLI with a plugin stops with `legion install` when a registered local account uses it and `legion account add <tool>` when none does. The printed command includes `--home` for an alternate home or when `LEGION_HOME` would send the command to a different home. A registered `command` that does not exist stops with a hint to restore it or correct it in `personalisation.json`. A missing Azure CLI stops with "Azure CLI is not installed. Install it, or open legion with another account and ask." in every Foundry path, a detached dispatch included, and is never reported as a sign-in problem. An unknown id exits 1.
- Copilot launches and sign-in use the selected account's folder. Legion removes inherited `COPILOT_`, `GH_` and `GITHUB_` variables and gives GitHub CLI an empty configuration folder.

```text
legion run --account claude-a --
legion run --account copilot-a -- plugin marketplace add <owner>/<marketplace>
legion run --account copilot-a -- plugin install <plugin>@<marketplace>
```

The first line starts the account's tool. The next two add a marketplace and install a plugin into that one account. Claude uses the same `plugin marketplace add` and `plugin install`. Codex uses `plugin marketplace add` and `plugin add <plugin>@<marketplace>`, then start `legion run --account codex-a --` and trust the plugin's hooks with `/hooks`.

A plugin added this way belongs to that account only. `legion update` updates only Legion's own plugin and the wiki plugin; update any other plugin with the tool's own commands through `legion run`.

#### Enroll a worker or inspect an environment

| Command | What it does |
| --- | --- |
| `legion remote setup <alias>` | Connect this machine to a worker from your own terminal. |
| `legion remote deploy <alias> [--tool claude\|codex\|copilot]... [--ref main] [--yes]` | Preview and prepare or update an SSH worker after approval. Repeat `--tool` once per tool. |
| `legion remote remove <alias>` | Forget the enrollment after removing its accounts. |
| `legion container lock <name> [--build-secret NAME]... [--runtime-secret NAME]...` | Approve a [named container base](#named-container-base) in an interactive owner terminal. |
| `legion container info [<name>] [--json]` | Inspect sources, approval, local images per tool and matching accounts. JSON puts the same aligned rows shown in text in `data`. |

To prepare an SSH login, enroll the worker and sign in, see [Remote workers](#remote-workers).

#### Launch a Guardian

| Command | What it does |
| --- | --- |
| `legion` | Open the start page with New session selected, Continue on another account one empty line below New session when sessions exist, five recent sessions from all folders with pinned sessions first, and the Guardians, Channels, Limits, Status, Dashboard, Inbox, Authorization and Options views. Show all opens the full list. The session pages show the first read warning and point to the command that lists any others. |
| `legion --session <short id> [--account <id>]` | Continue a session without opening the start page. Set `--account` to choose the account. |
| `legion --guardian <id> --account <id>` | Start a new session in the current repository. Use `--repo <path>` for another repository. |
| `legion guardian list [--json]` | See each Guardian's ID, name, duties and the most recent session activity. If a Guardian needs a repair, the list shows its ID and the fix. |
| `legion session list [--json]` | See sessions from every folder, with pinned sessions first and each group ordered by last activity. Each row shows the short ID, Guardian name, title, account, folder name and last activity. The Guardian ID stands in when the name is unavailable. Earlier accounts appear below the session. JSON includes the conversations and their activity times. |
| `legion session rename <short id> <title>` | Give a session a one-line title of at most 60 characters. Use the full short ID or a unique prefix and quote titles with spaces, as in `legion session rename 7c1e "Shop payments"`. |
| `legion mcp overseer` | Attach to the Legion launch and print base context as text. Outside a launch it lists recent sessions and Guardians and directs the caller to `legion`. |
| `legion mcp context [-p path <folder>]` | Reread the Guardian's base context or read what a folder adds as Markdown in `data`. |
| `legion mcp status -p view takeover [-p repo <path>]` | Read takeover context and local account limits once, after reading the base and place context. JSON puts the brief in `data`. Put `--home <home>` before `mcp` to use an explicit home. |
| `legion mcp dispatch -p action close -p id <id>` | Close a finished dispatch and show its account limits. |
| `legion dashboard --json` | Print one reading as JSON for scripts and agents, including file names and details for damaged roadmap files. The visible dashboard gives one notice per affected project. Add `--project <folder>` for its roadmap, the IDs of goals in work and every backlog item. |
| `legion dashboard` | Open the live dashboard in your default browser. All work groups Now by project and Accounts at work by Guardian. Add `--by guardian` to group Now by Guardian or `--project <folder>` to open a project. On a phone, the fixed bar opens a full-screen menu and sections fold. Requests, projects in Now, stories, runs and Limits boxes open in place. Tap the same row to close it. A data refresh keeps the open item and the reading position. The closed Limits section shows the lowest remaining percentage. Expand a project or Guardian in the menu and choose its page. Use buttons to open details. Tab moves focus, and Enter or Space activates a focused button. On a wide screen, list previews have a × button. Esc leaves Large view on an open file. On a phone, the arrow and browser Back both return to the previous detail or page at its scroll position. On a wide screen, browser Back returns to the place a detail was opened from. A project without a roadmap still shows its work and Inbox. Open an Inbox row to read the letter on the Letters page. Back returns to the Inbox row. Older requests expand at the end of Needs you. Read, answer or manage letters in the terminal Inbox. A reload keeps the tab on the same project, project page or Guardian and restores the current list filter and open preview. A reopened or duplicated tab, or one opened from it, can carry that copy while the service runs. A Guardian page lists stories and project links under Windows and runs under Now. Longer stories and runs open in place. On a wide screen the first project with running work opens by default and stays open until you close it. Window accounts are marked overseer. Expand a milestone or goal in work on the wide project overview, or open its full detail in Goals. On a phone, the overview row opens that detail directly. Back returns from it to the overview row on both. Open Goals or Backlog under the selected project for every open item. Backlog has counts for All, New this week and Older. Each row shows a short line of the reason. On a wide screen it also shows the count of attached artifacts. Click a row to open or close its preview. History opens on Week, which includes today and the previous six days. Today, Yesterday, Week and All show counts. Custom range includes both dates and swaps them if entered in reverse order. Open a row for the result or why it was removed, the work inside it, your words and its artifacts. The tab keeps the open preview on refresh. The page warns if a read fails or takes longer than 15 seconds. After the service restarts, open Dashboard in Legion or run the command again. A tab opened on its own needs the command too. If the service is stopped, the command shows how to start it. Choose **Dashboard** in the Legion menu to open the same browser view. The menu stays open and shows what to do if the service or browser is unavailable. |
| `legion swagger` | Open Swagger in your default browser to try the API on this computer, with the Legion service running; when it is stopped, the command says how to start it. Select **Authorize** and paste a dashboard token (`lg-`) under Dashboard or a program key (`ps-`) under Your program. Calls are real, so try a program on a separate test channel. Nothing you paste is kept after a reload. |
| `legion redoc` | Open ReDoc, the same API as one page to read, with a first call for your own program. It needs the running service, like `legion swagger`. |
| `legion status [--test] [--json]` | Show Legion health, accounts, channel connections, the container engine, workers and issues with fixes. `--test` also [shows that Legion works](#check-that-legion-works). JSON puts the status report in `data`. |
| `legion inbox list [--json]` | List letters that need the owner with their reasons. JSON puts the letters in `data.letters`. |

On a phone, swipe the list filters sideways. The strip keeps its place on refresh. Artifact tags are on the same line, and the dates for **Custom range** appear directly under it. A milestone shows its tasks, closing steps and artifacts, then **Part of the goal**. Tap it to read the goal. The arrow or browser Back returns to the same place in the milestone.

Open a run in the live dashboard to see its description, progress, Guardian and milestone. The header shows the requested model or Default of the account, followed by the chosen reasoning level when present. An ended run shows its elapsed time. If it started, the last step names the Guardian who reads its result next.

On Start or All sessions, select a session and press `R` to edit its title, `P` to pin or unpin it, or `X` to delete it. Pinning leaves its last activity as it was. Type `yes` to empty the session folder and reserve the short ID. Its tool keeps running. If a file stays open, Legion names the file to close before trying the deletion again.

From Start, open **Guardians** to create, rename or delete a Guardian. **+ New Guardian** asks for a name, one duty and optional persona and tone. Open a Guardian to edit its name, character, notes or duties. When a Guardian needs its first duty, select it in **Guardians** or choose **Add duty** in **Status**. Legion uses the name from its character profile. Press Esc after editing character, notes or an existing duty to choose Save, Discard or Continue editing. A duty can have up to 120 characters and each Guardian keeps at least one. Deletion asks for a typed `yes`.

The page shows the fix below any file problem. Name and duty changes are available when the profile is missing and the name and duty record is valid. If a save would replace newer text or has to add a draft as a new duty, the editor keeps the draft and asks first.

Choose **Continue on another account** on the start page, then pick a session and an account. The session list is newest first. Esc from the account picker returns to the session list, and Esc again returns to the selected menu entry. You can also press `A` on a session row to open the account picker directly. Legion reopens its latest conversation on that account, or starts one in the same session. The title and handoff are shared. When the latest conversation has no usable account, Enter opens the account picker. If the new conversation cannot start, the session stays selected. Start shows recent sessions with pinned sessions first. Show all lists every session.

#### Set up or dismiss a repository

| Command | What it does |
| --- | --- |
| `legion repository setup --repo <path> [--mode shared] [--gate <command>] [--rules-file <file>]` | Set up repository orchestration |
| `legion dismiss [--yes]` | Release this repository from the legion and report the results |

Before its first change in a repository without `.legion`, the Guardian offers repository setup once per session for that repository. If you decline, it continues without the project's memory. See [Private or Shared storage](../plugins/legion/skills/legion-overseer/references/setup.md#choose-where-notes-live).

1. Run `dismiss` from your shell or a Guardian session. The preview shows the last activity of other sessions that read this place, lists unfinished dispatches, counts artifacts it would delete and marks lane worktrees with uncommitted work. Collect the dispatches, then copy the artifacts, reports and `.files/` folders you want to keep to a location outside `.legion/`. A Private repository warns that deletion includes its Legion history. Review the whole plan before answering `Apply? [y/N]`. Closed input declines. Use `--yes` to approve directly. Dismiss refreshes its file steps after approval. If a new artifact, dispatch or lane worktree appeared during the preview, run dismiss again to review it.
2. Dismiss removes lane worktrees, runs `git worktree prune`, then removes `.legion/temp/`. It reverses recorded edits to the rules and ignore files and deletes `.legion/` last. It removes the packaged orchestration section from the rules files, including the file named in `.legion/configuration/workflow.md`. It reports rules files it puts back as `restored` and lists unrecorded ignore lines it leaves in place. Shared changes stay uncommitted for review. If an open file blocks dismissal, close it and repeat. If a running member blocks lane removal, its lane may already be partly removed.
3. Open sessions keep their conversations, channels and handoffs. They can reread this place and work in other repositories. Saving a repository note and other calls that require the removed setup report `This folder has no usable .legion setup. In a Git repository, legion repository setup creates it.` Repeating a completed dismiss prints `skip: legion in this repository (already dismissed)`.

#### Keep files together

Ask a Guardian to keep related reports, notes and links in an artifact. Project artifacts live in `.legion/docs/` of the main checkout, beside the plans folder. A Guardian can keep its own artifacts across projects, under `docs/` in its Guardian folder. The `artifacts` tool lists the artifacts and gives their storage folder. It can change their titles and tags and add, rename, replace or remove their files. A file name can be a path such as `drawings/phone/menu.html`, at most three folders deep; renaming to another path moves the file, and a folder goes with its last file. On a wide screen the browser shows these folders as a tree, as in Documents. On a phone the list is flat and shows each path.

Before deciding about a piece of work, the Guardian reads its artifacts. At close-out and in a backlog sweep it also offers to delete its own artifacts that nothing points to.

Choose a project or Guardian, then open Artifacts. Each row shows its title, a short line, file count and day. Pinned artifacts come first, with each group sorted by name. Use the browser star to pin an artifact. Pinning keeps the open file in view. A pinned star stays visible. An unpinned star appears on hover or keyboard focus and stays visible on touch screens. The Pinned filter appears when an artifact is pinned.

Open an artifact to see its description and files with their sizes. **Used by** links to the project work that holds it, including History. When work goes to History, the Guardian can offer to delete its artifacts that no other work uses. Keeping them is the default. On a phone, tap a file row to open its own detail, then go back to the file choices. On a wide screen, a file opens directly below its row. The row stays below the heading as you read. Click the file row again to close the file. The file viewer shows up to 256 KiB of text and format Markdown. The browser also colours supported languages within their limits. Pictures, sound and video up to 100 MiB open in the browser, and players wait for you to press play. HTML and SVG can each be up to 5 MiB. HTML runs its inline scripts in a closed frame. HTML files in letters from channels open with scripts disabled. After you save the letter as an artifact, its HTML files run their inline scripts in the artifact’s closed frame. SVG opens as a picture. In Letters, Artifacts and Documents, use **Download** on an open file to save the original bytes up to 100 MiB. If the browser cannot show the file, the button sits below its message. A download continues when you leave the preview. It times out after 15 seconds without a response or more file bytes. For a file above the download limit, use Inbox in the Legion menu, the artifact's folder or the committed file in the project's repository, as the message says. See [what HTML pages can access](design/dashboard.md#files). On a wide screen, click **Large view** or double-click an opened file's row to fill the browser window with that file. Click **Back to the list**, double-click its row or press Esc to return to the list at the line you were reading. Esc also works from inside an HTML file whose scripts are enabled. Click the selected list row again or use × (Close preview) to close the preview. Reloading the browser tab keeps the file choices visible. Click the HTML file again to run it. A failed polling refresh keeps the open file on screen.

Work item rows show counts such as “1 artifact” or “2 artifacts”. Open a work item and choose a name under “Artifacts” to open it on the Artifacts page. In a goal's details, look below its milestones. A dropped milestone inside a goal has no count in the goal panel. Its artifacts are still on the Artifacts page.

Use the browser search field to search artifacts while you type. Every word must match. Plain words look in titles and descriptions, and in the browser also in file names, where a wide screen opens the folder of the first match; `#res` finds tags that start with `res`. Search treats uppercase and lowercase letters alike and matches equivalent accent forms. In the browser you can click a tag to search for it. Refreshing keeps your text and caret. Searching keeps the preview open. Switching to a filter that excludes the artifact closes its preview.

Open Documents to see the folders and files under `docs/` from the main checkout's last commit. On a wide screen, folder rows name what is inside. Open a folder for its tree, with folders first and one open at each level. Open a top-level document to read it immediately or start its HTML frame. Use the search field to find a name or path. On a wide screen, the open preview also highlights matching files and opens the path to the first match. On a phone, open the row and choose the file from the flat list. Git LFS pointers show as plain text. Changes you make on disk appear after you commit them in the main checkout.

Documents require a real `.git` folder in the main checkout with plain Git metadata and the objects needed for the documents stored locally. Legion reads those objects with its own Git settings. It refuses a separate Git folder, object alternates, reftable storage, and links in the Git metadata used to read documents. These checks do not cover a folder changed at the moment it is being read.

Deleting a Guardian counts and deletes its own artifacts. If a new artifact appears after the question, Legion stops so you can review the updated count. Ask the Guardian to copy the files you want to keep into a project first. [Artifact details](design/work-items.md#artifacts)

#### Start or reopen a Guardian session

1. Run `legion` from any folder and choose **New session**, then pick or create a Guardian. Use Up and Down to move the pointer and Enter to choose. Esc goes back and asks whether to leave on the first page. Ctrl+C cancels the launch. To create a Guardian, enter its name. Legion derives and shows a lowercase ID. It uses `guardian` if the name yields no valid ID and adds `-2`, `-3`, and so on when the ID is taken. Press Enter to skip persona and tone.
2. Without the start page, continue with `legion --session <short id>` or start in the current folder with `legion --guardian <id> --account <id>`. Pass `--repo <path>` to start in another existing folder.

The launcher offers only local accounts whose tool's overseer section declares `start`, including when continuing sessions. It skips ineligible saved accounts and refuses an explicit `--account` or `--tool` that is ineligible. `legion run` is unaffected. [Launcher defaults](../plugins/legion/skills/legion-personalisation/references/launcher.md)

Claude receives the name for New and Continue. Copilot receives it for every new chat, including when Continue opens a fresh chat. A reopened Copilot chat keeps its name. The name combines the Guardian ID and repository folder, as in `my-guardian · my-project`. Codex has no launch option to set a session name.

Press Enter on a session to continue its newest conversation in that conversation's folder and account. If its folder is unavailable, Legion says so and starts a new conversation in the current folder. If only the chat is unavailable, Legion opens a fresh chat in the same conversation record. The session keeps its ID, title and handoff. The same conversation can open in more than one window. Codex also shows how to approve its hooks. If repository setup is missing, the terminal asks before setting it up as Private. If Legion cannot continue, the page keeps the selected row and gives the next step.

Press `A` on a session or run `legion --session <short id> --account <id>` to choose its account. Legion continues the most recent conversation on that account if its folder is available. A new conversation uses the newest conversation's folder when available and the current folder otherwise. Use `--account` or `--tool` to select an account for a new session. Use repeated `--argument=<word>` to set options for one launch, including a launch by short session ID. Member resume uses the ID of a settled dispatch with a session UUID on the same account, worker and checkout.

The tool opens in the current terminal after printing any launch notices. If you have no accounts, the command to add one stays in the terminal after the New session page closes.

In an app with Legion's local MCP server, say “start overseer” to see recent sessions and Guardians. Name a Guardian for a new session here, or choose a short session ID to continue. Choosing a short ID adds a conversation here with a blank account. When there are no Guardians, give a name and one duty. A waiting letter cannot wake an open chat. Check Inbox when you return. Legion cannot remind it at the end of a turn. Wait for each run you start and collect it. Guardian tool replies can remind you when you call them again.

A console launch opens with “start overseer”. The hook supplies the call ID when it runs. The tool can also attach using the launch environment before hook approval. The Guardian gives its session a title with its dashboard story, or through `overseer` in an open chat. A title you set takes precedence. A context answer over 48 KiB includes a size warning naming the sizes of your contributions. Finish it through the `context` call in the answer when there are more pages.

The [launcher guide](../plugins/legion/skills/legion-personalisation/references/launcher.md) covers session continuation and account selection.

#### Member dispatches

Local Copilot members require Copilot CLI 1.0.125 or later. Legion checks the selected executable before reserving the run. If the stock CLI is missing, Legion shows how to install it. If Legion reports an unreadable version, check the installation. If it reports an older version, update the CLI before dispatching again.

| Command | What it does |
| --- | --- |
| `legion wait <id> [--timeout <seconds>]` | Wait for a journaled dispatch outcome or poll with `--timeout 0`. |
| `legion mcp dispatch -p action progress -p id <id>` | Read the latest output available from a dispatched member. |
| `legion mcp dispatch -p action collect -p id <id>` | Settle a dispatch result or retry its cleanup. Giving up a result requires the owner's approval. |
| `legion forget-container <id> --engine-gone` | Clear one dispatch's pending cleanup after confirming permanent loss of its Docker engine and containers. |

`legion wait` and both first and repeat dispatch collection show recorded failure reasons. When the tool's skill reports that something in the task was not allowed, they also show its notice below the result, and the dashboard shows it in the run details. A notice changes no state: the Guardian tells you what could not be done and asks how to go on. Legion names the requested model and account and suggests picking another model for Copilot's unavailable-model error. For Codex, the hint applies only to the ChatGPT-account wording on the final nonempty stderr line. Claude uses the general failure output, and its fallback can contain the CLI result. For other nonzero exits without a report, Legion gives the path to the saved member error output (`<log>.member-stderr`) when available.

A new dispatch that passes preflight waits if another start or worker update holds the admission lock. A client that requests progress shows `Waiting for another start or worker update on this computer...`. Cancelling the start while it waits ends it before Legion reserves a run. Once the lock is held, admission finishes even if the call is cancelled. Use the same ID and inputs when retrying to get the existing receipt if Legion reserved the run. Dispatch admission and close wait up to 5 seconds for another session's repository work. Manual and automatic collection wait up to 60 seconds. If Legion says `repository is busy in another session; try again`, retry once the other session finishes its repository operation.

##### Submit or recover a request

1. From a Guardian session, call MCP `dispatch` with `action: start` and one `request` naming the account, brief and report paths, a dispatch ID, a `kind`, a `task` and an `intent`. Choose `research` for an answer, `plan` for a decision, `build` for a working change or repair, or `check` for a verdict from fresh eyes. Give the outcome the owner gets as a nonblank one-line `task` title. Supply a project repository when naming a worktree, commit, roadmap task or named container. Write the `intent` in one or two plain sentences on why the run is needed, using 1–200 characters on one line. Legion keeps the intent for status and gives the member the brief.
2. Read the receipt for the runner PID (when available), evidence paths and runs that need a wait or collection. For a projectless request the receipt lists the calling Guardian’s runs. A failed attention check reports its error. A refused dispatch returns the reason. A fresh or resumed dispatch requires a tool that declares `member`, checked before the run is prepared. Repeating an existing ID still recovers its receipt.
3. The runner continues after MCP stdin closes. After cancellation or disconnection, check progress by ID. You can recover a receipt by repeating the same ID and current request inputs. If the earlier record has no worker, settle any outstanding result with `legion mcp dispatch -p action collect -p id <id>` and use a fresh dispatch ID for a repeat or resume.

Use `task_key` to tie a roadmap dispatch to `<milestone-id>/<n>`. If Legion names a dispatch already holding that task, choose other work or coordinate with its starter. A resume keeps the earlier key. [Dispatch inputs and refusals](../AI.md#dispatch-and-strategy)

##### Supply private inputs

Dispatch refuses brief references to existing lane or repository files missing from the member's commit. To supply one, pass its absolute host path in the optional `attachments` field, for example `"attachments": ["/home/owner/inputs/sample.csv"]`. Replace the path in the brief with an instruction to read `sample.csv` from `LEGION_INBOX`. The staged brief lists the attached basenames and gives the inbox location. Omit the field or pass `[]` for no named attachments.

Attachment basenames can start with a letter, digit or underscore. Retries with the same ID and inputs reuse the original snapshot even if sources change or disappear. Each resume takes its own named list. MCP clients requesting progress can see the copy. There is no size or count cap. The receipt warns above 1 GiB. A run for a roadmap task, a resume included, also gets the files of the artifacts of the task, milestone and goal. The receipt names missing or damaged artifacts; the others arrive. If the files cannot be copied, the run starts without any of them and the receipt names the artifacts.

##### Check capacity before staging

The receipt marks the live check pending. After claiming the reserved run, the runner checks the account before staging member inputs, including on resume. A spent window with a known future reset blocks all models for an account-wide limit or just the exactly matching model ID for a model-specific limit.

A blocked run fails with `limit reached on <account>, resets <time>` in `wait`. A terminal limit hit belongs to the run that reported it. Each new run probes again.

##### Wait, settle and close

1. Use `legion mcp dispatch -p action progress -p id <id>` for the latest 64 KiB of available member output and skipped-byte count. Use `legion wait <id>` for the journaled outcome. Claude Code overseers wait in the background and repeat after `overdue`. Codex and Copilot use bounded `--timeout 60` cycles and check for letters between waits.
2. After restart, reconcile dispatch IDs from the takeover brief and handoff. The runner normally collects automatically, even after the starting Guardian exits. A Guardian session with current base context and, for a named project, current repository context can run `legion mcp dispatch -p action collect -p id <id>` to settle it.
3. Once collected, call `dispatch` with `action: close` and the ID or run `legion mcp dispatch -p action close -p id <id>` from a Guardian session with current base context and, for a named project, current repository context. Closing preserves the journal and evidence and prints one line of account limits after the result. [Dispatch tool inputs and results](../AI.md#mcp-tools)

Close reports when it waits for the repository guard and waits up to 15 seconds. Closing tries to remove the private attachment snapshot. If cleanup fails, Legion closes the dispatch and says it will retry on the next collection or new dispatch.

When you dispatch from the same checkout again, Legion moves a settled and closed local run's leftover folder, including a kept checkout, to `<home>/.legion/backup/` under a timestamped name. The start receipt gives the backup path. Legion can also move a folder with no journal row or recovery marker protecting it. An abandoned local run protects its folder until cleanup is confirmed. Abandoned worker and container runs leave local folder admission to the local journal and recovery markers.

#### Account limits

In the live dashboard, All work shows one Limits box per subscription in provider order. The heading matches the Limits table. Select a box to see its accounts and quota windows. An account whose subscription is unknown keeps its own box. Boxes show the reason when capacity is unknown.

`legion limits [--id <id>]... [--details] [--json] [--no-color] [--width <columns>]` checks quota. Repeat `--id` to select accounts. Bare text selects all configured accounts. JSON requires explicit IDs when accounts exist and puts the readings in `data`. A bare read with no accounts gives the add-account hint in text and an empty array in JSON. `--details` applies to text output. Limits JSON carries the count of running members per account.

The default table shows Subscription, 5 hours, Week, Month and Paid. Each subscription heading shows the tool's sign and name in its colour, with the level when available. Codex levels appear as words, for example `edu_plus` as Edu plus, with special names such as Pro Lite. The account rows below show the configured name and its kind, in local, container and remote order. Each quota window shows a bar and percentage left, with `!` below 25%. A countdown rounded up and the local reset sit below the bar. The five-hour reset shows 24-hour time. Other windows show the weekday with the time, or the weekday with the date when the reset is over a week away. A narrow table drops the local reset first and then the bar. A known percentage with no reset shows `not started`, and a missing window shows `–`. Paid shows the percentage left, a credit balance, or a muted status such as `off` or `no credits`. An account-wide restriction shows its own countdown. A block without a reading shows `unknown` and points to `legion limits --details`.

Smaller widths stack each account's fields and keep each countdown below its window. Long values wrap, and account-wide restrictions get their own lines. The detailed list keeps its UTC resets at every width. JSON ignores the drawing options.

Each subscription gets a block headed by the first selected account with a current reading, or the first selected account if none has a current reading. Known pool mates follow on their own `↳` lines with blank quota fields. The table prints full account IDs. The legend shows the local read time and explains the `◀` mark when the current session's account appears.

Use `legion limits --id codex-a --details` for individual window names, resets and statuses. The default table shows an available credit balance in Paid. Use `legion limits --id codex-a --json` for exact amounts when reported. Each Claude, Codex or Copilot subscription check that returns windows shows a `paid` row alongside them. Copilot labels the plan allowance `included`. A paid budget percentage requires a confirmed amount spent and a positive cap in the same unit. The detailed paid row shows `-` when paid use is off, there are no credits, or there is a credit balance without a cap. It shows `unknown` when the answer leaves the paid budget unclear. Codex reports `0%` left when the provider spend control prevents paid use. The JSON also includes the time of the check. Legion allows up to 30 seconds for one metadata attempt per account, including startup and cleanup. The check runs without a model turn. The detailed list shows the reason for each failed check, including accounts whose pool has a current reading. The detailed list labels Foundry `pay per use · current deployment headroom unknown`.

- **Antigravity** shows [five-hour and weekly quota by model group](../plugins/legion/skills/legion-agy/references/limits.md) in the table. Multiple groups get separate rows. Missing reset times leave percentages visible.
- **Claude** reads subscription five-hour, seven-day and scoped windows directly from Anthropic over HTTPS without a proxy. Empty windows are omitted, each scope appears once, and all-empty yields unknown capacity with `no limit readout`. [Claude Code limits and access-token renewal](../plugins/legion/skills/legion-claude/references/limits.md).
- **Codex** reads app-server buckets for subscriptions. A self-hosted provider with a base URL and no configured credential sources shows `local · no limit` in both text views.
- **Copilot** reports the plan, Session and Weekly budgets confirmed by refresh. Estimated resets remain unknown. All three tools report `check timed out` on deadline.

An explicit limits request for a remote account checks over SSH. For an unreachable worker, `--details` shows `worker unreachable`. If the worker was set up by an older Legion and needs an update, `--details` explains why the check could not run and gives `legion remote deploy <worker>` as the fix. Legion still checks the other selected accounts. An explicit check for a Contained guest can report a local Codex provider from its profile. Other Contained checks show `container check unavailable` without starting a container.

Accounts signed in to the same subscription share one quota pool. The detailed table shows matching windows once when it checks multiple accounts in a pool. It shows each reading in full if the windows differ at the table's precision. The `Plan` column uses the first account in the pool with a current reading, or the first account shown if every reading is unknown. Its plan appears on its first row. The column shows `-` on rows that say `same pool as` and wherever a plan is unavailable. A single-account check names any known pool mates in Status. JSON lists all known mates in `pool`, including the selected account, and gives each account's plan in `plan`. Foundry, local providers and accounts with unknown subscriptions show a null pool. Copilot, Foundry, local providers and accounts without a remembered plan show a null plan.

Legion remembers a fingerprint and any reported plan when it learns a subscription during a limits check or dispatch. Sign-in and account removal clear both for that account. A check without subscription identity keeps the remembered pool and plan. A failed usage check shows unknown capacity and a short reason such as a timeout, a missing tool, a signed-out account or an unreadable reply. Codex groups accounts by email, plan and workspace account ID when available. If Codex omits the ID, accounts with the same email and plan can appear in one pool across different ChatGPT workspaces. Check each account's current quota when routing work.

##### Read resets and quota hits

After closing a dispatch, Legion reports the limits for that dispatch's account. Use `legion limits` to check available capacity for routing. The takeover brief's `limits` field lists one line for each configured local account in settings order. Both reuse readings younger than five minutes and attempt a refresh at five minutes. Takeover refreshes accounts in parallel. Signing in again clears the cached reading for that account. A line shows quota left and UTC reset times where available. A window gets `low` below 30% left or `expiring unused` above 50% left when it resets within 24 hours. When a check is unavailable, the line gives a short reason. Close can check SSH accounts through their worker. A Contained check can read an unlimited local Codex profile and otherwise reports that the check is unavailable.

The detailed limits table rounds reset times to the nearest minute in UTC, for example `2026-12-07 10:00 UTC`. An active account-wide block shows `out until` with the same format. A `-` in Status means the window has no status message. JSON retains the exact ISO timestamp. When the provider gives a retry deadline for a throttled check, Legion keeps that deadline and answers `check throttled` for that account until it passes. [JSON and MCP fields](../AI.md#cli)

When a member hits a quota during a run, `wait` reports the hit and its reset in UTC when known, even if the member has no session ID. The next dispatch probes capacity again. [Overseer account warnings](../plugins/legion/skills/legion-overseer/references/read-tools.md#overseer-account-warnings)

#### Strategy commands and tools

| Command | What it does |
| --- | --- |
| `legion goals list` / `legion goals show <id-or-title-part>` | Show the roadmap and milestone queue, or look up a goal by ID or unique title fragment. Use an exact milestone ID for its tasks. JSON puts the result in `data`. |
| `legion backlog list` / `legion backlog show <id>` | List parked requests or show one item. JSON puts the result in `data`. |
| `legion mcp <tool> [-p <path> <value>]... [--input <file-or-->]` | Call an MCP tool once from a shell. Successful `overseer` calls print text. Other calls print one JSON answer with the tool result in `data`. Without a tool it serves MCP. Use `--help` to list tools or `<tool> --help` to see a tool's description and input schema. Use `--input args.json` or `--input -` for one JSON object, or use `-p` to set individual values. Bad usage exits 2 with `usage`. Any member tool call exits 1 with `refused`. Other failures exit 1 with `failed`. [Details](../AI.md#cli) |
| `legion mcp activity -p since <tag>` | List roadmap changes, dispatch activity and note saves from the given tag, oldest first. JSON puts the entries and interruption field in `data`. An empty `by` means no Guardian was recorded. A tag older than the log, or `none`, says `read fresh`. Run from the main checkout. Members cannot use it. |
| `legion repair [--repo <path>]` | Repair the strategy activity record after reconciling interrupted writes in Git, or rebuild a lost tag record. Run from the main checkout in a Guardian session with current base and place reads, as for a strategy write. |
| `legion mcp context_write -p action add -p text "<line>"` | Save a durable owner choice or record a lesson candidate for Reflect. Optional fields are `scope`, `override` and `repo`. JSON puts the receipt in `data` and activity warnings in `warnings`. |

##### Read the queue or find a receipt

Goal and backlog reads accept `--json` and `--all`. Owner-ordered items come first. Several goals and milestones can be started at once. After a finish, the Guardian proposes work beside it, then started work with the newest pause first, then planned work, then backlog items. The Guardian names waiting work and its reason. Inside a milestone already started, the Guardian continues in order. You choose what to take when a milestone, goal or request ends, or after a backlog sweep.

Task numbers stay fixed across reordering and parallel work. `goals list` and `goals show` mark retained dropped tasks `(dropped)`. Goals, milestones and backlog items can show a tracker reference such as `github#142`.

Plain `goals list` labels each item with its status. In an active milestone the first planned task shows `(next)` instead of `(planned)`. Each active or waiting milestone shows its recorded stage and marks the closing steps from Rethink through Close-out as done, current or ahead for that pass. The listing shows pause lines and calls out missing stages and read problems. A goal's show view loads tasks for every active or waiting milestone, each marked current. On clean reads, empty lists say what to ask the overseer to add.

Goal and backlog reads also say the tag of each state file they read, taken from the same bytes they return. While a write is interrupted, the read shows that message instead of tags. Linked worktrees read without tags.

Run `legion mcp activity -p since hp5ydxf1da` with a tag from a roadmap read to see entries such as `dispatch: started review-login`, `dispatch: collected review-login done`, `dispatch: closed review-login` or `dispatch: abandoned review-build`.

The MCP read tools `goals` and `backlog` return the same result as `data` from the corresponding commands when the answer fits on one page. Native MCP defaults to 20,000 tokens per page for `goals`, `backlog`, `activity` and both `status` views. The shell bridge defaults to the whole answer, and either route accepts `max_tokens: 0` for the whole answer. For a split answer, follow `next` and join the page text before parsing the JSON. [Paging details](design/paged-answers.md)

Pass `action` as `list` or `show`, `id` for `show`, and optional `all` and `repo`. `--all` adds closed items. Each entry's `file` names its history file under `.legion/state/`, which tells the whole story. Finished milestones show task counts in the list when all their tasks have ended. Use `goals show <milestone-id>` for its tasks. Use `show <id> --all` for a filed item.

##### Track or park a request

Questions and reversible actions that change no code stay untracked. The Guardian tracks small changes and research as small requests. Legion gives each one its own number. A request that needs several tasks gets a milestone without a goal and follows the regular closing steps. Find both under **Without a goal** in `goals list`. The dashboard's Goals page lists milestones without a goal. The project page shows how many are open. The takeover brief names every open small request and any started standalone milestones, even when there is no current goal. It marks planned requests and shows up to 50 entries by default.

Say "Park better slug examples for later." The overseer saves what you asked for and why it waits in the same commit as the backlog item, and at the next planning discussion explains where it fits. Say "Pick up Better slug examples as a milestone" to create linked work, which keeps the parked words and why you parked them.

When planning or finishing a goal or milestone, a read-only member checks every open backlog item against the code, strategy and finished milestone records. The overseer verifies the findings and asks before marking a completed item done or dropping an obsolete one or linking ones already covered by a goal or milestone. History files keep the reason. See the [backlog sweep](../plugins/legion/skills/legion-overseer/references/roadmap.md#backlog-sweep).

##### Write, move or finish work

Strategy writes create, edit, move, reorder or finish work. A title is 1 to 60 characters on one line. Picking up a parked request creates linked work and removes the original in one commit. Writes run only in the main checkout, need a Guardian session with current base and place reads (a plain shell is refused with `open this repository through Legion`), and a finish, move or pick-up refuses to delete a file that is not saved in the last commit (`commit or restore <path> first`). Copy the whole tag map from the latest MCP reads. Extra tags are ignored. A write is refused if a guarded file has changed (`{}` only when the write touches no existing file and no order file; a missing order file needs its `none`). Follow the refusal's log hint when it gives one, and reread the affected work before retrying. [MCP action guide](../plugins/legion/skills/legion-overseer/references/strategy-writes.md)

**Create.** Supply the owner's shaped words as `intent`. The item and its editable Markdown companion commit together. The companion quotes the intent, followed by `item.reason` for a backlog item or `why` for a goal or milestone when supplied. For a small request, supply `intent` and leave both parents and the number out of `target`. A milestone can omit its goal. A task in a milestone takes the milestone and its plan number, plus the goal if it has one. Omit the ID, status and revision from `item`.

If a write stops partway or its commit fails, do not repeat it yet: follow the [stopped write rule](../plugins/legion/skills/legion-overseer/references/read-tools.md#stopped-write). With a clean state checkout and an intact or missing activity log, the next strategy call can rebuild a missing or unreadable tag record. If repair is still needed, follow the message. Read the affected items again before retrying a write.

**Descriptions.** Adding a goal, milestone or task requires `item.description`. Picking up a parked request requires `target.description`. Give one nonblank line of 1 to 200 characters about what the work brings. Goal reads show it when present, and `goals_write set` can add or update it. Backlog items use `item.reason`. The `intent` field supplies the owner's words for the Markdown companion.

**Milestone stage.** Read the stage in `data` from `legion goals list --json` or `legion goals show <id-or-title-part> --json`. On entering a stage, use `goals_write set` with the milestone ID, read revision and a `stage` from the [milestone flow](../plugins/legion/skills/legion-overseer/references/milestone-flow.md). Waiting and paused milestones retain their stage. Planned, done and dropped milestones have none.

**Move.** Send the item's ID, revision and requested status. Put source parent IDs in `item` to identify ambiguous work. You can echo the rest of the read item unchanged. To pause active work, send `item.pauseNote` with where it stopped and what comes next on one line of up to 200 characters. Legion clears the line and its time when the item leaves paused. Finish an item in its current place. To reparent a milestone, send the destination in `target.goalId` and omit `item.status` to keep its status. The milestone leaves its old order and enters the destination unordered. It keeps its task order. Parent IDs and revisions update, while milestone and task IDs stay fixed. [Move payload](../AI.md#dispatch-and-strategy)

**Finish.** Move to `done` with `item.result` (what came out and how it was checked), or to `dropped` with `why`. Each takes up to 1000 characters. If work inside is open, the refusal gives the whole list, revision and file tags. Settle running members. If the refusal points to a read, complete it before showing the owner its open work. After the owner agrees to drop the listed work, repeat with `force: true`, `why` and the revision and unchanged tags of the approved list. A changed folder gives a fresh list while work is still open. When nothing inside remains open, retry without `force`. Keep `why` for `dropped` and omit it for `done`. Tasks in milestones and milestones under goals stay in order with their outcome. Goals, milestones on their own and small requests move to history with everything inside in one commit. With the owner's approval, move a backlog item to `done` with where it was built or to `dropped` with the reason. The history file preserves why it was parked. Move any unexpected file out of the item folder or keep its words in the named companion before retrying.

#### Push check

Use the [Git attribution check](../plugins/legion/skills/legion-overseer/references/forge.md#check-commit-attribution) before pushing or writing a pull request description.

### Pairing Microsoft Teams

Follow the [setup guide](../plugins/legion/skills/legion-teams/references/connect.md) to add a bot to a private team of your own. In `legion`, open **Channels** → **Connect a channel** → **Microsoft Teams**. Enter a name and the bot's client ID, tenant ID and client secret, then select **Connect**. Post the six digits as a new message in General and confirm your name and team in Legion.

General covers **outside topics**. Each topic you add in Legion gets a Teams channel. Start a post for new work and reply in its thread to continue. [Writing and reactions](../plugins/legion/skills/legion-teams/references/formats.md)

### Pairing Telegram

In `legion`, open **Channels**, choose **Connect a channel** and select **Telegram**. The owner enters the name and the hidden Bot token field, selects **Connect**, sends the pairing code from a private chat with the bot and confirms the person and chat in Legion. The owner chooses a purpose for each topic. Use **Talk with a Guardian** for conversations, **Follow the work** for news or **Leave messages for a repository** for incoming letters. The service connects the bot and takes messages even when the Guardian's window is closed. [Setup and writing guide](../plugins/legion/skills/legion-telegram/SKILL.md)

The channel page shows the connection and delivery results. It also lets you send a test message or edit the command menu. Status, Limits and Inbox give short chat answers. You can also edit a message to one of these commands. In simple mode named topics rest and their order rights end. They come back when you switch to topics mode. Reopen the Telegram chat if it still shows the old tabs. To replace the token, open **Options**, select **Bot token**, and enter the new token. Legion checks it and saves it without a code if it belongs to the same bot. For another bot, connect a new channel. Read and answer the resulting letters from the Guardian's Inbox. A Guardian takes new talk letters before working on them. Legion puts 👀 on the message when the channel supports it. The Guardian can replace it with another emoji. When Post saves an edit as a letter, it includes the earlier text if it still has it. See [how edits affect orders](design/post.md#orders). Taking the current edit gives it its own sign. Still stickers arrive with their picture. Animated and video stickers arrive as text. Video notes and animations arrive as files. Your emoji on a Guardian message is shown when it next reads or takes a letter from that topic. Stickers and emoji alone carry no approval. Telegram plays an attached Ogg audio file as a voice message and receives other audio as a file. For voice transcription or spoken replies, see [legion-voice](../plugins/legion/skills/legion-voice/SKILL.md).

## Modes

One or more Guardians can oversee the same repository in several sessions. Each can plan, dispatch tasks and review results. A handoff belongs to the session and follows it across repositories. Each member does one task and reports back. The hook announces a Legion launch or member mode.

| Mode | When | What happens |
| --- | --- | --- |
| Member | The overseer started this process with `LEGION_ROLE=member` and `LEGION_TASK` | One task, local commits, a report and read-only attachments |
| Overseer | You open a Guardian session with `legion` | Attaches through `overseer`, reads the full base and place context, then reads the takeover brief once |
| Setup | You ask to set up orchestration | Creates the repo layout |
| Ad hoc | Anything else | Work in the tool's ordinary chat mode |

A session you start yourself is never a legion member.

### Resolve startup and turn-end notices

- **Installer or knowledge notice.** If startup asks you to run the Legion installer, install the missing prerequisite and reopen the session. With knowledge on and a hub present, the base context gives the hub index path and shows `Legion baseline <id> (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".` when it needs to import the shipped baseline.
- **Alternate home.** Legion passes its configured home to overseer accounts and members. Standalone hooks default to your login home. For a direct launch with an alternate `legion --home` installation, set `LEGION_HOME` to the same absolute path. Use the parent of `.legion` as `<home>`. Passing the data folder exits 1 and names its parent. [Account launcher and `legion run`](../DESIGN.md#accounts-and-legion-run)
- **Outstanding waits or results.** Claude Code `Stop`, Codex `Stop` and Copilot `agentStop` hold a turn once and name runs needing a wait or collection. A hold for collection also asks the Guardian to update its story and `## Needs you` afterward if they are out of date. When a window has closed a run in the current turn and every run of the Guardian is closed, the hook asks it to update its story or handoff if either still needs a save after its latest close. The overseer handles them without notifying the owner. A busy journal, heavy load or missing receipt can suppress the reminder. After a wait is killed, the reminder to wait can stay quiet for about 15 seconds. If Codex asks you to review the hooks, use `/hooks`.

### Take over a repository

1. Start a Guardian session with `legion` from any folder, or ask to start one in an open chat. `legion mcp overseer -p guardian <id>` starts a named Guardian from the shell. In an open chat, keep the call ID and short ID in any chat summary. Pass the call ID as `session` to the tools, including each context page. If you lose the call ID, use the short ID in `overseer` to continue the same session in a new conversation. The model calls `overseer` for the base and `context` for what this place adds. If the call ID is for a different launch, the model calls `overseer({})` to attach. If the tool is missing or still fails, the model reports it and stops Guardian work. Put `--home <home>` before `mcp` for an alternate launch home. Read the takeover brief once and repeat the reads after compaction.
2. The takeover brief uses the Guardian receipt and reads the selected place. Context and writes verify the calling Guardian session. If the base names an unreadable file, repair it as directed and read the base again before writes or dispatch. If a write names required context reads, make those calls, finish their pages and retry once.
3. Nothing takes over automatically. You can reopen the current conversation from the start page or by short session ID. [Takeover checks and stop rule](../plugins/legion/skills/legion-overseer/references/takeover.md#takeover-checks)

Read the base and place context in full at takeover, including after a resume and after context compaction, then recover current work from the takeover brief. Both MCP status views can return pages. Follow `next` and join the text before using the brief, or use `max_tokens: 0` for the whole view in one response. Read the full handoff through `context` with the short session ID if the preview is truncated. Reconcile it with the open dispatches. [Takeover steps](../plugins/legion/skills/legion-overseer/references/takeover.md) · [Paging details](design/paged-answers.md)

- **Context.** Repository mode, launch and routing, project file, scripts index, and the caller's handoff. The base includes owner and Guardian notes, the Guardian's name, duties and profile, the session's “Now” and short summaries of its Guardian's five latest other sessions. The place answer includes its notes and rules.
- **Work.** Strategy summary, active and unclosed dispatches, lesson candidates and launch account's saved usage. Truncated files have paths and partial collections have follow-up reads.
- **Letters.** Guardians use `inbox` to read letters and `inbox_write` to send, answer and manage work. Post can wake Claude Code, Codex and Copilot Guardian sessions opened by Legion. When a window misses a signal, letters wait in Inbox for the next turn. Answers go back to the Guardian or talk topic that sent the letter. The context shows up to five letters each for work you took, new letters and work held by other sessions. The first place read shows repository mail. Complete that read before using the letter tools on new repository mail. The context also shows what the owner's topics want, and a Guardian tells them with `inbox_write`. [Letter tools](../plugins/legion/skills/legion-overseer/references/inbox.md)

### Save a decision or route work

A Guardian session with a current base read can use `context_write` to save one line in the owner's words. The default scope, `repo`, saves a personal repository choice in the Legion home in Shared mode and in the inner workflow file in Private mode. Use `guardian` for a choice that follows only the current Guardian across repositories, `global` for a choice that follows all Guardians, `team` for the tracked workflow in Shared mode, or `knowledge` to queue a lesson candidate for Reflect. The `repo` and `team` scopes also require a current read for the place. Saving a note from a plain folder leaves it unsealed. A saved note keeps the session's affected read current if nothing else in that answer changed. Filing a candidate in the knowledge hub requires the owner's approval.

Use `-p override true` for an explicit owner override in the `repo` or `global` scope. It files the line under `## Overrides`. Put task requirements for members in the brief. A repeated line in the same section keeps its original date. The receipt gives the scope, file path and whether Legion saved or skipped the line. [Shared memory contract](../AI.md#shared-memory)

The overseer follows your recorded review preferences. Each review, including the milestone Judge, runs in a fresh member session. Where your notes leave the choice open, the overseer prefers an eligible account on another provider, then another account, then the account that did the work. Sharing that account needs no extra approval. The overseer reports when the same provider's model did the review. For the remaining choices, the overseer picks among eligible accounts by task, capacity and cost, and says which account it chose. Runs pass no model flag by default; a flag is passed only when owner notes name a model or allow a tier ([model tiers](../plugins/legion/skills/legion-overseer/references/task-loop.md#model-tiers)). See [default routing](../plugins/legion/skills/legion-overseer/references/task-loop.md#default-routing).

Foundry agents use one Azure endpoint per agent, such as `https://<resource>.cognitiveservices.azure.com`, and the owner's `az` login. For an explicit provider configuration request, use the matching account guide with values already supplied by the owner. Verify the saved mapping on the affected account. Use install when setup or repairs are pending. Model preferences for work remain in notes.

The tool's packaged skill supplies its provider configuration and standard mapping preference. Legion removes any temporary provider file when the launch ends, including when the tool fails to start.

Manage accounts through the account's tool skill. See the shared [terms](../plugins/legion/skills/legion-overseer/references/terms.md) for account actions and model preferences.

<a name="security-legion-runs-without-a-sandbox"></a>

## Member security

Before the first dispatch to a placement, the overseer explains the account's access, asks for consent and records approval or refusal in notes. Route work only to accounts you trust. Leave Legion unused to opt out.

- **Host access.** A local member uses your installed SDKs, PATH and tools. Its private one-commit checkout lives under `<home>/.legion/run/local/`. Include needed history in the brief and extra files in attachments. Choose **Limited** for all tools or, with **Custom**, for single ones on the Options page for the next local start, including a resume. Full access is the default. Containers and SSH workers use their placement's access.
- **Limited.** Members can write in the checkout, report and run temp folders and the shared NuGet, npm and uv caches, subject to the tool's restrictions. Legion uses its own Git folder to make an unsigned commit for remaining build changes after the process tree stops. If Legion cannot commit, copy the files out of the kept checkout without running Git there. You can remove the kept run folder after copying the files out. With Full access, members commit their own builds. Reviews need no commit. Limited helps prevent accidental writes. Use a container to isolate unknown code.

  A member that can read your files and use the network can still control Legion and write in your name. See the limits for [Codex](design/codex.md#limits), [Claude Code](design/claude-code.md#limits) and [Copilot CLI](design/copilot-cli.md#limits).
- **Assignment.** The overseer assigns a task. Legion uses the supplied worktree or prepares a checkout from the request. Members leave pushes and tool installation to the owner and report missing or incompatible tools. A member has the rights of the login running its coding tool.
- **Strategy access.** Members use no Legion commands or MCP tools. The turn-end hook and runner are internal entry points, and `mcp` returns its own refusal. The overseer attaches whole JSON dumps of the needed host records to the read-only inbox. Each session saves its own handoff. Strategy writes require a Guardian session and current reads of the base and the place.

### Limited on Linux

Legion leaves system packages to you. See the requirements for [Codex](design/codex.md#limits), [Claude Code](design/claude-code.md#limits) and [Copilot CLI](design/copilot-cli.md#limits).

### One run lifecycle

```mermaid
sequenceDiagram
    participant O as Overseer
    participant H as Legion host
    participant M as Member environment
    O->>H: Dispatch from a Guardian session with the repository context
    H->>H: Reserve target and start runner
    H->>M: Check account capacity
    H->>M: Stage inputs and start member
    M-->>H: Report progress and finish
    alt Container
        H->>M: Stop and confirm shutdown
        M-->>H: Copy sealed result to spool
    else SSH
        M-->>H: Download result sealed after shutdown
    else Local
        M-->>H: Read sealed result from local files
    end
    H->>H: Validate result and publish evidence
    opt Successful build without a stop or terminal limit hit
        H->>H: Verify commits and update clean target
    end
    O->>H: Read outcome, settle if needed, then close
```

#### Admission and execution

1. Supply a clean, attached linked worktree for a build in an existing checkout. Give a commit for a review. When you omit the worktree, Legion prepares a clean, detached checkout for a review or starts a build with an empty commit in `<report>.files/`. The dispatch receipt names the folder, and collected build files stay there. Keep the brief, report and other outputs beside the generated build folder. With a project, put the brief and report in `.legion/temp/` of the supplied worktree or the repository. Without a project, use an existing brief and an unused report path in existing directories reached without links. Choose a folder outside other Git repositories or name the repository. A frozen review can run only named, targeted, read-only checks allowed by its brief. A report-only brief permits no checks. You can supply a clean, detached worktree if you need to manage it yourself. Legion captures the target and reserves the worktree and outputs. Local admission moves leftover folders from settled and closed runs to the Legion home backup before reusing their paths. It refuses paths with links below the Legion home and preserves folders that may still be in use or needed for recovery.
2. Legion starts a detached runner and returns a receipt. The live account check runs after the runner claims the reservation. For Contained, the runner starts and inspects the fresh container before using it to probe the account or stage inputs. A failed inspection prevents member execution.
3. After the capacity check, the runner stages the admitted commit, brief and inbox in a fresh checkout. The brief asks members to read it to the end and tells reopened members they have a new task and brief. It then gives a member pack with fixed rules and no owner notes, repository text or host paths. Container members read the two required skills directly from the image. Local and SSH members load them by name. Members work from the checkout and supplied inputs and leave private owner state unread. Builds use the admitted target's Git author name and email. The checkout path derives from the host worktree so folder-based sessions can reopen there. A Copilot member also gets its run folder granted with `--add-dir`, so it can read the brief and inbox and write `out/` without a prompt. The runner attempts member start once and monitors the heartbeat.

Legion assigns a new session ID to each fresh local Copilot dispatch. To resume, use the earlier dispatch ID on the same account and worktree. For a generated build, omit the worktree again to reuse its folder. Give the resumed run a new ID, brief and report. Legion checks the account's session folder before starting the member and reopens that exact session. If the folder is missing, start a fresh dispatch.

To link a project dispatch to an open task or small request, run `legion mcp dispatch -p action link -p id <id> -p task_key <milestone-id>/<n>` from a Guardian session with current base and project context. You can link a run after it finishes or fails. The dashboard shows the task link after the next refresh.

#### Collection and import

Local results come from files on the host. For Contained, Legion confirms the container stopped, then copies the sealed result to a private spool. SSH downloads the size-limited archive sealed by the worker after confirmed shutdown. Goals and backlog writes can run during result transfer and cleanup. They share the repository guard with result publication, import and the activity entry.

- **Evidence.** The runner validates the sealed result and publishes available reports and stream tails. Reviewers leave the checkout and Git state unchanged. The result records whether the snapshot changed. If it did, the overseer rejects the report and any fallback. Closing a review removes a checkout Legion created if it is still clean and unchanged. Reports remain available, and close prints the checkout path if it needs inspection.
- **Builds.** Only a successful build with a result bundle can advance the clean admitted worktree on its original branch and commit. Legion verifies that the proposed tip descends from the admitted commit and checks changed paths. A retry can reuse a clean target already at the verified tip. A stop observed before the checkout write or a terminal limit hit prevents import. Dirty targets are refused with the dirty paths listed.
- **Failed or stopped builds.** When the build sealed commits, collection saves them beside the report as `<report>.<id>.unimported.bundle` (`<id>` is the dispatch ID) and leaves the target branch at its existing commit. `legion wait` prints the saved path on a separate `bundle:` line. The bundle comes from a failed member, so treat it as unchecked data. Open it in a throwaway clone that has the admitted commit, check it there with `git bundle verify "<bundle-path>"`, list its full refs with `git bundle list-heads "<bundle-path>"`, fetch each listed ref into a ref of its own and read `git log <admitted-commit>..<that-ref>` and the diff, and bring changes over only after that review, never into your working repository directly.
- **Other branches.** For builds where the member makes the commits, a successful import stores other local branches with new commits as `refs/legion/kept/<dispatch-id>/<branch>`. Collection prints one `kept: <ref> <commit>` line for each stored ref in the run log or on standard error through the shell bridge.
- **Settlement.** Worktree and output reservations last until settlement or owner-approved abandonment. Normal collection retains a valid tool session ID when available. For local Copilot, it retains the ID only after successful settlement, with no quota hit or stop and with any build import complete. Late collection leaves the session unavailable for resume. On Windows, collection can remove read-only files, directories and hardlinks in the private run folder. Existing names outside the run keep their attributes. Local run I/O errors include the affected path. Retry pending cleanup with `collect`.

Use `wait` and the `dispatch` tool's `progress`, `collect` and `close` actions across all placements. The exit codes for `wait` are 0 done, 1 failed, 2 unknown ID or usage error, 3 stopped, 4 lost and 5 pending or overdue.

### Member placement

[Antigravity CLI](design/antigravity.md#limits) runs fresh and continued tasks on this computer in Full access or Limited mode. Limited suits reviews and small edits. To continue a settled task, use its dispatch ID as `resume` with the same account and worktree. A missing or empty report fails the run even after exit 0. Check the result notice and report for refused actions.

Choose placement per account. A repository can use all three. Only local accounts can lead overseers. Foundry and custom programs use local placement. Claude Code, Codex and Copilot members run locally, in containers or on Windows, Linux and macOS SSH workers.

```mermaid
flowchart TD
    A{"Requires a local-only feature?"}
    A -->|Yes| L["Local account"]
    A -->|No| B{"Where should the member run?"}
    B -->|Host login| L
    B -->|Dedicated local container| C["Container account"]
    B -->|Dedicated worker login| S["SSH account"]
```

| Placement | Account setting (`worker`) | Checked before member execution |
| --- | --- | --- |
| Host | Omit or use `local` | Installed account launcher, minimum CLI version when required and Foundry sign-in if applicable |
| Container | `container` (packaged) or `container:<name>` | Tool support, local engine, image version, dedicated account mount and member UID |
| [SSH worker](#remote-workers) | Worker alias, or `ssh:<alias>` for aliases named `local` or `container` | Tool support on the worker's operating system, enrollment, login identity, stock account, minimum CLI version when required and protocol |

Account setup and dispatch use the same placement rules. A packaged CLI starts with local placement and must explicitly support containers or the SSH worker's operating system to run there. Run `legion remote deploy <alias>` to record a missing worker system before dispatch.

Owner placement rules (for example "all Windows testing goes to this worker") are saved with `context_write` and win over default routing. Before each dispatch the overseer matches the task's system, hardware, driver, tool and service needs to the account's placement. A Legion container is Linux without access to a host GPU. An SSH worker uses its recorded system. The overseer [confirms the CLI version before dispatch](#confirm-worker-cli-version).

The overseer uses saved repository observations first and runs a short, authorized read-only check only for a capability that remains unknown. It saves verified findings from probes and capability failures as dated observations tied to the placement. If capability, consent or limits conflict with your placement rule, it pauses and asks you. It can route to another eligible placement when no rule binds the work.

#### Prepare a container account

1. Put `docker` and `devcontainer` on PATH. Select a local engine via `DOCKER_HOST` or the Docker context, using a Unix socket or named pipe on this machine. Legion uses that endpoint for every call. It supplies its own Dev Container definition and ignores the repository's configuration.
2. If the Dev Container CLI is missing, the account-add plan can install it with npm after approval. If npm is also missing, install Node.js and put npm on PATH, then retry. Complete any Docker steps shown in the plan. Native Linux requires a UID 1000 login owning its writable dedicated folder and an engine without user namespace remapping.
3. Use a dedicated container account for Claude Code, Codex or Copilot. For the packaged image run `legion account add <tool> --container default`. Run the printed `legion account signin <id>` yourself from any directory. Sign-in uses the default image and the dedicated folder mounted at `/member/account`. For Copilot, run sign-in in your own terminal and answer the device-code login's storage prompt. Legion verifies the saved Copilot login in a fresh container and checks the same identity before quota or dispatch. For Claude and Codex, the container sign-in result reports whether the expected login file is present.
4. For Codex, sign-in writes `cli_auth_credentials_store = "file"` in a missing or empty `config.toml`. If Legion reports that an existing profile lacks that exact top-level value, set it above the first table header in the file Legion names, then retry. Approve any named environment in each dispatch repository. [Named container base](#named-container-base)

Legion checks for Claude and Codex login files without opening them. It verifies Copilot's signed-in account before checking quota or staging a dispatch. Status displays `Unknown` for a Copilot container account. It refuses links along the profile path and overlaps with the host checkout, worktree, Git directories, protected home data or other accounts. The account folder is the sole host mount. Sign-in, the dispatch quota check and the member use the tool's account folder variable to find that mount. Concurrent runs on separate targets use separate containers, share that folder and can reach the public network. A container run leaves the profile available to local dispatch.

#### Prepare the image and inspect the container

At first sign-in or dispatch, Legion builds the selected tool's Dockerfile over the default or approved base, then its fixed Dockerfile. The tool layer installs the detected host tool's Linux release, or latest if absent on the host. Codex uses the official bundle with command helpers. HTTP 404 falls back to the standalone CLI. Other archive or download errors stop the build.

Copilot container members need CLI 1.0.125 or later. To resume a member, the session folder must still exist in the account mount. See the [Copilot member design](../DESIGN.md#copilot-members).

Legion reuses default bases and verified final images with matching labels and a Legion tag for their exact image ID. If the request needs an image and a build is already in progress on the engine, Legion reports the wait and checks for a matching image when that build ends. You can cancel a start while it waits for the image. After a successful build, it asks Docker to remove older verified final images for the same tool and base family if they have only their Legion tag and no repository digests. Docker can retain images that a running or stopped container still uses.

The image includes skills, session-start hooks and their imports at `/opt/legion/plugin`. Legion requires an unprivileged member, `--cap-drop=ALL`, `--security-opt=no-new-privileges` and `--runtime=runc`. It refuses privileged mode, devices, ports, extra mounts, features, lifecycle commands, image volumes and an image entrypoint. Startup has 60 seconds. Inspection failure reports the reason and prevents the member from starting.

#### Stage inputs and check returned paths

Root protects the admitted commit and tree, brief, launch plan and optional read-only inbox. The guest owns its one-commit checkout and output. `LEGION_INBOX` points to supplied copies beside the checkout. Transfers are stoppable and fail after 30 seconds without read progress. After the last byte the guest has 900 seconds to finish staging.

A successful build can return checked commits from `legion-result`. Import refuses new ignored paths, changes under `.legion/`, added or changed symlinks, changed files with Git filters and paths with `~` followed by a digit in any component. [Private checkout inputs and outputs](../plugins/legion/skills/legion-member/references/task.md#private-checkout-members)

If the Contained checkout command fails, the run log records its exit code and any recognized error details from its last output.

#### Recover a container result

1. After settlement Legion removes the stopped container. The account mount persists. If interrupted or Docker cannot confirm stop, reservations remain. Bring the recorded engine online and run `legion mcp dispatch -p action collect -p id <id>` from a Guardian session with current base context and, for a named project, current repository context. A completed transfer can reuse the saved spool.
2. Retry unconfirmed removal with the same engine before updating or uninstalling. Repeating a dispatch ID and inputs returns the original receipt. The owner can approve `legion mcp dispatch -p action collect -p id <id> -p abandon true` for an indeterminate result. A later seal cannot revive it.
3. For permanent engine and container loss, confirm it from a host terminal with `legion forget-container <id> --engine-gone`. The runner must have exited and the startup or cleanup lock must be free. This clears physical cleanup. Settle any pending result from a spool with confirmed stop, or obtain owner approval to abandon it.

#### Named container base

To give a repository its own base, choose a name such as `analysis`. Start with a lowercase letter and use only lowercase letters, digits and hyphens. Windows device names such as `con` are reserved on every host. The name `default` selects Legion's packaged environment, recorded as `container` in account settings.

##### Review and lock the base

1. Use Docker in Linux container mode (switch Docker Desktop if needed). From the host repository, run `legion container lock <name>` in an interactive owner terminal. Running it approves the base. If `.legion/containers/<name>/` is absent, Legion shows the packaged base and copies it there as `Dockerfile`.
2. For a custom base, prepare the directory with a standard `Dockerfile` and build context, or put a pinned reference such as `registry.example/team/base@sha256:<64 lowercase hex digits>` in an `image` file. Review the context or verify the publisher and digest before locking. Build instructions and inherited `ONBUILD` actions can execute code, consume resources and reach services available to the builder.
3. Choose glibc Linux with Git, CA certificates, a POSIX shell, GNU timeout, useradd and UID 1000 available. Legion checks in a disposable container. A failed check names the missing prerequisite and keeps the previous approval. To change the base, edit the files and lock again.

Progress goes to stderr. The result is `Locked <name>: source sha256:<hash>, base sha256:<id>.` with complete digests. An unchanged, locally verified approval gives `skip: lock <name> (already done)`. If the approved base is missing locally, rerun the lock command to rebuild or resolve it.

##### Grant build and runtime variables

If your Dockerfile needs a host variable during the build, grant it by name with `--build-secret NAME`. For example, set `PACKAGE_TOKEN` on the host, run `legion container lock analysis --build-secret PACKAGE_TOKEN`, and use `RUN --mount=type=secret,id=PACKAGE_TOKEN,required=true` in the Dockerfile. Repeat the flag for each variable the build may read. Build code can read and copy any secret you grant it.

- **Runtime grants.** Repeat `--runtime-secret NAME` at lock time. Only names are needed then. Every lock replaces both grant lists. Include every grant you intend to keep. Omitting a flag clears its list.
- **Reserved names.** Legion refuses grants that conflict with image `ENV` or reserved launch controls. Both build and runtime checks ignore case and reserve names and grant prefixes declared by packaged CLI skills. Both lists reserve `PROGRAMFILES` because Docker receives the host variable on Windows for Buildx discovery. Individual names such as `GH_TOKEN` and `OPENAI_API_KEY` are eligible for grants.
- **Dispatch values.** Set each approved runtime variable in the dispatcher's environment. MCP must inherit them. Explicitly empty values are valid. The encoded map must fit in 64 KiB. Legion checks values before reservation and delivers them in memory at member start. Copilot's member environment drops names beginning with `COPILOT_`, `GH_` or `GITHUB_`. Collection after startup needs no values.
- **Exposure.** Build code can copy grants into files or logs. Members can read, copy or transmit runtime values. The base supplies binaries and environment variables. Legion checks keys against granted names and warns about potentially sensitive names.

##### Inspect approval and diagnose a refusal

Run `legion container info <name>` in the checkout to inspect without changing approval. For the packaged environment run `legion container info` or `legion container info default`. The report includes source, tool and fixed Dockerfile paths, current and recorded source hashes, approved base ID, current local images per tool and matching accounts.

- **Last line.** Look for `locked`, `changed` or `not locked`. An image marked `not built` has no current image to show. An entry marked `unavailable` means Legion could not read the source hash or check the image in Docker.
- **Missing source.** The review commit or lane supplies the member's code. The host repository supplies the environment definition. If missing, dispatch reports `This repository has no container environment <name>.`
- **Approval mismatch.** Before preparing the image Legion hashes the source and verifies the approved base ID on the selected engine. Changed source, missing approval or an unverifiable base gives `Review <name> and run legion container lock <name> again.` Changes to the packaged tool or Legion can rebuild the tool image from the same approved base.

##### Resume or collect on the recorded engine

Each dispatch uses the full image ID recorded at admission. If that image disappears before startup, start a fresh dispatch. On a fresh resume, Legion uses the recorded container selector and Docker destination, checks the current approval and reads the current runtime values. A changed account binding prevents resume. To collect a result, Legion uses the recorded engine and container even if the account settings or approval have since changed.

#### Contained risks

- **Account and network.** For additional isolation, use separate guest accounts for each repository and for reviews. Use their printed sign-in commands and revocable logins. Runs that share an account can renew its sign-in at the same time, and you may need to sign in again. Guest files can affect later runs, and links inside the folder are uninspected. Treat logs as sensitive. The guest can print or send credentials. Depending on host networking, the bridge can reach private services, the LAN, host gateway and metadata endpoints.
- **Builder and host.** Legion trusts host Git and Docker executables found by name. Host helpers inherit the runner's environment. Runtime software from the approved base can read the account login. The local daemon and host processes with your permissions can alter approvals or remove images.
- **Repeatability.** The lock records the source hash and full base ID on the selected engine. Relocking may resolve different downloads or packages. Pin dependencies when repeatability matters. A run already admitted stays bound to its full image ID.
- **Resource use.** Containers use Docker's standard `runc` runtime. Legion sets no container memory or process limits. Expanded bundles, logs and the output tar stream can exhaust host resources.
- **Returned code.** Review the imported diff before executing it on the host. Run member reviews in Contained. A refused import can leave unreferenced Git objects until Git prunes them. After settling a lost build, inspect the worktree before reuse because a runner can die mid-update.

## Remote workers

Use a dedicated, trusted standard login for a tool that supports [this placement](#member-placement). One Legion host and one SSH alias manage each worker login. A remote member can reach the worker login's tools, files, keys, account folders and other runs. Send only code and attachments suitable for that login.

### Set up a worker

1. On the machine running Legion, run `legion remote setup build-box` in your own terminal. Choose an alias that starts with a lowercase letter and uses lowercase letters, digits and hyphens. If another SSH config file already sets the alias's `HostName`, use that entry or choose another alias. Setup reuses your SSH key if it can sign in unattended or asks before creating one.
2. Choose the worker's system and dedicated login name. Run the line Legion prints in an administrator terminal on the worker. Review the worker script's plan, then bring its address and SSH host key fingerprint back to the terminal running Legion. [Windows](remote-windows.md), [Linux](remote-linux.md) and [macOS](remote-macos.md) have system-specific instructions and manual setup steps.
3. Approve the SSH config entry and accept OpenSSH's host key prompt only if the fingerprint matches. Setup tests the sign-in and prints the next command. Keep SSH startup files silent for non-interactive connections. Linux and macOS need `bash` and `curl` available to the login.
4. Continue with the [host checklist](#host-checklist) once setup reports that SSH works.

Legion prepares the worker with the standard login's rights. It puts uv and the Legion command in `~/.local/bin` and uses uv to install Python if needed. On Windows it installs MinGit under `~/.legion/tools/git` if Git is missing. Legion uses the official installer for the selected tool and puts the account profile and its Legion plugin under `~/.legion/agents/<id>`. The tools also write their own files elsewhere in the login's home.

Codex uses device authorization and stores its login in the worker profile. Legion configures a missing or empty Codex configuration for file storage. If the configuration already has content, set `cli_auth_credentials_store = "file"` at the top level before adding the account or signing in.

### Host checklist

1. Choose a tool that supports your worker’s system. Add a worker account with `legion account add <tool> --remote build-box` and use your exact SSH alias. Review the read-only preview and answer `y` once, or decline to get the command for later approval. [Supported placements](#member-placement)
2. Run the `legion account signin <id>` command printed under `Next: sign in to your account`. It opens sign-in on the worker for that account.
3. <a id="confirm-worker-cli-version"></a>After sign-in, the overseer checks the worker's last approved deploy result for the tool version and asks you if neither the result nor your saved answer gives it, with any answer or override you supply for that worker and tool valid until that worker's next deploy. From a Legion session, dispatch the first task on that account, wait for it to finish and collect the result. For a read-only check that reports the Git version or its error and leaves the checkout unchanged, use the [worker check brief](../plugins/legion/skills/legion-personalisation/references/worker-check.md).
4. To prepare or update the worker later, settle its runs, then run `legion remote deploy build-box` and approve the plan. See [Update or retry](#update-or-retry).
5. To retire the worker, settle its runs, remove its accounts while it is reachable and forget the enrollment. Remove its SSH alias from the host's config if you no longer need it. Then use the guide for your system to retire the worker login. See [Remove an account or replace enrollment](#remove-an-account-or-replace-enrollment).

### Update or retry

If add or deploy cannot connect and points to a missing SSH alias, run `legion remote setup <alias>` in your terminal, then retry the original command.

Settle open and uncollected runs first. For an abandoned run, delete its folder under `~/.legion/run/remote` on the worker once nothing runs there. Run `legion remote deploy build-box` and approve its plan once. It refreshes Legion and the account plugins and reruns the installers for the tools used by this machine's accounts on the worker. Before it previews, deploy compares this machine's accounts with the list from an enrolled worker on the same protocol and stops on any difference. The worker lists standard accounts, including incomplete ones, and leaves mismatched accounts off the list. For an account listed only on the worker, run `legion account add <tool> <id> --remote <alias>` to keep it. To drop it, add it first and then run `legion account remove <id>`. If an account is missing from the worker's list, check whether it still exists on the worker. If it does, restore it as a standard local account of the same tool in `~/.legion/agents/<id>`. If it is gone, run `legion account remove <id> --forget`. Then rerun deploy. The result shows version changes, a plugin refresh even when the version number is unchanged, and each installer that ran with the version it returned, or reports that the worker is current; when an installer ran, the result names what was refreshed instead. Legion on the main track is compared by version only. Use the same command to prepare a worker ahead of time. The default track is release. Pass `--ref main` for the main track. Add `--tool claude`, `--tool codex` or `--tool copilot` to include an installer explicitly, in any combination and order. Approved deploy and remote account add show a wait message if another operation holds the dispatch admission lock. They recheck the plan after the wait. New dispatches that reach admission on this computer wait while an approved deploy holds the lock. Finish or cancel any waiting deploy or remote account add before updating Legion. You can repeat an interrupted deploy.

On Linux and macOS, local setup and SSH deploy use GitHub's standalone Copilot installer with Bash and curl. It installs into `~/.local/bin` without prompting to edit shell profiles and keeps the caller's environment with GitHub tokens and the version override removed. The installer continues without checksum verification if its checksum file cannot be downloaded. When an npm copy is present, local accounts use the first Copilot on PATH with `~/.local/bin` as a fallback, SSH workers search `~/.local/bin` first, and Legion updates only the standalone copy. On Windows, Legion verifies the official Copilot ZIP's SHA-256 digest and installs it under `~/.legion/tools/copilot` without administrator rights. Deploy refreshes that copy and checks its version. Approve the deploy plan to install the CLI. Run `legion remote deploy <alias> --tool copilot` to prepare the worker.

Normal SSH operations require Legion exchange protocol 5 on both machines. Remote add and deploy check the worker identity before showing a plan, even if the worker runs an older Legion or has no Legion launcher. Approved preparation checks it again before writing to the worker. If the worker reports a newer protocol, update Legion on this machine first.

If SSH reports a connection timeout, check network reachability, the firewall and the SSH service on the worker. For other connection failures, check the `Host` entry in your SSH config and make sure `ssh <alias>` connects without a prompt. If a worker step does not answer in time, run the same command again. If preparation timed out or was interrupted, the worker may still be finishing. Wait a few minutes, then run the same command to get a fresh plan and approve it again. A repeat of an add with no account ID looks for the account already registered on the worker. If its ID is available on this machine, the plan offers to finish the account or record it locally if it is ready. If only sign-in was interrupted, repeat `legion account signin <id>`. If the first task is still awaiting collection, use `legion mcp dispatch -p action collect -p id <id>` with the run ID.

#### Resolve an SSH configuration refusal

Legion checks effective configuration with `ssh -G` after applying its fixed options. Interactive sign-in uses the same checks. If Legion names a setting in a refusal, check both the host entry and the system-wide SSH config.

- Remove `SetEnv`, `LocalCommand`, and any local, remote or dynamic forwarding still listed after Legion applies its options.
- Keep the standard `SendEnv LANG LC_*` setting if present. Legion leaves those locale variables out of SSH's environment. Remove any other `SendEnv` patterns for the worker.

A first plugin install on the worker can take several minutes, so adding an account waits up to 15 minutes for the worker's answer. If the wait ends first, Legion names the account ID; run the same `legion account add` command with that ID to finish it.

#### Remove an account or replace enrollment

When you remove a remote account, settle its runs first, then run `legion account remove <id>`. Its folder stays on the worker. Legion clears a saved identity pin before contacting the worker and stops if the pin cannot be removed. If the worker refuses removal, Legion keeps the host record. If the connection fails or the host key is not trusted, Legion keeps the host record so a repeat can finish the removal once the worker answers. If removal fails during the worker step and Legion keeps the account, its next required login check reports a missing pin until you sign in again. If the worker was never fully prepared (for example after an interrupted deploy), removal asks you to run `legion remote deploy <alias>` first. For a worker that is lost for good, reinstalled, or otherwise refusing, `legion account remove <id> --forget` drops the host record and leaves the account set up on the worker; it still refuses while the account has unsettled runs. If the enrollment record is missing, Legion leaves any pin whose binding it cannot determine. To rename a remote account, remove it and add it with the desired ID.

After removing the accounts, run `legion remote remove build-box` to forget the enrollment on this machine. This leaves the worker files and identity in place. Before adding that login again, even from this machine with the same alias, delete `~/.legion/run/remote/identity` on the worker once no Legion host or alias is using it. If an alias reaches a different machine or login, settle its runs and replace the enrollment. Host setup and update skip remote accounts.

### Run and check progress

The worker starts from the admitted commit and tree on a fresh shallow `legion-result` branch. Supply needed history in the brief. The overseer, channels and journal stay on the host.

- **Start.** The host runner stages inputs and attempts start once. The worker supervisor advances a heartbeat counter about once a minute. After 15 consecutive minutes without advancement, the host marks the run `lost`. Reconciliation also detects a missing host runner independently.
- **Wait.** Estimates are optional and only affect the `overdue` label in `wait`. `legion wait` reads the host journal without contacting the worker.
- **Progress.** The `progress` action reads the latest available 64 KiB and reports skipped bytes while the worker still holds the run folder.

#### Confirm shutdown before sealing

- **Windows.** The job object must report zero active processes. An SSH job preventing breakaway causes a failed start.
- **Linux.** The supervisor adopts and reaps descendants.
- **macOS.** The supervisor checks the process group and looks for descendants on every shutdown step while it still tracks processes. A child leaving the group through a parent that exits between samples can escape detection.

The worker seals output only after its supervisor confirms shutdown. If the supervisor cannot confirm shutdown, including when a permission error prevents observing a tracked process, the result remains unsettled.

### Collect a remote result

The runner normally collects automatically. For an unsettled run, run `legion mcp dispatch -p action collect -p id <id>` from a Guardian session with current base context and, for a named project, current repository context. If the run has a repository, open it through Legion when you are in a plain shell.

On success, read `data.state` and `data.message` in the JSON reply.

| State | Meaning |
| --- | --- |
| `settled` | Settlement and cleanup are complete. |
| `abandoned` | The owner gave up the result and the reservations were released. |
| `unreachable` | The worker could not be reached or the Docker stop or cleanup could not be confirmed. Keep the reservations and retry after recovery. |
| `active` | The run is still active or another call is collecting it. Keep the reservations and wait before retrying. |

A refusal or publication failure returns exit 1 with the reason in `error.message`.

#### Settle the result and resume

- A lost run recovered later can become `done` or `failed`. `collected later` and any details from the result, including quota errors, replace the lost-run message. A stopped run keeps its state and reason. Late collection of either outcome leaves the session unavailable for resume.
- A stop observed before checkout write publishes available sealed diagnostics and preserves the branch, even for a successful sealed build. A normally collected session can resume on the same account, tool, worker identity and worker checkout path.
- SSH admission checks and reserves all output paths, including `<log>.member-stdout` and `<log>.member-stderr`. The reservations last through settlement. For Claude, collection also publishes the member stdout tail to the fallback path shown by `legion wait`.

#### Retry failed publication or import

1. Legion validates the sealed archive. It publishes output files by atomic hard link into absent destinations. Identical existing bytes can be reused. Move conflicting files aside and retry. Also move aside any unexpected files preserved in the publication staging directory.
2. Legion checks eligible build commits before import. If the admitted target is dirty, inspect the listed paths and preserve needed edits before restoring a clean checkout. A clean checkout already at the checked result tip is reused.
3. After the outcome is recorded, a cleanup retry only discards the worker's run folder and clears the remaining obligation.

#### Abandon an unrecoverable result

Obtain the owner's approval for `legion mcp dispatch -p action collect -p id <id> -p abandon true`. If stop reports a sealed result and the run's repository and target folders exist, Legion directs you to collect it. If the run's repository or a target folder is missing, Legion records the abandonment, releases the reservations and reports `remote cleanup not confirmed`. The sealed copy stays on the worker for manual recovery. For an unsealed run, Legion attempts discard if stop answered.

Abandonment is final even if the worker later seals a result. If cleanup is unconfirmed, you may need to remove the named run's files on the worker. Close the dispatch with the `close` action.

## Files and folders

### Find a home setting or installed tool

These paths belong to the selected home and sit outside the code repository's history.

| Purpose | Location |
| --- | --- |
| Owner settings and notes | `~/.legion/configuration/` |
| Guardian name and duties | `~/.legion/guardians/<id>/guardian.json` |
| Guardian profile | `~/.legion/guardians/<id>/profile.md` |
| Guardian notes | `~/.legion/guardians/<id>/notes.md` |
| Account profiles, including copies | `~/.legion/agents/<id>/` |
| Legion uv tool and command | `uv tool dir` and `uv tool dir --bin` |
| Portable prerequisites | `~/.legion/tools/<tool>/` |
| Optional llm-wiki hub | `~/.legion/knowledge/` |

### Find a session or local working file

| Purpose | Location outside repository history |
| --- | --- |
| Running sessions and stop file | `~/.legion/run/` |
| Windows command replacement or removal log | `~/.legion/temp/uv-tool.log` |
| Product specs | The repository's design home, named by the Design choice in `workflow.md` |
| Local plans | `<repo>/.legion/docs/plans/` |
| Scratch files | `<repo>/.legion/temp/` |

### Locate tracked repository state

Private keeps these files in the inner `.legion/.git`, with an outer ignore local to Git and shared across worktrees. Shared uses the code repository's history, `.gitignore` and rules file. Dismiss takes the repository guard in the code repository's Git directory, before removing files. [Repository layout](../plugins/legion/skills/legion-overseer/references/layout.md)

| Purpose | Location |
| --- | --- |
| Workflow settings | `<repo>/.legion/configuration/` (`project.json`, `workflow.md`) |
| Repository scripts and index | `<repo>/.legion/scripts/`, `index.md` |
| Session handoff | `<home>/.legion/sessions/<short id>/handoff.md` |
| Strategy and receipts | `<repo>/.legion/state/goals/`, `backlog/`, `history/` |

A session saves its complete handoff through `overseer` with the `tags` from its handoff read. If the file changed, Legion gives the call to read it again so the Guardian can combine both sets of changes and save with the new tag. The first line is `## Now`, and that section uses up to 1 KiB including the heading and must close any code fences. Legion saves up to 1 MiB of UTF-8. To repair a damaged handoff, the Guardian reads the available text and uses its tag to save a replacement. A handoff records branch and base, current activity, running workers, next action, decisions and evidence. The takeover brief follows the calling session's handoff across folders.

Each strategy item is a JSON file. Goals, milestones and backlog items have editable Markdown companions, and a task has one when the owner's words were kept. Sibling order is in `order.json`. Each closed item leaves one file, `history/<YYYYMMDD-HHMM>-<kind>[-<slug>].md`, with `-2`, `-3` for a taken name; rows in the yearly tables of earlier releases stay readable. See [strategy commands and tools](#strategy-commands-and-tools) to find it.

## Knowledge baseline

### Enable knowledge and protect the hub

Run `legion install --knowledge` to enable knowledge or `legion install --no-knowledge` to turn it off. Omit both flags to keep the saved choice. Status shows **Knowledge** as `off` after you turn it off. `--yes` applies an approved plan without prompting. An unchanged hub and accounts with the pinned llm-wiki plugin enabled show `already done`. Disabling after opt-in lists the pending llm-wiki removals by account and reports accounts whose removal is already done. If a removal fails, knowledge stays on. Fix or remove the account named in the failure, then run `legion install --no-knowledge` again. Disabling keeps the hub, notes and pointer. Turning knowledge off before any opt-in preserves manual installs.

- **Version control.** For a new hub or an existing non-repository, install runs `git init`, ignores `.sessions/` in `.gitignore` and makes the first commit. An existing repository is preserved. A repeat prints `skip: knowledge hub (already done)`.
- **Identity.** The commit uses your Git identity or a repository-only `legion` / `legion@localhost` fallback. With no Git, install reports it and continues. JSON status identifies hubs outside Git.
- **Repair during update.** Update can finish the first commit and restore a missing llm-wiki pointer. It preserves a pointer to another hub. A failed Git step reports the operation, exit code and retry hint.

### Import the shipped checkpoint

1. With knowledge enabled, the overseer uses the wiki plugin to verify the public checkpoint. It skips checkpoints already active or failing verification. A blocked import remains pending.
2. Use the installed wiki skill to import and compile a verified new checkpoint into `legion-baseline-<12 hex>` and archive the previous active baseline if present. Then record the new topic in `<hub>/.legion-baseline.json`. Sessions can read it as Markdown.

### Apply methods and contribute a lesson

The overseer consults the hub before planning and when a failure looks familiar. During planning, backlog entry and milestone naming or startup, it checks the method index, reads applicable methods and makes their instructions concrete. The baseline includes Milestone finalisation, Repository Topology, Documentation Stratification, Constructive Dissent and System Coherence.

Members use note text supplied with their task. They report missing excerpts to the overseer.

- **Precedence.** Your notes and topics take priority within their stated scope. The baseline fills gaps. For conflicts the overseer cites both and identifies the applicable lesson.
- **Dissent.** The overseer places one `LEGION WARNING GATE - Constructive Dissent` at the start of its reply. Work continues and the owner decides. Members report material discoveries with evidence and consequence in ordinary prose. [How Guardians set gates apart](../plugins/legion/skills/legion-overseer/references/communication.md#gate-format)
- **Reflection.** When a milestone ends, the overseer proposes a lesson only when it would change work in any project. Most milestones yield none. It shows the knowledge gate separately and files the lesson only on approval. Skill rules and closing prompts also work with knowledge disabled.
- **Public contributions.** Review the public rewrite, exact diff and destination. With your approval, the overseer opens a pull request under `docs/knowledge-sources/legion-baseline/`. [Knowledge skill](../plugins/legion/skills/legion-knowledge/SKILL.md)

### Move knowledge

The overseer explains both ways when asked and acts only after the owner's yes.

- **Whole hub, same owner:** the hub is a git repository (setup creates it). Push it to a private remote and clone it as the hub on the other machine. Never push it to a public remote.
- **Checkpoint, another person or project.** Ask the wiki skill to create a sealed bundle in a repository after a privacy scan, for a private, team or public audience. The recipient uses the wiki skill to import it as source evidence and keeps their own articles.

## Skills

| Skill | Job |
| --- | --- |
| `legion-personalisation` | Owner-side settings for accounts, routing, channels and projects |
| `legion-overseer` | Owner-side orchestration, including setup and dismissal, repo layout, scripts index, rules-file block, takeover, milestone flow, task loop, reviews and handoff |
| `legion-member` | The working agent's brief, evidence and report |
| `legion-knowledge` | Consult and grow the cross-project wiki |
| `legion-teams` | Connect a private Microsoft Teams team and exchange messages in topic channels |
| `legion-telegram` | Set up Telegram and use it to send and receive messages |
| `legion-voice` | Recommend offline voice recognition and spoken replies |
| `legion-agy` | Register one Antigravity account, check group quotas and run local members |
| `legion-claude`, `legion-codex`, `legion-copilot` | Run each CLI, check its limits, add or rename accounts |

## Works with method skills

legion decides who does the work, where, and where the record lives. How one piece of work is done (brainstorming, planning, test-driven development, debugging, code review) comes from the method skills you have installed, such as superpowers. The repo rules block that repository setup adds sends tasks to your legion accounts and plans to the repo's configured paths.

To try Legion on Linux with real accounts without touching your own setup, use the [usage playground](../tests/playground/README.md#usage-run-with-real-accounts).

License: [MIT](../LICENSE).
