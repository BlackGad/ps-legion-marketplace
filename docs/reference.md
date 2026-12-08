# Technical reference

Installer options, CLI guides and repository details for power users.

The Windows and POSIX bootstraps select `legion install`, `legion update` or `legion uninstall` from their options. [Installer parameters](#installer-parameters) maps the spellings.

## Requirements

- [uv](https://docs.astral.sh/uv/) on every machine. Legion runs through uv with Python 3.12.4 or newer.
- On Windows: the built-in Windows PowerShell 5.1 (or PowerShell 7) to start the bootstrap.
- On macOS and Linux: `sh`, `curl` and `tar`.
- At least one of: Claude Code, Codex CLI, Copilot CLI.

## Install

The install one-liners are in the [README](../README.md#quick-start). The bootstrap uses the release track by default. Use `-Ref main` or `--main` to follow main. Install can skip an older enabled plugin, so run an update to refresh it.

If uv is missing, the bootstrap offers to install it before Legion shows its plan. The bootstrap asks separately before downloading missing Python with uv. It downloads uv over HTTPS and checks the archive against its published SHA-256 digest. After the prerequisite checks, both bootstraps print `Preparing legion (first run can take a minute)...`. `-DryRun` (`--dry-run`) skips the notice and reports missing prerequisites without installing them. POSIX needs no sudo.

The install plan names the marketplace source. See [plan approval and results](#first-run). Use `-Yes` for the PowerShell bootstrap or `sh -s -- --yes` for the piped POSIX bootstrap to approve the questions in advance. For a POSIX bootstrap with a directly supplied yes or no, run the script from a file so its stdin can carry the answer.

Install and setup can add the Legion command to PATH with the same approval. If Legion is unavailable in the current terminal, open a new terminal first. Add the uv tool folder named in the result only if the command is still unavailable. Update leaves PATH alone and says `Nothing to do. Legion is already up to date.` when there are no changes.

By default, the script installs legion for every installed coding CLI, using the targets below. If none is installed, it says so and prints each CLI's install hint; add an account with `legion add <tool>`, which installs the CLI. Repeated runs skip completed steps and preserve hook approval.

### Install and update targets

Install, update and uninstall cover stock CLI folders (`~/.claude`, `~/.codex`, `~/.copilot`) for commands on PATH and accounts recorded in personalisation.

- Install skips completed steps. Update refreshes installed copies, including disabled ones, and installs missing copies. Installation can create missing account folders.
- Install and uninstall show skipped targets as `already done`. A plan with no work prints `Nothing to do`. A failed target appears as `failed: <reason>` in the results table, and other targets continue. Their dry runs show the commands and end with `Nothing changed (dry run).`
- For install and update, a registered target whose command is missing reports the failed target. Uninstall reports that it skips folders whose command is missing.
- The bootstrap one-liners for update and uninstall are in [installer parameters](#installer-parameters). Run `legion` in the repository afterward to load the updated skills.
- One update covers registered accounts and outlanders. It shows progress and one final result. On Windows, a scheduled command replacement reports the log path to check before restarting.


### Running sessions and the stop event

Updates and uninstall stop running Legion sessions in the selected home. Uninstall and purge first reconcile dispatches and refuse if any are active. Save your work, close Legion, run `legion update` in a terminal, then run `legion` in your repository. A Windows update started from a registered session refuses before making changes. If a Windows update or uninstall schedules command replacement or removal, check the reported log at `<home>/.legion/temp/uv-tool.log` for the result before restarting. `legion status` can also report a failed command operation. If Legion reports sessions still running or locked files, close those sessions and retry from a separate terminal. Use the handoff to resume or rerun stopped work.

Update shows progress before planning, each slow check and each applicable change. A dry run shows the checks and plan. Each tool command has three minutes by default. On timeout, the result identifies what could not finish. If the update ends incomplete, earlier steps may have succeeded. Run `legion update` again.

When knowledge is enabled, update can finish setting up the knowledge hub, including its first Git commit when Git is available and a missing llm-wiki pointer. It keeps an existing pointer to another hub. If a Git step fails during hub setup, update shows the operation, exit code and a retry hint.

<<<<<<< HEAD
### Overseer self-update

After approval, a Legion-launched overseer with the lease and a saved handoff can run `legion update --self --yes` from its repository. Close other Legion sessions first. The command first prints `Checking installed tools for changes...` and one `checked:` line per finished probe. The check stops after about 90 seconds in total (a catalog download can add its own short limit) with `timed out while checking for changes` and leaves the overseer running. Before queuing the update, Legion checks the saved launch, the registered launcher and the token file for any saved channel it can still reconnect. For Copilot, get the current conversation ID with `/session id` and pass `--session-id <id>`. A current installation leaves the overseer running. After updating, Legion resumes the conversation with the saved Guardian and account if the repository still names that Guardian. It drops a saved channel that has disappeared, changed owner or become unsupported. The overseer reports the result on connected channels. If relaunch fails, check the repository's `.legion/temp/self-update.log`, open Legion there in a terminal and read the saved handoff. Legion asks which Guardian to assign if the repository has none. The log records each update stage and includes the command, exit code and last output lines for a command failure.

On Windows, the session reopens in a new Windows Terminal tab when `wt` is on PATH and the tab arguments contain no semicolons. Legion uses a minimized console if it skips Windows Terminal, cannot start `wt`, or receives a nonzero exit code from it. If `wt` exits successfully and the tab never acknowledges startup, the request times out and the current overseer stays open. The update worker gives each update command three minutes and restores the previous command if the uv replacement fails. Success means the relaunched overseer took the lease within 90 seconds. The worker reports startup failures locally and attempts to notify the Guardian through its saved channel if it still owns that channel. Worker start-up errors go to `<home>/.legion/temp/self-update.err`.
=======
MCP servers and `legion run` wrappers register their process IDs in `<home>/.legion/run/` and check for the stop file about once a second. Update and uninstall signal registered sessions in that home, exempt the caller and its ancestors, and wait up to 30 seconds. Before approval, the update plan names each active dispatch, its account, and when it started. An approved update uses the journal to include starting and running dispatches with a recorded runner identity in the wait. After the wait, Legion records `stopped` with the reason `force-stopped by legion update` before attempting to end surviving runner trees whose process ID and creation time match the journal, including unregistered runners. An unsettled result keeps its worktree reserved until `legion collect <id>` clears it. If other registered sessions are still running, Legion clears the stop file and stops before replacing the command. A stop file left by an interrupted run expires after ten minutes. On Windows, the helper that replaces or removes the command waits up to 60 seconds for the executable to be released.
>>>>>>> main

### Installer parameters

For macOS and Linux shell options, put arguments after `sh -s --`:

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

Update, uninstall and purge with the PowerShell bootstrap, for example when the `legion` command is unavailable:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Update
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall -Purge
```

`-Source <source>` in PowerShell and `--source <source>` in the POSIX bootstrap select a GitHub marketplace or a local checkout for install and update. The default is `BlackGad/ps-legion-marketplace`. To test a checkout on Linux, run `sh /work/legion/install.sh --source /work/legion`. Legion applies changes to an explicitly selected checkout even when its version stays the same. A repeat with identical contents and registrations does no work. `-HomeRoot <folder>` uses that folder as the home for `~/.legion` and the files the installer writes, for a test or an alternate home; the default is your real home. `-Ref release|main` picks the track (default `release`, the `stable` branch). To follow `main`, add `-Ref main` to the install line; to switch tracks, select the desired source and ref explicitly. The catalog comes from the bundled `tools.json` for the default source on the release track, and from the remote `tools.json` of the chosen source and branch otherwise (`-Ref main` included); a local checkout as source uses its own file. Remote dry runs read it once.

Run `legion add <tool> [--id <id>] [--worker local|container|<ssh-name>]` from any directory. Omit the worker for a local account. Use `--worker container` for Docker or `--worker <ssh-name>` for SSH (`ssh:local` or `ssh:container` for an alias with a reserved name). Legion prints the selected ID, checks it at both ends for SSH, and asks once before applying a changing plan. To adopt a matching account on an SSH worker, supply its ID. Legion checks that the stock tool is on PATH for SSH sessions before recording the account. When applying from a separate invocation, run the printed apply command with its selected ID and approval code. If an add fails, run the printed retry command. When a container account's folder is occupied, Legion leaves it in place and uses a fresh ID in the retry command for the same home. The last line of a successful add tells you how to sign in.

A local add installs a missing stock tool and configures the requested profile under `~/.legion/agents/<id>`, including Legion and the knowledge plugin when enabled. Run the printed command once to sign in, then start the overseer with `legion --account <id>` or `legion pick`. Local accounts can also use Foundry or a registered custom program. Add works while an overseer session is running. Use explicit setup or update for command, PATH and whole-home repairs.

Use `--worker container` for a stock Claude Code or Codex account in a local container. Add shows missing Docker and Dev Container CLI prerequisites with the applicable commands. Complete any owner steps for elevated installs, permissions or a restart, then preview add again. With your approval, Legion runs the remaining installers listed in the plan before it prepares the account. Run the final `legion worker signin container --account <id>` command yourself. It opens the tool in Legion's stock image with the dedicated account folder mounted at `/member/account`. The login stays in that folder. No repository is needed until dispatch, when Legion checks the repository's approved toolchain. A failed sign-in can be retried directly. On native Linux, use a UID 1000 login with a dedicated folder it owns and can write, and a Docker engine without user namespace remapping. [Container accounts and recipes](#member-placement)

For Codex, Legion writes `cli_auth_credentials_store = "file"` when the dedicated profile's `config.toml` is missing or empty. If the file already contains settings, sign-in accepts that top-level value. If it is missing or differs, set the line above the first table header in the file Legion names, then run the printed sign-in command again.

### Version checks and catalog revisions

Run `legion update --check` to compare the installed version with the published release on the `stable` branch. `--force` refreshes the result in `~/.legion/temp/update.json` and reports check failures. The check leaves the installation untouched. An update follows the registered track unless you select a different one.

With knowledge enabled, update reports accounts whose tools are absent from the selected catalog and continues checking the other targets. A preview with any failed checks exits with an error.

### Tools catalog

Three files describe the tools legion knows:

- `plugins/legion/tools.json` lists the supported coding CLIs (claude, codex, copilot): how to find each one, its account folder variable and its plugin and hook commands. It is generated from each tool skill's `tool.json`, never edited by hand.
- `plugins/legion/helpers.json` lists the helper programs `legion tool install --tool <id>` can install, such as git or node, with their checks and download steps.
- `tools/generate.py` rewrites `tools.json` and the editor schemas. Run it after changing a `tool.json`.

### Prerequisites and CLI guides

For optional prerequisite hints, use `legion tool install --tool <helper-id>`. Add `--yes` only after choosing to install. See [repository helper sources and approval policy](../plugins/legion/skills/legion-repository/references/tools.md).

Use the dedicated tool guides for CLI installation, account setup, plugin commands, and provider limitations:

- Claude Code: [installation](../plugins/legion/skills/legion-claude/references/install.md), [accounts](../plugins/legion/skills/legion-claude/references/accounts.md), [plugins and hooks](../plugins/legion/skills/legion-claude/references/plugins.md).
- Codex CLI: [installation](../plugins/legion/skills/legion-codex/references/install.md), [accounts](../plugins/legion/skills/legion-codex/references/accounts.md), [plugins and hook trust](../plugins/legion/skills/legion-codex/references/plugins.md).
- Copilot CLI: [installation and plugin commands](../plugins/legion/skills/legion-copilot/references/install.md), [accounts](../plugins/legion/skills/legion-copilot/references/accounts.md).

### Manual CLI installation

Run these in the selected account's environment. Setup normally installs legion before login. The linked tool guides cover account selection and hook approval.

Claude Code:

```text
claude plugin marketplace add BlackGad/ps-legion-marketplace#stable
claude plugin install legion@ps-legion-marketplace
```

Codex CLI:

```text
codex plugin marketplace add BlackGad/ps-legion-marketplace --ref stable
codex plugin add legion@ps-legion-marketplace
```

Copilot CLI:

```text
copilot plugin marketplace add BlackGad/ps-legion-marketplace#stable
copilot plugin install legion@ps-legion-marketplace
```

Codex hooks need one-time trust through `/hooks` in the selected account. Reinstalling preserves trust. Codex updates refresh all Git marketplaces in that account, including unrelated ones.

## Uninstall

Run `legion uninstall`, or say "Uninstall legion". Uninstall then install is an upgrade: your settings, notes and account folders stay in place. The bootstrap one-liners are in [installer parameters](#installer-parameters).

Uninstall previews the removal plan, asks `Apply? [y/N]`, prints progress, and ends with a results table and a result line. Use `--yes` to approve the plan or `--dry-run` to preview it. Uninstall, purge and their dry runs name any starting or running dispatches after reconciliation and exit 1. Let those dispatches finish before retrying. If a removal target fails, the other targets continue and the command exits 1 after the table. Uninstall waits for registered Legion sessions outside the calling session and their Windows launchers, removes the plugins and marketplaces through each CLI, then removes the `legion` command on macOS and Linux or schedules its removal on Windows. If the bootstrap downloads uv for uninstall, it uses a temporary copy that stays available to the removal helper after the bootstrap exits. Your settings, notes, account folders, logins, repositories, CLIs and uv stay, along with uv's PATH entry. See [running sessions and recovery](#running-sessions-and-the-stop-event).

Setup also puts the knowledge hub under git so a bad compile or a mistake can be undone: a new hub, or an existing hub that is not a repository, gets `git init`, a `.gitignore` with `.sessions/` and one first commit (a repeat prints `skip: knowledge hub git repository (already done)`; a hub that already is a repository is left alone). The commit uses your own git identity, or `legion` / `legion@localhost` for that repository only when none is set; the global config is never changed. Without git, setup prints one line and continues. `legion status` says when the hub is not a repository.

When knowledge is enabled, uninstall also removes the llm-wiki plugin and marketplace from the registered accounts and keeps the hub and its pointer. Legion manages llm-wiki only in accounts. Outlanders keep any manual wiki installs.

For a full removal, run `legion uninstall --purge` or use `-Purge` in the PowerShell bootstrap or `--purge` in the POSIX bootstrap. Purge also removes recorded portable-tool entries from the user PATH and deletes `~/.legion`, including settings, notes, account folders, Legion-made logins and the footprint index, after the uv uninstall succeeds or when the command is already absent. On Windows the deletion is scheduled. Purge does not link to a log it deletes. If a hub exists at `~/.legion/knowledge`, purge asks separately whether to delete it. `--yes` and `-Yes` approve only the plan. Declining or closing input at the hub question keeps the hub. Outlander folders and repositories stay. Stock CLIs manage their own plugin caches, so cache directories in the standard CLI folders can remain after purge. To repeat removal after the `legion` command is gone, use the bootstrap with its uninstall or purge option.

## First run

Owner files are `~/.legion/configuration/personalisation.json` and `~/.legion/configuration/notes.md`.

Run `legion validate` to check your home settings and Guardian profiles, along with `.legion/configuration/project.json` when it exists in the current Git repository. Each Guardian directory needs a lowercase ID and a `profile.md` file. Validation also names any channel whose owner has no usable profile in that home. It also prints the same stray bot-token warnings as `legion status`; they never change the result. Legion uses the session home (`LEGION_HOME`) or your login home. To choose the home explicitly, run `legion --home <folder> validate`.

The footprint index is `~/.legion/footprints.json`. It records what legion needs to find again: the user PATH entries of the portable tools it installs.

After installing legion, ask any tool to add accounts, or run setup from a clone or installed plugin folder:

```text
legion add claude
```

Install, update, uninstall, setup and `legion add` show their plans and ask `Apply? [y/N]` once when the plan needs approval. Answer `y` in the terminal or pipe a yes into the command. Pressing Enter or closing input declines. Use `--yes` when you have already approved the plan. Update ends with one result line. The other commands show target results in a table.

After the installed version changes, Legion checks for pending setup work when you launch the overseer, run `legion status` for text output, run `legion setup` or add an account. It shows a Finish plan only when work is pending and applies steps that need no new approval, such as restoring missing notes. If steps still need approval, it points you to `legion setup`. Legion records the version in `~/.legion/version` after a successful check. If the check fails, Legion prints the error to stderr, continues your command and retries on the next eligible command.

Setup installs a missing CLI first, then adds the account and installs legion before login. It shows plugin commands and their output as they run. For a new account, the result includes `log in: <command>`, which starts the tool itself with the account's folder variable set. Run it once outside legion and log in. `legion` and `legion pick` start only the overseer. If CLI installation fails or needs a new terminal, retry the add after the tool is available. If the account was added and the plugin failed, run `legion setup` to finish. Setup writes:

- `~/.legion/configuration/personalisation.json`: account folders and verified channels owned by Guardians. Each Guardian can own one channel. To switch kinds, remove or give away the current channel first. Validated against `plugins/legion/schemas/personalisation.schema.json`. It never holds tokens.
- `~/.legion/configuration/notes.md`: free-form preferences and lessons.

For every Claude account, setup adds the permission rule `Bash(LEGION_ROLE=member *)` to its `settings.json` so the overseer can start legion members without a prompt. Setup also fills missing `attribution.commit` and `attribution.pr` values with empty strings to turn off Claude's default commit and pull request attribution. Setup preserves values you have already set and reports `skip: attribution in <folder> (already done)` on repeat.

Setup also installs the `legion` command as a uv tool (`uv tool install`, from the plugin copy, pinned to the plugin's `uv.lock`). Inside the same yes, setup and the installer run `uv tool update-shell`, which edits your shell profile or, on Windows, your user PATH so the tool folder is on PATH; the plan shows that line before consent and a dry run lists it. If the tool is already installed and its folder is missing from PATH, `legion status` reports it and setup offers to run just `uv tool update-shell` for the command. On Windows this checks the saved user and machine PATH. On macOS and Linux it checks the shell's current PATH. Without a yes nothing is installed or edited. Legion records only what it adds itself: a permission rule you already had stays yours. Open a new terminal if needed.

The standard command installation includes MCP. To add the optional Teams dependencies, preview `legion setup --teams`. Answer `y` at the prompt or use `legion setup --teams --yes` to apply. You can use the plugin installed from the marketplace in your default CLI folder. When an account is waiting for its plugin copy, setup checks the marketplace that will supply it. Setup can add Teams to the current Legion version, and a repeat skips the command replacement once Teams is installed. Teams setup requires a uv version that supports `uv tool list --show-extras`. Plain update and self-update carry the installed Teams choice forward, including a replacement deferred until the current command exits. Setup and update check that the replacement source provides Teams before making changes when they add or carry forward the extra. The plan stops if Legion cannot verify the source. If setup stops because the selected installed copy lacks Teams while another account is waiting for its copy, run `legion update` first, then repeat `legion setup --teams`.

An outlander is your default `~/.claude`, `~/.codex` or `~/.copilot` folder when that tool's stock command is on PATH. Install puts Legion there for first setup and your own work; `legion status` lists outlanders separately from accounts. The optional llm-wiki plugin goes into Legion accounts only.

Most work starts by talking to your AI tool. Things to say:

- "Continue." / "Next milestone."
- "Add a Codex agent called `codex-a`." or "Summon a minion."
- "Check limits for `codex-a`."
- "Change my notification preferences."
- "Can you hear voice messages or reply out loud?"
- "Add an Azure Foundry agent."
- "What was learned elsewhere?"

Add preferences later in your own words. The overseer saves how it talks to you (tone, format, question style, voice) in its Guardian's profile, `~/.legion/guardians/<id>/profile.md`, and everything else in notes. A session not started by `legion` in the repository has no Guardian and follows the notes.

Open the repository with `legion` and run `legion lease take` from the resulting Guardian session. Taking the lease replaces the previous holder. While a lease is held, only its holder can change goals or the backlog. An overseer that loses the lease stops overseeing and tells you where to continue.

Run `legion status` before making changes. It has separate `accounts` and `outlanders` headings and reads local plugin versions from disk without launching the coding CLIs. A remote account row shows its ID, tool and worker, for example `claude-remote  claude  worker build-box`. The outlanders heading appears when a stock command is available. Status lists valid Guardians, shows where each awake Guardian is registered, and names the current repository's assigned Guardian. A missing assignment or Guardian appears as `none`. The JSON and MCP reports include `outlanders`, `guardians` and `repository.guardian`. Before setup, with no stock CLI on PATH and outside an orchestrated repository, status prints:

```text
No legion settings yet at "<home>/.legion/configuration/personalisation.json". Run legion add <tool> to add an account.
guardians: none
knowledge: off (not asked)
repo none
assigned Guardian: none
```

`legion setup` finishes setup for recorded accounts. Setup and the first-run check look for both the marketplace registration and an enabled Legion plugin in each account. Successful setup records the home version in the same run when the command refresh creates the runtime directory. A completed plan prints `Nothing to do.` The plan shows prerequisite repairs, such as a Node.js that is on PATH but does not run, on its `cli` line, so apply does nothing the plan did not show. With `legion --home <home> setup`, the commands setup writes carry that home, so `legion` reads that home and not the real one. Adding the same tool again without an explicit id creates another account. When the plan needs the remote installer, it names the download.

### Legion commands

These are the main commands; `legion help` lists all of them:

| Command | What it does |
| --- | --- |
| `legion setup [--yes]` | Finish Legion setup |
| `legion setup --teams [--yes]` | Preview or approve adding the optional Teams dependencies to the Legion command. |
| `legion setup --knowledge/--no-knowledge` | Turn llm-wiki on or decline it. A hub that needs no changes and accounts with the pinned plugin already enabled appear as `already done` in the setup results. Turning knowledge off after an opt-in removes the wiki plugin and marketplace from every account and keeps the hub and its pointer. If knowledge was never enabled, a decline leaves manual installs in place. The choice is part of the setup plan. Use `--yes` to apply it without a prompt. |
| `legion add <tool> [--id <id>] [--worker local\|container\|<ssh-name>] [--yes]` | Prepare a subscription account on its selected worker and print the sign-in command. |
| `legion worker setup <worker> [--yes]` | Check the SSH connection and enroll the worker with approval. |
| `legion worker signin <worker> --account <id>` | Open the worker account's tool for interactive sign-in. |
| `legion worker remove <worker>` | Forget the enrollment after removing its accounts. |
| `legion add <tool> --id <id> --provider foundry --endpoint <url> --deployment <name> --default <name> [--yes]` | Plan and ask before creating a Foundry account. Use `--list` for read-only discovery. |
| `legion remove --id <id>` | Remove an account; keep its folder |
| `legion status` | Show accounts, outlanders, channels, Guardians and their connected channel, knowledge, repository and strategy. For this repository, show active dispatches and finished dispatches that are still open, with their ID, task title, account, mode, state, start time and report path. With no dispatches to show, JSON returns `dispatches: []` and text omits the section. JSON marks settings that still have account-bound channel rows as `outdated`. |
| `legion takeover-brief --json [--repo <path>]` | Read the current repository and launch context after taking its overseer lease. The MCP equivalent is `takeover_brief`. |
| `legion remember TEXT [--scope repo\|global\|knowledge] [--repo <path>] --json` | Save a durable owner choice or record a lesson candidate for Reflect. The MCP equivalent is `remember`. |
| `legion goals list` / `legion goals show <id-or-title-part>` | List goals with the current goal and milestone expanded, or show one goal with its milestones and queue. Both accept `--json` and `--all` |
| `legion backlog list` / `legion backlog show <id>` | List parked requests, ordered first, or show one. Both accept `--json` and `--all` |
| `legion [--guardian <id>] [--channel <id> \| --no-channel]` | Start the repository's Guardian session. Choose a Guardian on first launch, or pass `--guardian` to assign an existing one. A bare launch connects the Guardian's current channel when the selected tool supports it. `--channel` confirms a channel the Guardian owns and the tool supports. `--no-channel` starts console-only for that launch. [Launcher defaults](../plugins/legion/skills/legion-personalisation/references/launcher.md) |
| `legion --pair <id> [--kind telegram\|teams] [--guardian <g>]` | Pair from a terminal with the Guardian stopped. The default Telegram flow opens Claude. The Teams flow pairs or repairs in the console and needs no coding-client account. Omit `--guardian` when the repository already has an assignment. |
| `legion pick [--guardian <id>] [--channel <id> \| --no-channel]` | Choose which account leads the overseer. Use only one channel selector form. |
<<<<<<< HEAD
| `legion guardian transfer <g> --from <repo> --to <repo> [--check]` | Move a sleeping Guardian to an empty assignment in a prepared repository. |
| `legion guardian transfer --channel <id> --from <giver> --to <recipient> [--check]` | Give a channel between sleeping Guardians. The recipient must have no channel. |
| `legion guardian sleep <g> [--launch-id <id>]` | Stop one Guardian launch and wait for its processes and receivers to clear. If the launch has active dispatches, it stays awake and Legion lists their IDs. |
| `legion guardian wake <g> <repo> [--account <id>] [--report <path>]` | Launch the assigned Guardian fresh and wait for that launch to take the lease. |
| `legion guardian conduct <brief> --account <id> <g> --from <repo> --to <repo> [--check]` | Check or dispatch an approved move from the initiating lease holder. For a give, use `--channel <id>` in place of `<g>` and pass Guardian IDs to `--from` and `--to`. |
| `legion guardian notify <brief> farewell\|report` | Send the approved farewell once per channel attempt or the report's Result section to still-matching bindings. |
=======
>>>>>>> main
| `legion check push --repo <path> --base <ref> [--body <file>]` | Check commit attribution and optionally the pull request body |
| `legion limits [--id <id>]... [--json]` | Check account quota and show live member counts. Repeat `--id` to select accounts. JSON requires explicit IDs. Bare text selects all configured accounts |
| `legion lease take\|status\|release` | Take, check or release this repository's overseer lease; the overseer skill runs it |
| `legion wait <id> [--timeout <seconds>]` | Wait for a journaled dispatch outcome or poll with `--timeout 0`. |
| `legion collect <id> [--abandon]` | Settle a dispatch result or retry its cleanup. Giving up a result requires the owner's approval. |
| `legion progress <id>` | Read the latest output available from a dispatched member. |
| `legion forget-container <id> --engine-gone` | Clear one dispatch's pending cleanup after confirming permanent loss of its Docker engine and containers. |
| `legion install [--source <source>] [--ref release\|main] [--dry-run] [--yes]` | Install legion in the available CLI targets and set up the legion command with uv |
| `legion update [--source <source>] [--ref release\|main] [--dry-run] [--yes]` | Update listed targets along the registered marketplace track (release or `main`). Run from a terminal after closing the Legion session. |
| `legion update --check [--force]` | Check for a newer release; `--force` refreshes the cached result |
| `legion uninstall [--purge] [--dry-run] [--yes]` | Remove Legion once all dispatches have finished. Purge also removes settings, notes and Legion-made logins. |
| `legion help` | List commands |

See the [remote worker setup and account commands](#remote-workers).

#### Member dispatches

The overseer holds the repository lease and calls the `dispatch` MCP tool with one `request` object containing the account, repository, worktree, instruction and report paths, and a chosen dispatch ID. A Codex client supplies its thread ID in the MCP call metadata. The receipt gives the runner PID when available and the evidence paths. It also names runs in this repository that need a wait and finished runs to collect, or reports an error if the check could not read them. The runner continues after MCP stdin closes. After a cancelled or disconnected call, repeat with the same ID and inputs to recover the receipt. If dispatch refuses, the call returns the reason. When the earlier record has no worker, repeat and resume require a fresh dispatch with a new ID. Use `legion collect <id>` to settle any result still owed on the earlier run.

Use the optional `attachments` list inside `request` to supply private inputs as absolute host file paths. For example, set `"attachments": ["/home/owner/inputs/sample.csv"]` in `request` and tell the member to read `sample.csv` from `LEGION_INBOX`. Omit the field or pass `[]` for a run without attachments. Retrying the same ID with the same inputs reuses the original run even if the source files have changed or gone away. Each resume takes its own list. MCP clients that request progress can see the copy as it runs. The receipt warns when the total exceeds 1 GiB, and copying has no size or count cap.

Every dispatch marks the live account check pending in its receipt, and the runner checks after it claims the run, including on resume, before staging the member's inputs. A spent account-wide window with a known future reset blocks every model. A spent model-specific window with a known future reset blocks only a dispatch whose model ID matches the window's scope exactly. A block found by the runner fails the reserved run with `limit reached on <account>, resets <time>` in `wait`. A terminal limit hit is recorded only on the run that reported it. Each new run probes the account again.

Run `legion progress <id>` to read the latest 64 KiB of available member output and the skipped-byte count. Run `legion wait <id>` to read the outcome. A background command is how the overseer's tool is told the run ended. Claude Code overseers run it in the background and run it again after an `overdue` answer. Codex and Copilot overseers run bounded `--timeout 60` cycles and check the inbox between them. After a restart, the overseer reconciles the dispatch IDs from the takeover brief and the handoff. If a result is still unsettled, run `legion collect <id>` from the lease holder. After collecting the result, call `dispatch_close` with the ID while holding the dispatch repository's current lease. A Codex client must send the request's thread ID. Status lists active dispatches and finished dispatches that are still open. Closing removes the run's private attachment snapshot when present and preserves the journal record and evidence. [Dispatch tool inputs and results](../AI.md#mcp-tools)

If close asks you to remove leftover files, find the run's attachment folder under `<home>/.legion/run/`. Its name is the `attachment_directory` in that dispatch's launch record in `<home>/.legion/dispatch.sqlite3`. Remove the leftover entries in that folder, then close the dispatch again.

<<<<<<< HEAD
#### Guardian transfers

An active overseer saves its handoff and asks you to approve the exact move or give, including where and with which accounts the initiator wakes or is restored. For a move, the initiator wakes in the destination and can be restored in the source. For a give, both use the initiating repository. The brief records both account choices. Conduct preflight checks the brief against the initiating launch, lease, ownership, verified channels and both launch plans. It permits only the initiator to be awake. On readiness the overseer announces on the console and dispatches a detached conductor. A `conducting:` result means the conductor registered. The report is written during the cutover. [Approval and dispatch](../plugins/legion/skills/legion-overseer/references/transfer.md)

The conductor confirms the farewell before sleeping the initiator. Direct transfer requires all affected Guardians and receivers to be stopped. `transfer --check` reports readiness, a completed operation or a refusal without changing ownership. A move uses both explicit repository paths. A give updates the channel's owner and keeps its state folder, credential and verified target. The conductor writes the transfer result before waking only the initiator. The new session takes the lease, reads the destination's handoff and the report, and presents the result on its console. The conductor appends the wake outcome and sends the result to the approved chats whose bindings still match. [Conductor cutover and recovery](../plugins/legion/skills/legion-overseer/references/conductor.md)

Moved channels and a given channel carry an owed greeting. The hook names the pending greeting for the channel in the launch receipt. When the greeting is delivered, `legion channel greeted <id>` clears it from the live Guardian's owning session. Leave it pending if delivery fails.

=======
>>>>>>> main
#### Account limits

Use `legion limits --id codex-a` to check one account. Each check reports the windows it observes and the live member count. The JSON also includes the time of the check. Legion allows up to five seconds for one metadata attempt per account, including startup and cleanup. The check sends no model prompt. A failed check shows unknown capacity and a short reason. Foundry shows `pay per use · current deployment headroom unknown`.

Claude reads the selected subscription's five-hour, seven-day and scoped windows directly from Anthropic over HTTPS without a proxy. The table skips empty windows and lists each window once per scope. If every window comes back empty, the check reports unknown capacity with `no limit readout`. An expired login reads as expired until Claude Code renews it. Codex reads its app-server buckets. Copilot reports the plan, Session and Weekly budgets when confirmed by its refresh. Copilot leaves estimated resets unknown. All three tools report `check timed out` when a check exceeds its deadline.

Status and takeover omit quota. The limits table rounds reset times to the nearest minute in UTC, for example `2026-12-07 10:00 UTC`. An active account-wide block shows `out until` with the same format. A `-` in Status means the window has no status message. JSON retains the exact ISO timestamp. When the provider gives a retry deadline for a throttled check, Legion keeps that deadline and answers `check throttled` until it passes. [JSON and MCP fields](../AI.md#cli)

An explicit limits request for a remote account checks over SSH. An unreachable worker produces `unknown` with `worker unreachable`. An explicit check for a Contained guest shows `guest check unavailable` without starting a container.

When a member hits a quota during a run, `wait` reports the hit and its reset in UTC when known, even if the member has no session ID. After a member's own quota hit, dispatch to that account is refused until the reset. A limit reading taken before a member starts stays on that run, and the next dispatch checks again. [Overseer account warnings](../plugins/legion/skills/legion-overseer/references/read-tools.md#overseer-account-warnings)

#### Strategy commands and tools

Lists put owner-ordered items first and undecided items after them. The overseer starts work from the approved order. On an exhausted queue, current work records what it is waiting on and the overseer asks you which item to take next. Task numbers are fixed within a milestone, including across reorders and parallel runs. Both `goals list` and `goals show` label open dropped tasks `(dropped)` when displaying the task list. Goals, milestones and backlog items can carry a tracker reference, shown in listings as a marker such as `github#142`.

The MCP read tools `goals` and `backlog` return the same JSON as the corresponding commands. Pass `action` as `list` or `show`, `id` for `show`, and optional `all` and `repo`. `--all` adds archived summaries from the history indexes. For a closed task, find its receipt in `goals list --all`. For a closed goal, milestone or backlog item, use `show <id> --all`.

The overseer tracks a small request as one task in **Side work → Small requests** and saves a history receipt when it closes the task. A request that needs several tasks gets its own Side work milestone. You can move a milestone and its tasks to another goal or give it a goal of its own. Questions answered in the session stay untracked.

Say "Park better slug examples for later." The overseer saves what you asked for and why it waits in the same commit as the backlog item, and at the next planning discussion explains where it fits. Say "Pick up Better slug examples as a milestone" to create linked work and save a receipt for the original request.

When planning or closing a goal or milestone, a read-only member checks every open backlog item against the code, strategy and closed-milestone records. The overseer verifies the findings and asks once before closing completed or obsolete items or linking ones already covered by a goal or milestone. Closure receipts keep the reason. See the [backlog sweep](../plugins/legion/skills/legion-overseer/references/roadmap.md#backlog-sweep).

Strategy writes create, edit, move, reorder or close work. Picking up a backlog item creates linked work and closes the parked request in the same commit. If a tool says `changed since you read it; read it again`, refresh the item before retrying. See the [MCP action guide](../plugins/legion/skills/legion-overseer/references/read-tools.md#strategy).

When adding a backlog item, goal or milestone, pass the owner's shaped words as `intent`. The tool commits the item and its editable Markdown companion together. The companion starts with the quoted intent, followed by the backlog's `item.reason` or the goal or milestone's `why` when supplied. Tasks have no companion.

`goals_write move` takes a destination `target.goalId` for a milestone. Keep its current parent in `item.goalId`. The milestone and its tasks keep their IDs and update parent IDs and revisions. The milestone leaves the old goal's order, enters the new goal unordered, and keeps its task order. To extract a milestone, add its new goal first.

`goals_write close` archives a `done` or `dropped` goal, milestone or task with its outcome and `why`, then removes its files and order entry in the same commit. For a goal or milestone, provide the existing `target.historyFile`. Closing a milestone writes a receipt for each remaining dropped task before removing the folder. It uses the task's recorded drop reason when available and the milestone close reason otherwise. The overseer closes delivered small requests individually in the standing **Small requests** milestone. See [Side work](../plugins/legion/skills/legion-overseer/references/roadmap.md#side-work).

The owner command also accepts these account, channel and repository verbs:

| Command | What it does |
| --- | --- |
| `legion account add --id <id> --tool <tool> [--command <path>]` | Repair an existing subscription account or set its CLI program |
| `legion account rename --id <id> --new-id <new>` | Rename an account id; keep its folder |
| `legion account models --id <id> [--deployment <name> --default <name>] [--alias <a>=<b>] [--standard] [--list]` | Show or change a Foundry account's deployments |
| `legion channel add --id <id> --kind telegram --target <chat> --guardian <id>` | Bind a verified Telegram destination to a Guardian |
| `legion channel check --kind <kind> --account <account>` | Check channel prerequisites for the named account |
| `legion channel remove --id <id>` | Remove a channel binding while its Guardian is asleep |
| `legion telegram menu --channel <id>` | Set the selected channel bot's command menu |
| `legion teams send --channel <id>` | Send UTF-8 text from standard input to the active Codex Guardian's verified Teams chat |
| `legion repository setup --repo <path> [--mode shared] [--gate <command>] [--rules-file <file>]` | Set up repository orchestration |
| `legion dismiss [--yes]` | Release this repository from the legion and report the results |

`dismiss` shows its plan, then asks `Apply? [y/N]` (closed input means no, and `--yes` skips). It removes the legion orchestration section from `AGENTS.md`, `CLAUDE.md`, or the rules file named in `.legion/configuration/workflow.md`, even if the edits record is missing. It reverses external edits recorded in `.legion/configuration/repository-edits.json` and lists any unrecorded legion ignore lines it leaves in `.gitignore` or the Git exclude file. Shared file changes stay uncommitted for review. Dismiss removes lane worktrees under `.legion/temp/`, runs `git worktree prune`, then deletes `.legion/`. A Private repository warns first that its legion history goes with the folder. It refuses in a member session and while the overseer lease belongs to another session. A repository without legion prints `skip: legion in this repository (already dismissed)`.

A bare `legion` offers to set up Private orchestration when the repository needs setup. Ask the tool for [Private or Shared](../plugins/legion/skills/legion-repository/SKILL.md#choose-where-notes-live) storage and a repository check command when needed. Each Guardian's Telegram channel has its own bot folder, `~/.legion/channels/telegram/<channel id>`; the launcher points the session at it.

Legion uses the Guardian named in the repository's local `.legion/guardian` file. Launch refuses if Git tracks the file. If the checkout has no assignment, run `legion` in a terminal to choose an existing Guardian or create one with an ID, a display name, and one line of tone. Legion finishes asking about the Guardian, account, and repository setup before it saves the choice or prepares the repository. You can also pass `--guardian <id>` to assign an existing Guardian. Unattended launches require a prepared repository, a Guardian assignment or explicit Guardian ID, and an account the launcher can select without asking. Close the session before starting that Guardian in another repository or choosing a different Guardian here. To choose again, close the session, remove `.legion/guardian`, and run `legion`.

<<<<<<< HEAD
Telegram launch refuses if the selected bot folder is missing its token file or names a live receiver for either tool. The refusal identifies the file and how to proceed. On self-update resume, Legion waits up to 15 seconds for the previous receiver to exit before refusing. Console-only sessions, members, direct account runs, probes and inbox nudges use the empty `~/.legion/channels/telegram/.none` folder. Keep it empty. On Telegram, Claude sessions can download incoming audio to a local file. The Codex inbox receives text or captions and cannot fetch audio. Both the Claude plugin and Legion sender send audio as a document. See [Telegram audio](../plugins/legion/skills/legion-telegram/references/send.md#audio-in-and-out).
=======
Launch refuses if the selected bot folder is missing its token file or names a live receiver for either tool. The refusal identifies the file and how to proceed. Console-only sessions, members, direct account runs, probes and inbox nudges use the empty `~/.legion/channels/telegram/.none` folder. Keep it empty. On Telegram, Claude sessions can download incoming audio to a local file. The Codex inbox receives text or captions and cannot fetch audio. Both the Claude plugin and Legion sender send audio as a document. See [Telegram audio](../plugins/legion/skills/legion-telegram/references/send.md#audio-in-and-out).
>>>>>>> main

Legion waits five seconds before retrying a crashed Codex bridge and makes up to five restarts in any rolling ten minutes. The terminal warns once if the bridge uses up its retries. For Claude, Legion warns once in the terminal and sends the warning to the connected Telegram chat if the receiver fails to start within 60 seconds or the session stays open for three seconds after the receiver exits. Close and reopen the session to reconnect.

For offline voice recognition and spoken replies on any channel, see [legion-voice](../plugins/legion/skills/legion-voice/SKILL.md). The overseer sets it up with the owner's approval in `<home>/.legion/temp/voice`, shared across repositories. uv and ffmpeg are host prerequisites.

The console and each connected channel are equal; the rules are in the [personalisation skill](../plugins/legion/skills/legion-personalisation/SKILL.md#identity-and-hard-rules).

Without a stated preference, the overseer picks among your eligible accounts by task, capacity and cost, never reviews code with the agent that wrote it, and says which account it chose. Your saved preferences take priority. Runs pass no model flag by default; a flag is passed only when owner notes name a model or allow a tier ([model tiers](../plugins/legion/skills/legion-overseer/references/task-loop.md#model-tiers)). Without owner preferences the overseer follows [default routing](../plugins/legion/skills/legion-overseer/references/task-loop.md#default-routing).

The [launcher guide](../plugins/legion/skills/legion-personalisation/references/launcher.md) covers saved launches, account selection and how the Guardian’s channel connects.

Run `legion status` to find bot token files in tool-default channel folders. A second poller can take messages meant for the Guardian. Move the token into the Guardian's channel folder or delete the extra file.

Foundry agents use one Azure endpoint per agent, such as `https://<resource>.cognitiveservices.azure.com`, and the owner's `az` login. For an explicit provider configuration request, use the matching account guide with values already supplied by the owner. Model preferences for work remain in notes.

Manage accounts through the account's tool skill. See the shared [terms](../plugins/legion/skills/legion-overseer/references/terms.md) for account actions and model preferences.

#### Push check

Run `legion check push --repo . --base <ref>` before pushing. Use a ref or commit that refers to the last commit you want to exclude. The command checks each commit in `<ref>..HEAD` for `Co-Authored-By:` trailers, `Generated with` footers, and an author email different from the repository's effective `git config user.email`. Add `--body <file>` to check the proposed pull request body for the same footer before publishing it.

The check is read-only. It prints one line per finding and exits 1 if it finds any. A clean check prints `push check: ok` and exits 0. Set `user.email` before running the check.

### Pairing Telegram

When first assigning a Guardian without a channel, Legion offers console-only or Telegram pairing if an eligible Claude account is available. From a terminal in the repository, `legion --guardian <g> --pair <id>` enters the same flow. Use a new channel ID, a Guardian with no channel and a Claude subscription account. Close the Guardian's running session before pairing.

The first run creates the bot folder and prints the path to its `.env`. Save the BotFather token privately in that file as `TELEGRAM_BOT_TOKEN=<token>`, then run the pairing command again. After fast start, use the printed `legion --pair <id>` command. Use the same repository and home for both runs. In the Claude session that opens, approve your private chat with `/telegram:access`. Send another message so the overseer can verify the chat ID, save the Guardian's binding and set the menu. Close the pairing session, then launch with `--channel <id>` to connect the verified bot. [Telegram connection steps](../plugins/legion/skills/legion-telegram/references/connect.md)

### Pairing and repairing Teams

Preview the optional dependencies with `legion setup --teams` and approve before applying. Sign in to Teams Developer Portal as yourself, create a Teams-managed bot with its own Entra app registration, and upload the validated personal app package to Teams. Socket mode is a Microsoft public preview used here for private deployment. Your tenant admin may need to enable custom app upload and installation. [Teams installation guide](../plugins/legion/skills/legion-teams/references/install.md)

Close the Guardian's session. From the repository terminal, run `legion --pair <id> --kind teams`. Add `--guardian <g>` to select an existing Guardian for an unassigned repository. A new pairing needs a Guardian with no channel and an unused lowercase channel ID. Use the original ID and Guardian to repair a binding or rotate the secret.

Enter the bot client ID, tenant ID and client secret at the hidden prompts, then enter a fresh challenge of your choice at the hidden console prompt. When asked, send the exact challenge text in a personal Teams message to the bot within two minutes. Check the displayed chat and Entra sender and enter `y` to save. Legion verifies the bot credential and saves the destination from that message. Repeat the exchange to repair a missing binding, verify a changed identity or conversation, or rotate the secret. If an updated interpreter loses vault access, restore access to the OS vault and re-pair while the Guardian is stopped. [Teams connection steps](../plugins/legion/skills/legion-teams/references/connect.md)

`legion channel remove --id <id>` also clears the saved binding and vault entries left by an interrupted Teams pairing, even before the channel is registered.

### Teams channel admission

A Teams binding uses a local Codex account and the optional dependencies from `legion setup --teams`. Run `legion channel check --kind teams --account <account>` to check its binding and OS vault. Passive `legion status` shows the binding, installed dependencies, receiver liveness and socket readiness. It leaves the vault unchecked.

An attached launch starts console-only with an explanation when Teams is unavailable or the selected account is Claude. The next eligible launch retries the current binding. Detached wake, its child, and conduct refuse an unavailable Teams channel and record the reason in the wake log under `~/.legion/temp/wake/`. A later wake retries the check. Self-update preserves an explicitly console-only launch.

The Teams receiver opens outbound sockets and delivers text from the verified sender in the bound personal chat to the repository inbox. It nudges the Codex thread holding the repository lease. The terminal shows starting while the child process claims the channel and opens the socket. During a temporary socket drop, the receiver reports disconnected while the SDK reconnects, then reports ready again. Status shows starting for a live claim without a readiness record and stale when a record cannot be matched to the active launch and receiver process.

The Teams receiver stops with the Codex session. Losing authorization or the receiver claim also stops it. If vault access fails between admission and receiver startup, or the SDK reports a terminal authorization failure, the receiver refuses and Legion stops retrying. For receiver diagnostics, check `bridge.err` in `~/.legion/channels/teams/<id>/`. If Teams rejects the bot credentials, close the Guardian's session, repair the channel with `legion --pair <id> --kind teams`, then reopen the session. For a vault access failure, restore access before reopening the session.

From the active Codex Guardian, pipe UTF-8 text to `legion teams send --channel <id>` using the connected channel ID from the hook. Interactive terminal input produces a usage error. The command uses the verified personal chat and exits 0 only when Teams returns an activity ID. The repository inbox reserves `--from teams` and `--from telegram` for its bridges. [Teams sending guide](../plugins/legion/skills/legion-teams/references/send.md)

Conduct sends through the approved Guardian's verified binding. If Teams cannot confirm a conduct farewell, conduct stops and keeps the attempt recorded so the chat can be checked. Self-update sends a Teams failure notice only after the old launch has stopped and only if the Guardian still owns the saved channel. Self-update also records the result locally. A vault read that exceeds 10 seconds fails the notice.

Teams uses macOS Keychain, Windows Credential Locker or an unlocked Linux Secret Service. Legion stores the client secret in the OS vault and the verified routing identifiers in an owner-only binding file. Windows and Linux vaults have unit-test coverage. Live vault verification covers macOS. Removing a Teams channel with `legion channel remove` or purging Legion with `legion uninstall --purge` also deletes its saved credentials. If the vault dependency is missing or the platform has no supported vault, removal continues and names the service and entries to delete in the OS vault. If the vault is temporarily unavailable, restore access and retry the command.

### Telegram command menu

Run `legion --home <session home> telegram menu --channel <id>` after pairing the bot or allowing a new chat. Use the session's `LEGION_HOME` value for `<session home>`. The channel ID selects the folder under `<session home>/.legion/channels/telegram/`.

Legion reads the bot token from the selected folder's `.env` in-process and keeps it out of the output. It compares the five fixed commands against the bot's default menu and the menu for each chat in `access.json` under `allowFrom`. A chat-specific menu takes precedence over the private-chat menu the Telegram plugin sets on startup. Legion updates only scopes that differ and ends with `set: telegram menu` or `skip: telegram menu (already done)`.

## Modes

The `legion` plugin lets Claude Code, Codex CLI and GitHub Copilot CLI share one way of running multi-agent work in a repository. One session acts as the **overseer**: it plans, hands tasks to working agents on your other accounts, reviews their results and keeps a tracked handoff, so any of the three tools can pick the work up later. Working agents (the **legion**) do one task each and report back.

A hook at session start gives the session context for its mode:

| Mode | When | What happens |
| --- | --- | --- |
| Member | The overseer started this process with `LEGION_ROLE=member` and `LEGION_TASK` | One task, local commits, a report, and read access to strategy |
| Overseer | You say continue, progress or next in a repo with `.legion/state/` | Takes the lease, reads the takeover brief and continues the work |
| Setup | You ask to set up orchestration | Creates the repo layout |
| Ad hoc | Anything else | Nothing changes; an orchestrated repo shows one hint line |

A session you start yourself is never a legion member.

When the overseer ends a turn while a run has no wait or an unclosed result, a turn-end hook (Claude Code `Stop`, Codex `Stop`, Copilot `agentStop`) holds the turn once and names the runs. The overseer then starts the waits or collects the results; nothing reaches you. The hook lets the turn end when it cannot tell, for example on a busy journal, under heavy load or when a missing receipt or lease alias hides a run; then there is no reminder. An alias in a wait's home can name a run that already has a wait, which costs one redundant wait. Codex needs the one-time hook trust again after an update that adds it.

If startup asks you to run the Legion installer, install the missing prerequisite and reopen the session. With knowledge on and a hub present, the overseer gets a topic list and sees `Legion baseline <id> (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".` when it needs to import the shipped baseline.

Legion passes the configured home when it starts an account for the overseer or a member run. The hook uses the login home by default. When starting a host directly for an alternate `legion --home` installation, set `LEGION_HOME` to the same absolute path. See the [definition of `<home>`](../plugins/legion/skills/legion-overseer/references/task-loop.md#run-command). If the CLI receives Legion's `.legion` data folder as the home, it exits with code 1 and names its parent.

Open the repository with `legion`, then run `legion lease take` from that Guardian session. Repeating from the current holder skips. A new take requires a launch receipt for that repository. A receipt for another repository yields `this session was started for <repo>`. Sessions without a Guardian receipt, including direct `legion run` sessions, get `open this repository with legion`. If your working directory has changed, use `--repo <repo>` to name the repository the session was started for. Put `--home <home>` before `lease` to specify the launch's home.

Taking the lease replaces the previous holder. For Codex, the holder is identified by both the launch and the conversation. If two conversations share a launch, an explicit `legion lease take` transfers the lease to the calling conversation. Only the current holder can release or dismiss while a lease is held. See the [overseer's lease checks and stop rule](../plugins/legion/skills/legion-overseer/references/takeover.md#lease-checks).

The overseer takes the lease at every takeover, including when resuming a conversation, then reads the brief once. It includes the repository mode, launch and routing information, owner notes, Guardian profile, project and workflow files, scripts index, handoff, strategy summary, active and unclosed dispatches, knowledge index, lesson candidates and the launch account's saved usage. It reports whether the inbox has pending messages. Read those with `legion inbox read --repo <root>` using the repository root from the brief. The brief returns paths for truncated files and follow-up reads for partial collections. The overseer takes the lease again after context compaction before resuming work and checks the lease immediately before starting a member. [Takeover steps](../plugins/legion/skills/legion-overseer/references/takeover.md)

The lease holder can use `remember` to save one line in the owner's words. Repository choices go in the workflow file by default. Choose `global` for a preference that applies across repositories, or `knowledge` to queue a lesson candidate for Reflect. Filing a candidate in the knowledge hub requires the owner's approval. A repeated line keeps its original date. The receipt gives the scope, file path and whether Legion saved or skipped the line. [Shared memory contract](../AI.md#shared-memory)

<a name="security-legion-runs-without-a-sandbox"></a>

## Member security

Local members run with your user rights and use your installed SDKs, PATH and tools. Each works in a private one-commit checkout of the admitted commit under `<home>/.legion/run/local/`, with the admitted tree and supplied inputs. Put needed history in the brief and extra files in attachments. A build needs a clean, attached linked worktree and a review a clean detached one; a dirty worktree is refused at dispatch and again when the result comes back, naming the dirty paths. A successful build returns its checked commits, a failed or stopped build returns none, and a review returns its available evidence without changing the target. Before first use of the selected placement, the overseer explains the account's access and asks for consent. It records approval or refusal in notes.

The overseer assigns a repository worktree and a task. Workers are instructed to stay within the assignment and leave pushes and tool installation to you. They report a missing or incompatible tool. Members have the access of the login running their coding tool.

Members can read goals and backlog through MCP. The overseer edits the handoff while holding the lease. MCP strategy writes refuse members, callers other than the holder, and unreadable leases. A free lease allows writes. If Legion reports an unreadable lease, run `legion lease take`.

To opt out, leave legion unused. To limit its use, route legion only to accounts you trust.

### One run lifecycle

Local, container and SSH builds use the admitted target's Git author name and email in the private checkout. Each placement builds a fresh checkout at a path derived from the host worktree, so tools that key sessions by folder can reopen them. Local admission refuses a leftover run folder or a link in its path below the Legion home.

Local, container and SSH members share one lifecycle. Legion admits the run, stages one commit with the brief and inbox, starts the member once, waits on a heartbeat, collects a sealed result, and imports a checked build commit only into the clean admitted target. `wait`, `progress`, `collect` and `dispatch_close` mean the same in every placement, and `wait` exits 0 for done, 1 failed, 2 unknown ID, 3 stopped, 4 lost and 5 pending or overdue. The worktree and output paths stay reserved until the run settles or the owner abandons it. A stop beats a racing success.

| | Local | Container | SSH worker |
| --- | --- | --- | --- |
| Where the member runs | A private folder on this host, with your login's rights | A verified container with a dedicated account | The enrolled worker, with that login's rights |
| Checks before it starts | The installed account launcher; Foundry sign-in when the account uses it | The approved image, engine and account mount | The enrolled alias, login identity, stock account and protocol |
| Result handoff | Read from local files | Spooled privately, then opened after Docker confirms the container stopped | Downloaded within a size limit |
| Session reuse | Kept after normal collection | Kept after normal collection | Kept after normal collection |
| Cleanup you may need | None | A started container, retried by `collect` | The worker run, retried by `collect` |

Normal collection records a valid session ID when the tool provides one. Late collection leaves the session unavailable for resume in every placement.

### Member placement

Each account chooses where its member runs. Omit `worker` or set it to `local` for the host launcher. Set it to `container` for the local container worker or to an SSH alias for an [SSH worker](#remote-workers) (`ssh:<alias>` when the alias is `local` or `container`). One repository can use accounts in all three placements. Only local accounts can lead overseers or own channels.

A container account runs members in a container with a Legion-owned definition. Put `docker` and `devcontainer` on your PATH and select a local Docker engine through either `DOCKER_HOST` or the Docker context. Legion accepts a Unix socket or a named pipe on this machine and uses that endpoint for each Docker call. Legion ignores repository Dev Container configuration. Use the packaged image or approve a [project toolchain](#contained-toolchain).

The image carries the member skills, session-start hooks and the code they import under `/opt/legion/plugin`. The definition requires an unprivileged member user and the hardening arguments `--cap-drop=ALL`, `--security-opt=no-new-privileges` and `--runtime=runc`. Legion refuses privileged mode, devices, ports, extra mounts, features, lifecycle commands, image volumes and an image entrypoint. If a new container fails inspection, Legion refuses the dispatch and reports the reason.

A container member uses a dedicated stock Claude Code or Codex account with a file-backed login (`.credentials.json` or `auth.json`). Create it with `legion add <tool> --worker container`, then run the sign-in command yourself. Legion checks that the login file exists without opening it. It checks each component of the dedicated profile path for links and refuses overlaps with the host checkout, worktree, Git directories, other accounts, or protected home data. Separate targets can use the same container account concurrently. Each dispatch has its own container and shares that account's writable files. Code in the container can read and change those files and reach the public network. Use trusted repositories and dedicated accounts.

Each build and review starts in a fresh container. Each run receives the admitted commit and its tree, the brief and launch plan, and any inbox. Root protects those inputs. The guest owns its fresh one-commit checkout and output. Legion stops the container once and confirms the stop before copying its sealed result. Collection publishes reports and stream tails. It imports new commits from `legion-result` for successful builds whose admitted targets are still clean. Stop and terminal limit hits prevent import. Reviews return evidence files and report whether the host checkout changed. Import refuses new ignored paths, changes under `.legion/`, changed files with Git filters, and paths with `~` followed by a digit in any component. [Private checkout inputs and outputs](../plugins/legion/skills/legion-member/references/task.md#private-checkout-members)

Each input transfer can be stopped. It fails after 30 seconds without read progress. After the last byte, the guest has 900 seconds to finish staging. For a run with attachments, `LEGION_INBOX` points to the read-only copies beside the checkout. The account folder is the sole host mount.

The Dev Container startup command has a 60-second limit. Legion removes the stopped container after settling its result. The dedicated account folder mounted at `/member/account` persists across runs. If Docker cannot confirm removal, the dispatch keeps a cleanup obligation. Retry via `legion collect <id>` after the same engine is available. Update and uninstall require pending container cleanup to finish. The image can be reused if the packaged inputs and toolchain selection match and the tag on the same engine still points to the recorded image ID. Repeating a dispatch ID with the same inputs returns its receipt.

When the runner is interrupted or Docker cannot confirm a stop, the target and output paths stay reserved. Run `legion collect <id>` as the repository lease holder. Bring the recorded engine online if it is unreachable. Collection uses the saved spool if the transfer already finished. With the owner's approval, `legion collect <id> --abandon` gives up an indeterminate result. A later seal cannot revive an abandoned dispatch.

If the recorded engine and its containers are permanently gone, confirm that from a host terminal with `legion forget-container <id> --engine-gone`. The command requires the dispatch runner to have exited and the startup or cleanup lock to be free. It clears physical container cleanup. A pending result still needs collection from a spool whose stop was already confirmed, or owner-approved abandonment.

#### Contained toolchain

For project-specific tools, commit `Dockerfile.legion` at the repository root. Its first line is `FROM <image>@sha256:<64 lowercase hex digits>` with a literal image reference. The rest is an optional POSIX shell script. Legion accepts UTF-8 with LF or CRLF, refuses control characters other than tab and text direction override characters, and runs the script once as root inside the image build using `/bin/sh -e`. `FROM` is the sole Dockerfile instruction. The script can use files from the base and fetch packages over the build network. The build context contains Legion's files and the script. Install tools where the member can use them, since shell exports apply only to that build step.

This illustrative .NET SDK recipe uses an Ubuntu Noble base. Replace `<digest>` with the reviewed manifest digest before committing. Check the prerequisites against the exact image you select. [Custom image qualification](../plugins/legion/skills/legion-repository/references/contained.md#qualify-a-custom-image)

```text
FROM mcr.microsoft.com/dotnet/sdk:8.0-noble@sha256:<digest>
apt-get update
apt-get install -y --no-install-recommends ca-certificates git nodejs npm python3 python3-venv passwd coreutils
rm -rf /var/lib/apt/lists/*
```

The Linux base and script need to provide `/bin/sh`, CA roots, Git, Node.js 18 or newer and npm compatible with the coding CLIs, Python 3.12 or newer with venv and pip, `useradd`, GNU `timeout` at `/usr/bin/timeout`, and `/usr/bin/env`. Leave the name `member`, UID 1000 and `/home/member` available, since Legion refuses a base that already holds them. Legion empties `/opt/legion` and `/work` before it adds its own files. The image must support the coding CLIs on the local engine's architecture. Legion creates the member user, installs uv, Claude Code and Codex, and checks the required tools on the guest PATH (`/usr/local/bin:/usr/bin:/bin`). A failed build is refused with one fixed line; the build output goes to the Legion log, where a prerequisite failure names what the recipe needs to provide.

1. Review the base and script, then land the recipe in the host repository checkout. The recipe must be a regular tracked file whose index and checkout match HEAD.
2. From that checkout's root, run `legion lock-toolchain` yourself in a host terminal. Legion records approval for the committed bytes in your local Legion configuration. The command prints `locked: repository toolchain`, or `skip: repository toolchain (already done)` for the same lock. It leaves Docker alone. A separate clone or a moved checkout needs its own approval. Keep the Legion home outside the repository and its worktrees; a run is refused when the lock folder sits inside the target worktree or holds it.
3. Run a Contained build to try the new image. After a recipe change, review and land it, then run the same lock command again. To return to the packaged image, commit the deletion in the host checkout and run the command again. It prints `locked: stock toolchain` when it changes the selection. Repositories with an absent recipe and no prior recipe lock can use the packaged image without a setup step.

A member can propose a recipe change in a build when you request it. The build and any review of that proposal still use the approved host toolchain. Each new build, review or resume checks the host recipe before contacting Docker. A missing or mismatched approval refuses the run with this line. A dirty or invalid recipe gets a separate message identifying the correction.

> Contained toolchain differs from the owner lock. Review the recipe and run legion lock-toolchain on the host.

#### Contained risks

Treat the imported branch as untrusted code, review the diff before running it on the host, and run member reviews in Contained.
The contents of the dedicated guest account folder can affect later runs. Use a separate guest account for each repository and for reviews.
Use the printed container sign-in command for each container account.
The Docker bridge can reach private services, the LAN, the host gateway and metadata endpoints depending on the host network.
Legion trusts the host Git and Docker executables it finds by name.
Expanded Git bundles, logs and the output tar stream can exhaust host resources, and Legion sets no container memory or process limits.
After settling a lost build, check the task worktree before reusing it because a runner can die partway through updating it.
Treat run logs as sensitive and use revocable guest logins, since the guest can print or send its credentials.
Choose a folder dedicated to the guest account, since Legion checks the path to it and leaves links inside it uninspected.
Host helper processes that the runner starts inherit its environment, and a refused import can leave unreferenced objects from the result bundle in the host Git repository until Git's own cleanup prunes them.

Review the base publisher, digest and script before approving a recipe. The base can carry inherited `ONBUILD` actions, and both the base and script can execute code, consume resources, and contact services reachable from the local builder. The approved image controls software used for guest staging and can read the dedicated guest login at runtime. Container inspection checks the Docker settings, and the container runs on the ordinary `runc` runtime.

The lock covers the committed recipe bytes and its pinned base reference. A rebuild can resolve different packages, downloads, uv or coding CLIs. Pin project downloads in the recipe when repeatability matters. The local Docker daemon and host processes with your permissions can alter images or approval records. Approval is checked at admission. Changing it lets an already admitted run finish on its recorded image and leaves persistent guest account data in place.

Legion accepts these further risks of an approved recipe. The base image's own environment variables, such as `LD_PRELOAD` or `NODE_OPTIONS`, reach the build and the run, since the approved base already controls the binaries. Build code reaches whatever network the builder reaches, including the LAN and metadata endpoints, so review the recipe and the base. Builds pass empty proxy settings and use a direct connection, so the owner's Docker proxy settings and credentials never reach build code. A relock during a build lets that run finish on the earlier approval, and a host process with your rights can rewrite the lock. Legion reads its own plugin files without link checks, like it trusts its own code.

## Remote workers

A repository can send Claude Code or Codex members to an SSH worker on Windows, Linux or macOS. The worker runs the tool with the tools and files available to its login. Use a dedicated, trusted, unelevated login. A member can access that login's files, keys, account folders and other runs. Give the worker access only to what you are comfortable sharing, including the admitted code and the attachments supplied to each run.

### Set up a worker

1. Configure a `Host <worker>` alias in your OpenSSH config. Run `ssh <worker>` yourself and verify the host key fingerprint with a trusted source. Verify a changed key yourself before retrying. Legion uses strict host-key checking and disables key updates.
2. Install Legion and the stock account tool as the dedicated login. For runs, the worker also needs Git. Confirm that a non-interactive SSH session can find `legion` on PATH. Both sides must support exchange protocol 3. Legion versions can differ.
3. Run `legion add <tool> [--id <id>] --worker <worker>`. The preview includes first-use enrollment and creation or adoption of the stock account. Approve it once, then use the printed sign-in command. The account folder lives under the worker login. Use `ssh:local` or `ssh:container` for SSH aliases with those names. Other aliases can be entered with or without `ssh:`. Copilot, Foundry and custom programs require local placement.
4. To enroll separately, run `legion worker setup <worker>`. This also lets you prepare older protocol-3 workers that require enrollment before answering account previews. Setup and add require an unelevated login and verify the recorded worker identity on reuse.

Legion checks the effective config with `ssh -G` and its fixed options before connecting. Remove any setting named in a refusal. It rejects effective `SetEnv`, `SendEnv`, agent or X11 forwarding, local, remote or dynamic forwarding, connection sharing (`ControlMaster` and `ControlPath`), local or remote commands (`PermitLocalCommand`, `LocalCommand`, `RemoteCommand`) and host-key updates (`UpdateHostKeys`). The check sees settings after Legion's options have been applied. Sign-in uses the same checks with an interactive terminal.

`legion remove --id <id>` requires the account's runs to be settled first. A worker refusal keeps the host record. If the connection fails, Legion can remove the host record and tell you to remove the account on the worker yourself. Account folders are kept. To replace an enrollment, remove its accounts, run `legion worker remove <worker>`, then set it up again. The remove command changes the host settings. An alias that reaches a different enrolled identity is refused. Host setup and update skip remote accounts. Remote accounts are for member dispatches. To rename one, remove it and add the desired ID.

### Run and check progress

The worker receives the admitted commit and its tree and starts from a fresh shallow `legion-result` branch. Include any history the task needs in the brief. The overseer, channels, lease and journal stay on the host. The runner advances the run once through staging and a single start attempt. The worker supervisor advances a heartbeat counter about once a minute. Fifteen consecutive minutes without an advancing counter makes the host mark the run `lost`. Estimates are optional and affect only the `overdue` label in `wait`. If the host runner disappears, reconciliation marks it lost independently of the worker heartbeat.

`legion progress <id>` and MCP `progress` read the latest 64 KiB of available member output, with a line counting skipped bytes. This is an on-demand read while the worker still holds the run folder. `legion wait` reads the host journal without contacting the worker.

The worker seals a result after its supervisor confirms shutdown. On Windows a job object must report zero active processes. A worker whose SSH job prevents breakaway returns a failed start. On Linux the supervisor adopts and reaps descendants. On macOS it checks the process group and the descendants sampled while they were visible. A descendant that leaves the group through a parent that exits between samples can escape that check. If the supervisor cannot confirm shutdown, the result remains unsettled.

### Collect a remote result

The runner normally collects automatically. If a run is still unsettled, its repository lease holder runs `legion collect <id>`. A lost run collected later can become `done` or `failed` with `collected later`. A stopped run keeps its state and reason. Late collection of either outcome leaves its session unavailable for resume. When the host observes a stop before the checkout write, collection publishes available sealed diagnostics and leaves the branch untouched, even if the worker sealed a successful build. Resume a normally collected session on the same account, tool, worker identity and worker checkout path.

| Exit | Meaning |
| --- | --- |
| 0 | Settled, already settled or abandoned as requested. |
| 1 | Refused, including an indeterminate result, a missing lease or failed publication. Read the printed reason. |
| 4 | Worker unreachable. Retry once the worker is reachable. |
| 5 | Run still active. Wait and try again. |

SSH admission checks and reserves all output paths, including `<log>.member-stdout` and `<log>.member-stderr`. The reservations last through settlement. For Claude, collection also publishes the member stdout tail to the fallback path shown by `legion wait`.

Legion validates the sealed archive and checks any eligible build commits before importing. Output files publish by atomic hard link into absent destinations. Identical existing bytes can be reused. If other bytes are present, move the file aside and retry. Publication refuses and preserves unexpected files in its staging directory. Move those files aside before retrying. If the admitted checkout is dirty, Legion lists the dirty paths. Inspect them, preserve any edits you need, and restore a clean checkout before retrying. A clean checkout already at the checked result tip is reused. After the outcome is recorded, a cleanup retry only discards the worker's run folder and clears the remaining obligation.

If the outcome cannot be recovered, the owner can approve `legion collect <id> --abandon`. If stop reports a sealed result, Legion directs you to collect it. Otherwise it records your decision, releases the worktree and outputs, and attempts discard if stop answered. Giving up is final even if the worker seals a result later. If cleanup is unconfirmed, you may need to remove the named run’s files on the worker. Close the dispatch with MCP `dispatch_close`.

## Files and folders

| What | Where | Git history |
| --- | --- | --- |
| Personalisation and notes | `~/.legion/configuration/` | no |
| Guardian profile | `~/.legion/guardians/<id>/profile.md` | no |
| The `legion` command (a uv tool; its folder is `uv tool dir`, the command in `uv tool dir --bin`) | uv's folders | no |
| Running legion sessions and the stop file | `~/.legion/run/` | no |
| Windows command replacement or removal log | `~/.legion/temp/uv-tool.log` | no |
| New account config folders (a copied folder lands here too) | `~/.legion/agents/<id>/` | no |
| Portable prerequisite tools | `~/.legion/tools/<tool>/` | no |
| Cross-project knowledge wiki (optional, llm-wiki) | `~/.legion/knowledge/` | no |
| Repo workflow configuration | `<repo>/.legion/configuration/` (`project.json`, `workflow.md`) | inner for Private; code repo for Shared |
| Repository Guardian ID | `<repo>/.legion/guardian` | no |
| Repo scripts and their index | `<repo>/.legion/scripts/`, `index.md` | inner for Private; code repo for Shared |
| Overseer handoff | `<repo>/.legion/state/handoff.md` (branch and base, stage, running workers, next action, decisions and evidence) | inner for Private; code repo for Shared |
| Strategy and history | `<repo>/.legion/state/goals/`, `backlog/`, `history/` | inner for Private; code repo for Shared |
| Local specs and plans | `<repo>/.legion/docs/specs/`, `plans/` | no |
| Agent scratch files | `<repo>/.legion/temp/` | no |

The [repository layout](../plugins/legion/skills/legion-repository/references/layout.md) defines ignores and Git ownership. Private uses `.legion/.git`, with an outer ignore local to Git and shared across worktrees. Shared uses the code repo's `.gitignore` and rules file. Setup seeds new handoffs with LF line endings. The lease guard lives in the code repository's Git directory so it can protect the lease while dismiss removes `.legion/`.

Each strategy item is a JSON file. Goals, milestones and backlog items have editable Markdown companions. Sibling order is in `order.json`. Closed work leaves a receipt in strategy history (`history/goals-<year>.md`, `history/backlog-<year>.md`). See [strategy commands and tools](#strategy-commands-and-tools) to find it.

## Knowledge baseline

Knowledge is optional and uses the llm-wiki plugin. Choose it during `legion setup` or run `legion setup --knowledge`. The overseer consults the hub before planning and when a failure looks familiar, and reflects when a milestone closes. It proposes a lesson only when the milestone taught something that would change work in any project, shows it set apart as a knowledge gate, and files it only on your yes. Most milestones propose nothing.

Legion ships its baseline as a public checkpoint. When knowledge is enabled, the overseer uses the wiki plugin to verify the bundle before import. It skips a checkpoint that is already active or fails verification. The overseer imports and compiles a verified new checkpoint in a topic named `legion-baseline-<12 hex>`, archives the previous active baseline if there is one, and then records the new topic in `<hub>/.legion-baseline.json`. A blocked import remains pending until the blocker clears. Codex and Copilot can read the active baseline as Markdown.

The knowledge baseline contains a method index and the full Milestone finalisation, Repository Topology, Documentation Stratification, and Constructive Dissent methods. When planning, adding a backlog item, or naming or starting a milestone, the overseer checks the index, opens only methods that apply, and turns them into concrete task instructions. Constructive Dissent shows as one warning headed `LEGION WARNING GATE - Constructive Dissent` at the start of the overseer's reply to the owner; the work continues and the owner decides. A member reports a material discovery to the overseer in its report, with the evidence and the consequence, in ordinary prose. The skill rules and milestone closing prompts work with knowledge disabled.

Legion reads your notes and topics first. Your lesson wins wherever its stated scope applies, and the baseline fills gaps. If they conflict, the overseer cites both and tells you which lesson applies. To contribute a general lesson, review the overseer's public rewrite, exact diff and destination. If you say yes, the overseer opens a pull request adding the lesson under `docs/knowledge-sources/legion-baseline/`. See the [knowledge skill](../plugins/legion/skills/legion-knowledge/SKILL.md).

### Move knowledge

The overseer explains both ways when asked and acts only after the owner's yes.

- **Whole hub, same owner:** the hub is a git repository (setup creates it). Push it to a private remote and clone it as the hub on the other machine. Never push it to a public remote.
- **Checkpoint, another person or project:** the wiki's `checkpoint create` writes a sealed bundle into a repository after a mandatory privacy scan, with an audience of `private`, `team` or `public`. The other side runs `checkpoint import --wiki <name>` and receives it as source evidence; local articles are never overwritten.

## Skills

| Skill | Job |
| --- | --- |
| `legion-personalisation` | Your accounts, routing, channels and projects |
| `legion-repository` | Repo layout, scripts index, rules-file block |
| `legion-overseer` | Takeover, milestone flow, task loop, reviews, handoff |
| `legion-member` | The working agent's contract and report |
| `legion-knowledge` | Consult and grow the cross-project wiki |
| `legion-telegram` | Set up Telegram and use it to send and receive messages |
| `legion-teams` | Set up Teams and greet or reply from a Codex Guardian |
| `legion-voice` | Recommend offline voice recognition and spoken replies |
| `legion-claude`, `legion-codex`, `legion-copilot` | Run each CLI, check its limits, add or rename accounts |

## Works with method skills

legion decides who does the work, where, and where the record lives. How one piece of work is done (brainstorming, planning, test-driven development, debugging, code review) comes from the method skills you have installed, such as superpowers. The repo rules block that `legion-repository` adds sends tasks to your legion accounts and plans to the repo's configured paths.

To try Legion on Linux with real accounts without touching your own setup, use the [usage playground](../tests/playground/README.md#usage-run-with-real-accounts).

License: [MIT](../LICENSE).
