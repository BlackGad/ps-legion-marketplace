# Technical reference

Installer options, CLI guides and repository details for maintainers and power users.

The Windows and POSIX bootstraps select `legion install`, `legion update` or `legion uninstall` from their options. [Installer parameters](#installer-parameters) maps the spellings.

## Requirements

- [uv](https://docs.astral.sh/uv/) on every machine. The bootstrap installs it after asking when it is missing; legion itself runs in Python through uv, and uv downloads the Python it needs.
- On Windows: the built-in Windows PowerShell 5.1 (or PowerShell 7) to start the bootstrap.
- On macOS and Linux: `sh`, `curl` and `tar`.
- At least one of: Claude Code, Codex CLI, Copilot CLI.

## Install

The install one-liners are in the [README](../README.md#install). The bootstrap script comes from the `main` branch, but it downloads the legion code archive from the `stable` branch (the latest release) unless you ask for `main` (`-Ref main`, `--main`). The archive supplies the Legion command. The version legion reports is read from the `plugin.json` of the plugin installed in each tool, not from the archive: if an older plugin is already installed and enabled, the installer can skip it, so a newer bootstrap run over it may still report the older version until you run an update. A local checkout uses its own files instead.

The bootstrap obtains uv and runs the selected Legion command. On Windows it runs in Windows PowerShell 5.1 or PowerShell 7. If uv is missing, it says so and asks `Install uv now? [y/N]`; after a yes it reads the latest uv release from GitHub, downloads the archive for your system, checks it against the release's SHA-256 digest (a mismatch deletes the download and stops) and publishes `uv` to uv's default folder (`~/.local/bin`, or `UV_INSTALL_DIR` / `XDG_BIN_HOME`; extracted privately first, run once to check it works, then renamed into place). uv is a global helper like git: legion never removes it. POSIX needs no sudo. Every download must be HTTPS, redirects included. If Python 3.12 is missing, `-DryRun` (`--dry-run`) only says so; an ordinary run asks before uv downloads it.

The bootstrap announces preparation and runs the selected verb through `uv run` in a temporary environment. It uses the local checkout if the script runs from one and downloads the archive from the fixed Legion repository otherwise. The plan names the marketplace source, asks `Apply? [y/N]` when there is work, and treats closed input as no. The bootstrap can also ask for missing prerequisites. Use `-Yes` for the PowerShell bootstrap, `sh -s -- --yes` for the piped POSIX bootstrap, or `--yes` for the Legion CLI to approve the plan without the question. For a POSIX bootstrap with a directly supplied yes or no, run the script from a file so its stdin can carry the answer.

One `uv tool install "<plugin folder>[mcp]" --constraints <exported uv.lock> --reinstall` installs the command from the newest successful plugin copy or from the explicitly selected checkout. Install and setup can run `uv tool update-shell` with the same approval. This edits the shell profile or the Windows user PATH. If Legion is unavailable in the current terminal, open a new terminal first. Add the uv tool folder named in the result only if the command is still unavailable. Update leaves PATH alone and says `Nothing to do. Legion is already up to date.` when there are no changes.

By default, the script installs legion for every installed coding CLI, using the targets below. If none is installed, it says so and prints each CLI's install hint; add an account with `legion add <tool>`, which installs the CLI. Repeated runs skip completed steps and preserve hook approval.

### Install and update targets

Install, update and uninstall use the same target discovery.

- Each CLI has one outlander folder when its stock command is on PATH. The folders are `~/.claude`, `~/.codex`, and `~/.copilot`. Target discovery ignores `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, and `COPILOT_HOME`. Accounts come from matching `agents[].configDir` in `~/.legion/configuration/personalisation.json` and use the recorded command when provided. A leading `~/` or `~\` expands against the Legion home. Linked spellings of the same folder run once.
- Plain install skips completed steps. Update refreshes installed copies, including disabled ones, and uses the install steps when a copy is missing. Legion reads versions from manifests on disk and checks marketplace registration and enabled state through the CLI. Missing recorded folders can be created by installation.
- Install, update and uninstall show the plan, ask `Apply? [y/N]` once, then print each step as it runs. Skipped targets appear as `already done`. A plan with no work prints `Nothing to do` and exits successfully without asking. A failed target appears as `failed: <reason>` in the results table. Other targets continue, and the command exits 1 after printing the table and result. `-Yes` skips the question. `-DryRun` reads listings, shows the commands it would run and ends with `Nothing changed (dry run).`
- For install and update, a registered target whose command is missing reports a failed row. Uninstall reports that it skips folders whose command is missing.
- The update one-liners are in the [README](../README.md#update-and-uninstall). Run `legion` in the repository afterward to load the updated skills.


### Running sessions and the stop event

Each `legion mcp` server and `legion run` wrapper registers its process id in its legion home's `.legion/run/` folder. The wrapper includes the account and marks member runs. `legion limits` counts live member registrations by account. An update stops legion processes registered under its own legion home only. A full uninstall uses the same stop event immediately after approval, before removing plugins, changing PATH or purging the knowledge hub.

On Windows, a plain update with a registered ancestor refuses before changing any plugins or starting the stop event or uv. The ancestor keeps the tool files open. Close your Legion session, run `legion update` from a terminal, then reopen Legion. Update checks and dry runs are available from the session.

Registered processes check for the stop file about once a second. A `legion run` wrapper ends the account's whole process tree by process id. The calling process and its ancestors are exempt. On macOS and Linux, an update asks you to restart the calling session if an ancestor is registered. Legion waits up to 30 seconds for the other registered processes to exit, even after they remove their registration files. On Windows it also waits for the registered processes' Legion launchers to exit so they release the executable. It removes stale registrations. If any process remains, legion lifts the stop file and asks you to close those sessions and run the command again. The uv step is skipped. A full uninstall also skips plugin, PATH and hub changes in this case.

On macOS and Linux, uv replacement and removal run in the foreground and report their result in the terminal. A failed foreground uv install reports the failure in the terminal and exits with status 1. On Windows, an install or update running from the installed uv tool schedules replacement after it exits. The command reports when it schedules the helper. The detached Python helper waits up to 60 seconds for Legion to exit before running uv or purging folders. It records uv's output, exit code and handover errors in `<home>/.legion/temp/uv-tool.log`. `legion status` flags failures recorded in the handover log. A wait timeout skips uv and folder deletion. The helper still removes the stop file and any temporary constraints. If the helper is interrupted, the stop file expires after ten minutes. On Windows, if uv reports locked files, close the sessions that have them open and retry from a separate terminal.

`legion run` repeats the session id Codex reports as `legion: session id <id>` on stderr. The overseer can resume a stopped Codex member when that id is in the handoff. It reruns Claude and Copilot members, and Codex members without a recorded id, from the handoff's task file. See the [task loop](../plugins/legion/skills/legion-overseer/references/task-loop.md#legion-run-and-updates).

### Overseer self-update

The overseer uses `legion update --self --yes` from its repository after the owner approves the update. The command checks for a saved handoff, a live lease owned by the calling session, and a registered launcher. It prints `skip: self-update (already current)` when there is no update to apply and leaves the session running. If another registered launcher or member is running, self-update refuses and gives its process ID. Claude uses the conversation saved by the launcher. Codex uses the thread ID saved with its lease. For Copilot, the owner supplies the current conversation ID from `/session id` for `--session-id <id>`.

The detached worker starts with the same Legion code as the requesting command. An installed uv tool copies its environment so the worker can keep running during replacement. A request from an isolated checkout uses that environment. If the worker fails to start, the request writes the failure result and the current overseer keeps running. Once the worker starts and the request exits, the worker stops the registered sessions and waits for their launchers. Current launchers treat the planned stop as a successful exit. The update stops on a failed target before replacing the installed command. If uv replacement fails, it restores the previous command. Plugin changes completed by earlier steps remain applied. The worker starts the saved account with its original repository, channels and arguments, adding the CLI's resume arguments for the current conversation. On Windows it opens a new console minimized on the taskbar, without taking focus, and uses a detached pseudoterminal on macOS and Linux. The resumed overseer takes the stale lease and continues from the handoff.

The worker checks the registered stable release, enabled plugin, installed command and managed wiki pin before stopping the running overseer. After stopping it, the worker records the current stage in `.legion/temp/self-update.log`. A failed command is named in the result line, and the local log includes its exit code and up to five final output lines. The worker gives each update command up to three minutes. On timeout, it ends the command's process tree and goes through recovery. The replacement launcher keeps running independently after the worker confirms its lease and exits.

The result records a successful restart when the replacement overseer takes the lease within 90 seconds. The resumed overseer uses `legion lease take --tool <tool> --account <id>` with the same tool and account as before the restart, then reports the result on every connected channel. The explicit identity also works with a 0.24.0 launcher registration, which records only the PID. If the relaunch exits early or misses the deadline, the worker tries the configured Telegram destinations directly and records the outcome of each send as a count in the local result. For manual recovery, open Legion in the same repository and read the saved handoff. Worker diagnostics, including import errors during startup, are in `<home>/.legion/temp/self-update.err`. The temporary uv recovery copy also lives under `<home>/.legion/temp/`.

When the installed version is 0.23.1, give the running overseer this command or point it to this guide in the checkout. It starts the same update command from the newer release with uvx. Run it from the launched overseer's repository after a release with self-update is published.

```text
uvx --isolated --refresh-package legion --from "legion[mcp] @ git+https://github.com/BlackGad/ps-legion-marketplace.git@stable#subdirectory=plugins/legion" legion update --self --yes
```

For a checkout, use `uvx --isolated --from "<checkout>/plugins/legion[mcp]" legion update --self --yes --source "<checkout>"`. The 0.23.1 launcher may report the planned stop as a failure with exit code 143 on Linux or 15 on Windows. Check `.legion/temp/self-update.log` for the update result.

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

`-Source <source>` in PowerShell and `--source <source>` in the POSIX bootstrap select a GitHub marketplace or a local checkout for install and update. The default is `BlackGad/ps-legion-marketplace`. To test a checkout on Linux, run `sh /work/legion/install.sh --source /work/legion`. Legion applies changes to an explicitly selected checkout even when its version stays the same. A repeat with identical contents and registrations does no work. `-HomeRoot <folder>` uses that folder as the home for `~/.legion` and the files the installer writes, for a test or an alternate home; the default is your real home. `-Ref release|main` picks the track (default `release`, the `stable` branch). To follow `main`, add `-Ref main` to the install line; to switch tracks, select the desired source and ref explicitly. The catalog comes from the bundled `tools.json` for the default source on the release track, and from the remote `tools.json` of the chosen source and branch otherwise (`-Ref main` included); a local checkout as source uses its own file. Remote dry runs read it once. The shared catalog stays readable by the 0.23.1 installer.

Run `legion add <tool> [--id <id>]` to create an account in `~/.legion/agents/<id>`. Run the login command shown in the results and sign in once. Start the overseer with `legion --account <id>` or `legion pick`. Setup installs a missing CLI and installs legion in accounts that need it under the same approval. Use `legion update` to upgrade an installed copy. The matching tool's account guide also describes configuring an existing account's CLI program.

### Version checks and catalog revisions

Overseer sessions check for a newer legion version once a day and show a notice when one is available. Say "check legion updates" for a fresh check, or "update legion" to start the update conversation. A launched overseer can [update itself](#overseer-self-update) after approval. Checks never install updates. Update checks always read the `plugin.json` on the `stable` branch, which moves only when a release is published, so a notice always means a published release. That holds for an install that follows `main` too: the notice compares with the latest release, not with `main`; `legion update` itself follows the marketplace track the install registered. The notice names `legion update`. Run `legion update --check --force` for a fresh check; `--force` refreshes `~/.legion/temp/update.json` and reports check failures.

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

Uninstall then install is an upgrade: your settings, notes and account folders stay in place. The one-liners are in the [README](../README.md#update-and-uninstall).

Uninstall previews the removal plan, asks `Apply? [y/N]`, prints progress, and ends with a results table and a result line. Use `--yes` to approve the plan or `--dry-run` to preview it. It stops registered Legion sessions and waits for their launchers on Windows, then runs each target CLI's plugin and marketplace removal commands. If a target fails, the other targets continue and the command exits 1 after the table. On macOS and Linux, uninstall runs `uv tool uninstall legion` and reports the completed removal. On Windows, the helper runs it after Legion exits and plain uninstall names the handover log. Your settings, notes, account folders, logins, repositories, CLIs and uv stay, along with uv's PATH entry.

Setup also puts the knowledge hub under git so a bad compile or a mistake can be undone: a new hub, or an existing hub that is not a repository, gets `git init`, a `.gitignore` with `.sessions/` and one first commit (a repeat prints `skip: knowledge hub git repository (already done)`; a hub that already is a repository is left alone). The commit uses your own git identity, or `legion` / `legion@localhost` for that repository only when none is set; the global config is never changed. Without git, setup prints one line and continues. `legion status` says when the hub is not a repository.

When knowledge is enabled, uninstall also removes the llm-wiki plugin and marketplace from the registered accounts and keeps the hub and its pointer. Legion manages llm-wiki only in accounts. Outlanders keep any manual wiki installs.

If the bootstrap needs to download uv for uninstall, it keeps the verified executable in a separate system temp folder for the detached helper to use. The bootstrap removes its project environment and leaves the executable folder for system temp cleanup. The helper deletes approved purge folders when `uv tool uninstall legion` succeeds or when the tool is already absent. If uv fails to launch or exits with an error, the helper retains those folders and the log. It closes the log before deleting its folder and retries locked files during deletion on Windows. A directory link is removed without deleting its target.

For a full removal, run `legion uninstall --purge` or use `-Purge` in the PowerShell bootstrap or `--purge` in the POSIX bootstrap. Purge also removes recorded portable-tool entries from the user PATH and deletes `~/.legion`, including settings, notes, account folders, Legion-made logins and the footprint index, after uv succeeds. On Windows the deletion is scheduled. Purge does not link to a log it deletes. If a hub exists at `~/.legion/knowledge`, purge asks separately whether to delete it. `--yes` and `-Yes` approve only the plan. Declining or closing input at the hub question keeps the hub. Outlander folders and repositories stay. Stock CLIs manage their own plugin caches, so cache directories in the standard CLI folders can remain after purge. To repeat removal after the `legion` command is gone, use the bootstrap with its uninstall or purge option.

## First run

Owner files are `~/.legion/configuration/personalisation.json` and `configuration/notes.md`; the update cache is `temp/update.json`, tool downloads use a throwaway `temp/install-*` folder, `run/` holds the running sessions' registrations and the stop file, and every account starts through `legion run`, which belongs to the uv tool.

The footprint index is `~/.legion/footprints.json`. It records what legion needs to find again: the user PATH entries of the portable tools it installs.

After installing legion, ask any tool to add accounts, or run setup from a clone or installed plugin folder:

```text
legion add claude
```

This shows the plan and asks `Apply? [y/N]`. Answer `y` in the terminal or pipe a yes into the command. Pressing Enter or closing input declines. Use `--yes` when you have already approved the plan.

Setup installs a missing CLI first, then adds the account and installs legion before login. It shows plugin commands and their output as they run. For a new account, the result includes `log in: <command>`, which starts the tool itself with the account's folder variable set. Run it once outside legion and log in. `legion` and `legion pick` start only the overseer. If CLI installation fails or needs a new terminal, retry the add after the tool is available. If the account was added and the plugin failed, run `legion setup` to finish. Setup writes:

- `~/.legion/configuration/personalisation.json`: account folders and any later verified channel bindings. Validated against `plugins/legion/schemas/personalisation.schema.json`. It never holds tokens.
- `~/.legion/configuration/notes.md`: free-form preferences and lessons.

For every Claude account, setup adds the permission rule `Bash(LEGION_ROLE=member *)` to its `settings.json` so the overseer can start legion members without a prompt. Setup also fills missing `attribution.commit` and `attribution.pr` values with empty strings to turn off Claude's default commit and pull request attribution. Setup preserves values you have already set and reports `skip: attribution in <folder> (already done)` on repeat.

Setup also installs the `legion` command as a uv tool (`uv tool install`, from the plugin copy, pinned to the plugin's `uv.lock`). Inside the same yes, setup and the installer run `uv tool update-shell`, which edits your shell profile or, on Windows, your user PATH so the tool folder is on PATH; the plan shows that line before consent and a dry run lists it. If the tool is already installed and its folder is missing from PATH, `legion status` reports it and setup offers to run just `uv tool update-shell` for the command. On Windows this checks the saved user and machine PATH. On macOS and Linux it checks the shell's current PATH. Without a yes nothing is installed or edited. Legion records only what it adds itself: a permission rule you already had stays yours. Open a new terminal if needed.

Run `legion status` before making changes. It has separate `accounts` and `outlanders` headings and reads plugin versions from disk without launching the coding CLIs. The outlanders heading appears when a stock command is available. `legion status --json` and the MCP `status` tool include an `outlanders` list. Before setup, with no stock CLI on PATH and outside an orchestrated repository, status prints:

```text
no legion settings yet at "<home>/.legion/configuration/personalisation.json". Run legion add <tool> to add an account.
knowledge: off (not asked)
repo none
```

`legion setup` finishes setup for recorded accounts. Setup and the first-run check look for both the marketplace registration and an enabled Legion plugin in each account. A completed plan prints `Nothing to do.` The plan shows prerequisite repairs, such as a Node.js that is on PATH but does not run, on its `cli` line, so apply does nothing the plan did not show. With `legion --home <home> setup`, the commands setup writes carry that home, so `legion` reads that home and not the real one. Adding the same tool again without an explicit id creates another account. When the plan needs the remote installer, it names the download.

### Legion commands

These are the main commands; `legion help` lists all of them:

| Command | What it does |
| --- | --- |
| `legion setup [--yes]` | Finish setup: settings, commands, legion in every account |
| `legion setup --knowledge/--no-knowledge` | Turn llm-wiki on or decline it. A hub that needs no changes and accounts with the pinned plugin already enabled appear as `already done` in the setup results. Turning knowledge off after an opt-in removes the wiki plugin and marketplace from every account and keeps the hub and its pointer. If knowledge was never enabled, a decline leaves manual installs in place. The choice is part of the setup plan. Use `--yes` to apply it without a prompt. |
| `legion add <tool> [--id <id>] [--yes]` | Create a subscription account and show its login command |
| `legion add <tool> --id <id> --provider foundry --endpoint <url> --deployment <name> --default <name> [--yes]` | Plan and ask before creating a Foundry account. Use `--list` for read-only discovery. |
| `legion remove --id <id>` | Remove an account; keep its folder |
| `legion status` | Show accounts, outlanders, channels, knowledge, this repository and one strategy line (current goal, milestone and tasks, what it waits on, backlog count) |
| `legion goals list` / `legion goals show <id-or-title-part>` | List goals with the current goal and milestone expanded, or show one goal with its milestones and queue. Both accept `--json` and `--all` |
| `legion backlog list` / `legion backlog show <id>` | List parked requests, ordered first, or show one. Both accept `--json` and `--all` |
| `legion [--no-channel]` | Start the overseer here, set up if needed; resumes the last conversation (see [launcher defaults](../plugins/legion/skills/legion-personalisation/references/launcher.md)) |
| `legion pick [--no-channel]` | Choose which account leads the overseer |
| `legion check push --repo <path> --base <ref> [--body <file>]` | Check commit attribution and optionally the pull request body |
| `legion limits [--id <id>] [--json]` | Show live members and the last usage reading with its age. Repeat `--id` to select accounts. JSON requires explicit IDs |
| `legion limits --id <id> --ping [--timeout <seconds>]` | Check one account. Sends a real prompt in a disposable working folder that Legion cleans up when the probe ends, or checks the Azure token for Foundry. The prompt can consume quota |
| `legion lease take\|status\|release` | Take, check or release this repository's overseer lease; the overseer skill runs it |
| `legion install [--source <source>] [--ref release\|main] [--dry-run] [--yes]` | Install legion in the available CLI targets and set up the legion command with uv |
| `legion update [--source <source>] [--ref release\|main] [--dry-run] [--yes]` | Update every listed target along the registered marketplace track (release or `main`). One question covers them all, and `--yes` skips it. On Windows, run from a terminal after closing the Legion session. Registered processes exit before uv replaces the command |
| `legion update --check [--force]` | Check for a newer release; `--force` refreshes the cached result |
| `legion update --self --yes [--source <source>] [--ref release\|main] [--session-id <id>]` | Stop, update and resume the launched overseer. Supply the conversation ID for Copilot |
| `legion uninstall [--purge] [--dry-run] [--yes]` | Remove legion (running sessions are stopped first); purge also removes settings, notes and legion-made logins |
| `legion help` | Show this list |

#### Strategy commands and tools

Lists put owner-ordered items first and undecided items after them. The overseer starts work from the approved order. On an exhausted queue, current work records what it is waiting on and the overseer asks you which item to take next. Task numbers are fixed within a milestone, including across reorders and parallel runs. Both `goals list` and `goals show` label open dropped tasks `(dropped)` when displaying the task list. Goals, milestones and backlog items can carry a tracker reference, shown in listings as a marker such as `github#142`.

The MCP read tools `goals` and `backlog` return the same JSON as the corresponding commands. Pass `action` as `list` or `show`, `id` for `show`, and optional `all` and `repo`. `--all` adds archived summaries from the history indexes. For a closed task, find its receipt in `goals list --all`. For a closed goal, milestone or backlog item, use `show <id> --all`.

Strategy writes use the MCP tools `goals_write` and `backlog_write` with `action`, `item` and optional `repo`, `why` and `target`. Actions are `add`, `set`, `move`, `reorder` and `close`. `backlog_write` also offers `pick_up`. `target` carries the kind and parent IDs for creation and pick-up. An edit, move, close or pick-up checks the full item's read `revision`. If an item changed, the tool says `changed since you read it; read it again`. Reorder supplies the full new order for the collection. A close stores the outcome and reason in history and removes the open item. Closing or dropping a goal with any remaining milestone returns `goal <title> has unclosed milestones; close or drop them first`. Pick-up creates the chosen goal, milestone or task with `fromBacklog` and closes the parked request in one Git commit. For a task, any tracker reference stays with the archived backlog item in Git. Writes run inside the MCP server, need no lease and are refused in member sessions (`Legion members cannot write strategy items`). A write outside an orchestrated repository returns `this repository is not orchestrated`. Each effective write is one Git commit of its own paths in the repository that owns `.legion/state`, leaving unrelated staged work alone. See the [MCP action guide](../plugins/legion/skills/legion-overseer/references/read-tools.md#strategy).

`goals_write close` archives a `done` or `dropped` task with its number, title, date, outcome and `why`, then removes its JSON and order entry in the same commit. Closing a milestone removes its remaining tasks with it. The overseer closes delivered small requests individually in the standing **Small requests** milestone. See [Side work](../plugins/legion/skills/legion-overseer/references/roadmap.md#side-work).

Legion saves readings under `~/.legion/temp/limits/`. Renaming an account moves its reading, and removing an account deletes its reading. Codex finds the session file by the ID reported by that run or ping. Claude reads usage events from the stream and writes the final response as the Markdown report fallback for members. Failed ping diagnostics are omitted from saved readings. Claude and Codex show `unknown` until a reading is available. Foundry shows `pay per use` and the saved default deployment. Copilot shows `no readout`. A text ping shows progress and ends with one result line. JSON and the MCP limits tool include `running`, `observed_at` (Unix seconds), and the `used` and `left` values for each window.

The owner command also accepts these account, channel and repository verbs:

| Command | What it does |
| --- | --- |
| `legion account add --id <id> --tool <tool> [--command <path>]` | Repair an existing subscription account or set its CLI program |
| `legion account rename --id <id> --new-id <new>` | Rename an account id; keep its folder |
| `legion account models --id <id> [--deployment <name> --default <name>] [--alias <a>=<b>] [--standard] [--list]` | Show or change a Foundry account's deployments |
| `legion channel add --id <id> --kind telegram --target <chat> --account <account>` | Bind a Telegram destination to an account |
| `legion channel check --kind telegram --account <account>` | Show channel prerequisites without launching a tool |
| `legion channel remove --id <id>` | Remove a channel binding |
| `legion telegram menu [--account <id>]` | Set the bot's command menu |
| `legion repository setup --repo <path> [--mode shared] [--gate <command>] [--rules-file <file>]` | Set up repository orchestration |
| `legion dismiss [--yes]` | Release this repository from the legion and report the results |

After the installed version changes, Legion checks for pending setup work when you launch the overseer, run `legion status` for text output, run `legion setup` or add an account. It shows a Finish plan when work is pending and applies steps that need no new approval, such as restoring missing notes. If steps still need approval, it points you to `legion setup`. Legion records the version in `~/.legion/version` after a successful check. If the check fails, Legion prints the error to stderr, continues your command and retries on the next eligible command.

`dismiss` shows its plan, then asks `Apply? [y/N]` (closed input means no, and `--yes` skips). It removes the legion orchestration section from `AGENTS.md`, `CLAUDE.md`, or the rules file named in `.legion/configuration/workflow.md`, including for setups that predate the edits record. It reverses external edits recorded in `.legion/configuration/repository-edits.json` and lists any unrecorded legion ignore lines it leaves in `.gitignore` or the Git exclude file. Shared file changes stay uncommitted for review. Dismiss removes lane worktrees under `.legion/temp/`, runs `git worktree prune`, then deletes `.legion/`. A Private repository warns first that its legion history goes with the folder. It refuses in a member session and while another live session holds the overseer lease. A repository without legion prints `skip: legion in this repository (already dismissed)`.

A bare `legion` creates Private orchestration by default; ask the tool for [Private or Shared](../plugins/legion/skills/legion-repository/SKILL.md#choose-where-notes-live) storage and a repository check command when needed. Each repository's overseer has its own Telegram bot folder, `~/.legion/channels/telegram/<channel id>`; the launcher points the session at it.

On Telegram, Claude sessions can download incoming audio to a local file. The Codex inbox receives text or captions and cannot fetch audio. Both the Claude plugin and Legion sender send audio as a document. See [Telegram audio](../plugins/legion/skills/legion-telegram/references/send.md#audio-in-and-out).

For offline voice recognition and spoken replies on any channel, see [legion-voice](../plugins/legion/skills/legion-voice/SKILL.md). The overseer sets it up with the owner's approval in `<home>/.legion/temp/voice`, shared across repositories. uv and ffmpeg are host prerequisites.

The console and each connected channel are equal; the rules are in the [personalisation skill](../plugins/legion/skills/legion-personalisation/SKILL.md#identity-and-hard-rules).

Runs pass no model flag by default; a flag is passed only when owner notes name a model or allow a tier ([model tiers](../plugins/legion/skills/legion-overseer/references/task-loop.md#model-tiers)). Without owner preferences the overseer follows [default routing](../plugins/legion/skills/legion-overseer/references/task-loop.md#default-routing).

The [launcher guide](../plugins/legion/skills/legion-personalisation/references/launcher.md) covers saved launches, account selection and channel defaults.

Foundry agents use one Azure endpoint per agent, such as `https://<resource>.cognitiveservices.azure.com`, and the owner's `az` login. For an explicit provider configuration request, use the matching account guide with values already supplied by the owner. Model preferences for work remain in notes.

Manage accounts through the account's tool skill. See the shared [terms](../plugins/legion/skills/legion-overseer/references/terms.md) for account actions and model preferences.

#### Push check

Run `legion check push --repo . --base <ref>` before pushing. Use a ref or commit that refers to the last commit you want to exclude. The command checks each commit in `<ref>..HEAD` for `Co-Authored-By:` trailers, `Generated with` footers, and an author email different from the repository's effective `git config user.email`. Add `--body <file>` to check the proposed pull request body for the same footer before publishing it.

The check is read-only. It prints one line per finding and exits 1 if it finds any. A clean check prints `push check: ok` and exits 0. Set `user.email` before running the check.

### Telegram command menu

Run `legion telegram menu` after pairing the bot or after allowing a new chat. The command uses the active `TELEGRAM_STATE_DIR` when set. Otherwise, it uses `channels/telegram` under `CLAUDE_CONFIG_DIR` or under `~/.claude` by default. Pass `--account <id>` to use `channels/telegram` under that account's configured directory.

Legion reads the bot token from the selected folder's `.env` in-process and keeps it out of the output. It compares the five fixed commands against the bot's default menu and the menu for each chat in `access.json` under `allowFrom`. A chat-specific menu takes precedence over the private-chat menu the Telegram plugin sets on startup. Legion updates only scopes that differ and ends with `set: telegram menu` or `skip: telegram menu (already done)`.

## Modes

The `legion` plugin lets Claude Code, Codex CLI and GitHub Copilot CLI share one way of running multi-agent work in a repository. One session acts as the **overseer**: it plans, hands tasks to working agents on your other accounts, reviews their results and keeps a tracked handoff, so any of the three tools can pick the work up later. Working agents (the **legion**) do one task each and report back.

A hook at session start decides the mode:

| Mode | When | What happens |
| --- | --- | --- |
| Member | The overseer started this process with `LEGION_ROLE=member` and `LEGION_TASK` | One task, local commits, a report, and read access to strategy |
| Overseer | You say continue, progress or next in a repo with `.legion/state/` | Takes the lease, reads current work items and the handoff, and continues the work |
| Setup | You ask to set up orchestration | Creates the repo layout |
| Ad hoc | Anything else | Nothing changes; an orchestrated repo shows one hint line |

A session you start yourself is never a legion member.

The hook is a small Python script in the plugin copy. `uv` starts it with Python 3.12 or later, offline and without downloads. When uv or Python is missing, the hook prints one line asking you to run the legion installer, and the session starts normally. Update notices use the local cache. With knowledge on and a hub present, the overseer hook lists owner topics and the completed active baseline. It ends with `Legion baseline <id> (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".` if the shipped checkpoint lacks a matching valid completion record and live topic. An unreadable bundle produces no notice. Members never get that line.

Legion passes the configured home when it starts an account for the overseer or a member run. The hook uses the login home by default. When starting a host directly for an alternate `legion --home` installation, set `LEGION_HOME` to the same absolute path. See the [definition of `<home>`](../plugins/legion/skills/legion-overseer/references/task-loop.md#run-command). If the CLI receives Legion's `.legion` data folder as the home, it exits with code 1 and names its parent.

The hook reports whether a repository lease file is present. `legion lease status`, `legion lease take`, and `legion status` check whether the process in the lease is still live.

From a Legion-launched session, run `legion lease take`. The launcher records the account and tool for its process, and the command looks up that registration in its process ancestry. `legion --home <home> lease take` looks up the registration in the specified home and takes precedence over `LEGION_HOME`. An explicit `--tool` or `--account` overrides the corresponding value. After a self-update or whenever launcher identity is unavailable, run `legion lease take --tool <tool> --account <id>`. Add `--repo <repo>` when taking the lease for a different working directory.

On Windows, `legion status` also warns when a bound channel's launch flag is absent from a recognized native CLI session, including outside an orchestrated repo. Members, unknown or ambiguous accounts, and unsupported or unreadable sessions stay silent.

## Security: legion runs without a sandbox

Legion workers run with your full user rights so they can edit, run checks, and commit using your installed SDKs, user PATH, and tools. Sandboxes can hide installed tools; agents then download their own SDKs and drift from your machine's setup. Before the first legion dispatch, the overseer explains this and asks once. It records approval or refusal in notes and follows that answer without asking again.

The overseer starts legion only inside an assigned repository worktree and only for planned tasks. Workers must stay inside that repository or worktree, never push or touch other folders, and never download or install an SDK, runtime, package manager, or tool. If a needed tool is missing or the wrong version, they stop and report it so the overseer can ask you. These safeguards are instructions, not an enforced access boundary. Reviewer runs keep their read-only restrictions.

The plugin's local MCP server exposes `status`, `limits`, `goals`, `backlog`, `goals_write` and `backlog_write`. Members may call `goals` and `backlog`. Either member marker, `LEGION_ROLE=member` or `LEGION_TASK`, causes the server to refuse account status, limits and strategy writes. The handoff requires the overseer lease. Strategy writes use short locks and revision checks and run independently of that lease.

To opt out, leave legion unused. To limit its use, route legion only to accounts you trust.

## Files and folders

| What | Where | Git history |
| --- | --- | --- |
| Personalisation and notes | `~/.legion/configuration/` | no |
| The `legion` command (a uv tool; its folder is `uv tool dir`, the command in `uv tool dir --bin`) | uv's folders | no |
| Running legion sessions and the stop file | `~/.legion/run/` | no |
| New account config folders (a copied folder lands here too) | `~/.legion/agents/<id>/` | no |
| Portable prerequisite tools | `~/.legion/tools/<tool>/` | no |
| Cross-project knowledge wiki (optional, llm-wiki) | `~/.legion/knowledge/` | no |
| Repo workflow configuration | `<repo>/.legion/configuration/` (`project.json`, `workflow.md`) | inner for Private; code repo for Shared |
| Repo scripts and their index | `<repo>/.legion/scripts/`, `index.md` | inner for Private; code repo for Shared |
| Overseer handoff | `<repo>/.legion/state/handoff.md` (branch and base, stage, running workers, next action, decisions and evidence) | inner for Private; code repo for Shared |
| Strategy and history | `<repo>/.legion/state/goals/`, `backlog/`, `history/` | inner for Private; code repo for Shared |
| Local specs and plans | `<repo>/.legion/docs/specs/`, `plans/` | no |
| Agent scratch files | `<repo>/.legion/temp/` | no |

The [repository layout](../plugins/legion/skills/legion-repository/references/layout.md) defines ignores and Git ownership. Private uses `.legion/.git`, with an outer ignore local to Git and shared across worktrees. Shared uses the code repo's `.gitignore` and rules file. Setup seeds new handoffs with LF line endings. A clean `legion lease release` removes the lease and its temporary `.takeover` guard when permissions allow.

Item JSON stores statuses, waiting reasons and revisions. Each sibling collection has an `order.json`. Goals and milestones have `goal.md` and `milestone.md` companions alongside their JSON. Backlog items have `<id>.json` and `<id>.md`. The overseer writes prose in the companions, and the tools write the structured state. Closed goals, milestones and individually closed tasks leave receipts in `history/goals-<year>.md`. Closed backlog items leave receipts in `history/backlog-<year>.md`. Goal and milestone receipts link to the overseer's detailed history, including the milestone's task outcomes. Each effective strategy write commits its paths to the Git repository that owns state. Scope the overseer's handoff, prose and evidence commits to that same repository.

## Knowledge baseline

Each Legion release ships a sealed llm-wiki checkpoint of public lessons. With knowledge enabled, the first overseer session with the wiki plugin verifies it and claims the hub. The wiki `init` workflow creates and registers `topics/legion-baseline-<12 hex>/`, named for the first 12 hex digits of the checkpoint ID. The overseer writes an ownership receipt, imports the checkpoint with the wiki's `checkpoint import` and compiles with `--wiki <topic>`, and archives the previous managed topic at `topics/.archive/<previous-topic>/`. It writes `<hub>/.legion-baseline.json` last with the full `checkpointId` and `topic` name. A topic of unproven ownership is left untouched.

The overseer records pending imports in the handoff. Lookups and planning use the baseline named by the valid hub record, so research can still use the previous baseline while its topic is live. During a switch the wiki registry briefly lists both baselines; Legion reads only the one named by the hub record, but an owner's own query that does not name a topic may also see the new one before it is published. Codex and Copilot can read the active baseline as Markdown without the wiki plugin.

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
| `legion-update` | Check versions and update legion after approval |
| `legion-telegram` | Set up Telegram and use it to send and receive messages |
| `legion-voice` | Recommend offline voice recognition and spoken replies |
| `legion-claude`, `legion-codex`, `legion-copilot` | Run each CLI, check its limits, add or rename accounts |

## Works with method skills

legion decides who does the work, where, and where the record lives. How one piece of work is done (brainstorming, planning, test-driven development, debugging, code review) comes from the method skills you have installed, such as superpowers. The repo rules block that `legion-repository` adds sends tasks to your legion accounts and plans to the repo's configured paths.

## Releases

If you push a commit to the release pull request by hand, run the `release` workflow once through `workflow_dispatch` to post the `gate` and `integration` statuses on the new head.

## Development

See the [Linux usage playground](../tests/playground/README.md#usage-run-with-real-accounts).

Repository rules, tests and the release flow are in [AGENTS.md](../AGENTS.md).

License: [MIT](../LICENSE).
