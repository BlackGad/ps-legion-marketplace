# legion

[![tests](https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/tests.yml/badge.svg?branch=main&event=push)](https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/tests.yml)
[![integration](https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/integration.yml/badge.svg?branch=main&event=push)](https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/integration.yml)
[![release](https://img.shields.io/github/v/release/BlackGad/ps-legion-marketplace)](https://github.com/BlackGad/ps-legion-marketplace/releases)

Long work stalls when one AI session loses context or hits its usage limit. It has no independent reviewer, while your other subscriptions and accounts sit unused. Starting another session means explaining the work again.

legion connects **Claude Code, Codex CLI and Copilot CLI** into a team. An **overseer** session plans and tracks work in your repository, dispatches tasks to **legion members** on other accounts and CLIs, reviews their reports, and records progress in a handoff file. The next session continues from that handoff. You drive the work by talking to your AI tool: answer its questions and approve its proposals.

![A stalled session and idle accounts beside connected accounts that share work, review results, and pass a handoff to the next session.](docs/images/problem-solution.png)

![The owner directs the overseer, which assigns tasks across legion accounts, reviews their reports, and saves a handoff for the next session.](docs/images/overseer-legion.png)

## Install

Windows (PowerShell):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1)))
```

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh
```

The bootstrap offers to install uv if it is missing, then announces when it starts preparing Legion and asks before installing it for your AI tools. Answer the prompts in the terminal. Windows needs only the built-in PowerShell. Add `-Yes` in PowerShell to skip the install questions. On macOS and Linux, replace `sh` with `sh -s -- --yes`. See [installer options](docs/reference.md#installer-parameters).

## Why mix tools

Different tools and providers give independent reviews another perspective. Without a stated preference, the overseer picks among your eligible accounts by task, capacity and cost, never reviews code with the agent that wrote it, and says which account it chose. The overseer follows the [model tiers](plugins/legion/skills/legion-overseer/references/task-loop.md#model-tiers) and gives your saved preferences priority.

## First-time setup

1. **Install.** Run the install command above. In Codex, open `/hooks` once per account and approve the legion hooks.
2. **Add accounts.** Open your AI tool and say “Add a Codex agent called `<name>`”. You can also say “summon a minion”. Setup asks only which accounts to add. One yes approves installing legion into the selected accounts. Each account gets a fresh folder at `~/.legion/agents/<id>`. Setup shows the command to start the tool in that folder. Run it once and log in yourself.
3. **Start work.** Run `legion` in your repository; it sets up orchestration if needed and reopens the last conversation. Describe what you want done, then say “Continue.” Before the first legion task, the overseer asks once about running without a sandbox and saves your answer in notes. Future sessions continue from the handoff.

Install, update, setup and account creation show the plan and ask once with `Apply? [y/N]` when they need approval. You can pipe a yes or use `--yes`. Steps print as they run, and the results table shows which targets succeeded or failed. After a version change, launching the overseer or running human-readable status, setup or add shows a Finish plan only when setup work is pending and applies steps that need no new approval. Setup turns off Claude's default commit and pull request attribution and preserves account overrides.

Add preferences later in your own words. Say “use Telegram” when you want a channel.

legion keeps settings in `~/.legion/configuration/`, account folders in `~/.legion/agents/`, and the running sessions' registrations in `~/.legion/run/`. The `legion` command is a [uv](https://docs.astral.sh/uv/) tool: setup installs it with `uv tool install` and, with your yes, runs `uv tool update-shell` so uv's tool folder is on your PATH. If the command is unavailable in your current terminal, open a new terminal. If it is still unavailable, add the folder named in the result to your PATH. Repository orchestration files live in `.legion/`.

For an alternate user folder, see [what to pass to `legion --home`](plugins/legion/skills/legion-overseer/references/task-loop.md#run-command). If you pass Legion's `.legion` data folder, the command exits and names its parent.

`legion dismiss` releases a repository. It removes the legion orchestration section from the rules file, reverses recorded ignore edits, and removes `.legion/`. It reports legion-related ignore lines it leaves in place.

`legion status` lists outlanders separately from accounts. An outlander is the owner's default `~/.claude`, `~/.codex`, or `~/.copilot` folder when that tool's stock command is on PATH. Install puts Legion there for first setup and the owner's own work. The optional llm-wiki plugin goes into Legion accounts only. When setup can reuse the knowledge hub or an account's pinned wiki plugin, its results show `already done` for that target.

Repository setup offers [Private (default) or Shared](plugins/legion/skills/legion-repository/SKILL.md#choose-where-notes-live) storage for notes and history.

Start or resume the overseer through Legion. Run `legion lease take` from that session, including after self-update. The last overseer started wins. While a lease is held, only that session can change goals or the backlog. An overseer that loses the lease stops overseeing and tells you where to continue.

## What you can do

Open your AI tool and say:

- “Continue.” / “Next milestone.”
- “Add another legion member.”
- “Check limits for `<account name>`.”
- “Change my notification preferences.”
- “Can you hear voice messages or reply out loud?” See [legion-voice](plugins/legion/skills/legion-voice/SKILL.md) for offline options.
- “Add an Azure Foundry agent.”
- “What was learned elsewhere?”

See the [full skill list](docs/reference.md#skills).

The overseer tracks a small request as one task in **Side work → Small requests** and saves a history receipt when it closes the task. A request that needs several tasks gets its own Side work milestone. You can move a milestone and its tasks to another goal or give it a new goal of its own. Closing dropped work saves the reason in history, including a receipt for each dropped task remaining in a milestone when it closes. Questions answered in the session stay untracked. See [Side work](plugins/legion/skills/legion-overseer/references/roadmap.md#side-work).

Say “Park better slug examples for later.” The overseer saves a clear statement of what you asked for and why the request is waiting in the same commit as the backlog item. At the next planning discussion it explains where the request fits. Say “Pick up Better slug examples as a milestone” to create linked work and save a receipt for the original request. Use `legion goals list`, `legion backlog list` or `legion status` to see where things stand. Open dropped tasks are labeled in goal listings. See [strategy commands and tools](docs/reference.md#strategy-commands-and-tools).

`legion limits` shows live members per account and the age of the last saved Claude or Codex reading. Renaming an account carries its reading forward. Removing an account clears its reading. The usual check sends no prompt. Use `legion limits --id <id> --ping` for a fresh check of one account. A subscription ping uses a disposable working folder and can consume quota. Text mode ends with a short result.

The overseer checks its own limits at takeover and after each finished task. It reports a low window once on the console and every connected channel. [Account limits reference](docs/reference.md#account-limits)

Before pushing, run `legion check push --repo . --base <ref>` to check commit attribution. Add `--body <file>` to check the proposed pull request text too. See [push check](docs/reference.md#push-check).

## Telegram

After pairing the bot, run `legion telegram menu` from the connected session to set up Legion's five one-tap commands. Run it again after allowing a new chat. See the [Telegram command menu guide](docs/reference.md#telegram-command-menu) to select a specific account.

When you switch to a Codex overseer on the same bot, close the previous overseer so the new session can start receiving Telegram messages.

## Knowledge

Knowledge is Legion's shared memory: lessons that carry from one project to the next. It is optional and uses the llm-wiki plugin.

**Turn it on.** Choose knowledge during `legion setup`, or run `legion setup --knowledge`. Setup creates your knowledge hub and puts it under git so a mistake can be undone.

**What the overseer does with it.** It consults the hub before planning and when a failure looks familiar, and reflects when a milestone closes. It proposes a lesson only when the milestone taught an idea that would change work in any project, shows it to you set apart as a knowledge gate, and files it only on your yes. Most milestones propose nothing. Your own notes and lessons win wherever they apply.

**The shipped baseline.** Each Legion release ships a verified bundle of public lessons and methods: Milestone finalisation, Repository Topology, Documentation Stratification and Constructive Dissent. When planning, adding a backlog item or starting a milestone, the overseer checks the method index and opens only methods that apply. Constructive Dissent gives the owner one brief, recognizable warning when a cost or opportunity may have been overlooked, then the work continues. The first overseer session after an update imports the new baseline into your hub and archives the previous one. Legion skills carry rules for running and reviewing work even when knowledge is off.

**Share a lesson with Legion.** When a lesson you filed could help others, your overseer shows a public rewrite and where it would go. One yes authorizes a pull request.

**Move knowledge.** Ask your overseer; it does nothing until you say yes.
- *Same you, another machine:* push the hub, which is a git repository, to a private remote and clone it as the hub on the other machine.
- *Another person or project:* export a checkpoint, a sealed bundle written into a repository after a privacy check, for a private, team or public audience. The other side imports it as source evidence and keeps their own articles.

See the [knowledge reference](docs/reference.md#knowledge-baseline).

## Update and uninstall

Say “Update legion” or “Uninstall legion,” or run `legion update` or `legion uninstall`. For a plain update on Windows, close your Legion session, run `legion update` from a terminal, then reopen Legion. A plain update started from a registered Windows session refuses before making changes.

One update covers registered accounts and outlanders. Before replacing the command, Legion waits for the MCP servers and `legion run` wrappers registered in its home to exit, with the updater and its ancestors exempt. The bootstrap and macOS/Linux updates show plugin steps, uv's progress, and the result in the terminal. On Windows, the installed `legion` command schedules its own replacement after it exits and gives you the log path. Check `~/.legion/temp/uv-tool.log` for a scheduled update or plain uninstall result. `legion status` flags failures recorded in the log. Restart your sessions after a successful update and use the handoff to recover stopped members. See [running sessions and recovery](docs/reference.md#running-sessions-and-the-stop-event). If `legion` is unavailable, run the matching one-liner in PowerShell.

A launched overseer can update itself with your approval. It saves the handoff, waits for other Legion sessions to close, runs `legion update --self --yes`, and comes back in the same conversation, account, repository and channels. A current installation keeps its running overseer. The worker records each update stage in `.legion/temp/self-update.log`. For a command failure, the log includes the command, exit code and last output lines. Worker import errors are recorded in `<home>/.legion/temp/self-update.err`. The worker exits after confirming the replacement lease or reporting a startup failure and its Telegram delivery result. See the [self-update guide](docs/reference.md#overseer-self-update) for the restart and recovery steps.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Update
```

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall
```

Install, update, add and uninstall ask `Apply? [y/N]` when their plan needs approval. A repeat with no work reports that and exits. An unchanged update says Legion is already up to date. Install and update accept `--source <checkout>` to apply that checkout even when its version is the same. Uninstall waits for registered Legion sessions outside the calling session and their Windows launchers, removes the plugins and marketplaces through each CLI, then removes the `legion` command on macOS and Linux or schedules removal on Windows. An installed uv stays installed. The POSIX bootstrap takes `--update`, `--uninstall` or `--purge` after `sh -s --`. If the bootstrap downloads uv for uninstall, it uses a temporary copy that remains available to the helper after the bootstrap exits.

> [!IMPORTANT]
> A plain uninstall keeps your settings, notes, account folders and logins. **Purge removes that data after the uv uninstall succeeds** or when the command is already absent. Purge also removes the recorded PATH entries for portable tools Legion installed. It asks separately before deleting a knowledge hub. The coding tools keep their own data, settings and plugin caches in their standard folders.

Run `legion uninstall --purge`, or use this PowerShell one-liner:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall -Purge
```

## Security

Legion members have your full user rights. They are instructed to stay in their assigned repository, never push or install tools, and report missing tools. These are instructions, not enforced access limits. Use accounts you trust, or leave legion unused. Never share tokens or credentials with an agent.

[Details for maintainers and power users](docs/reference.md).

[Linux usage playground](tests/playground/README.md#usage-run-with-real-accounts).

License: [MIT](LICENSE).
