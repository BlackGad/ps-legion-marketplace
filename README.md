<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/images/banner-transparent.svg">
    <img alt="Legion" src="docs/images/banner.svg" width="640">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/tests.yml"><img alt="tests" src="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/tests.yml/badge.svg?branch=main&event=push"></a>
  <a href="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/integration.yml"><img alt="integration" src="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/integration.yml/badge.svg?branch=main&event=push"></a>
  <a href="https://github.com/BlackGad/ps-legion-marketplace/releases"><img alt="release" src="https://img.shields.io/github/v/release/BlackGad/ps-legion-marketplace"></a>
</p>

Long AI coding work tends to stall halfway. The session hits its usage limit and the context it built up is gone. The model that wrote the code is the same one that reviews it. Meanwhile your other subscriptions sit idle, and you end up babysitting sessions instead of building.

Legion turns Claude Code, Codex CLI and Copilot CLI into one team. An **overseer** session plans the work in your repository and hands each task to a **member** on whichever subscription has room. Another agent reviews the result, from a different provider when you have one. Progress is saved in a handoff, so the next session picks up where the last one stopped.

![Before: one session stops at its usage limit while two other subscriptions sit idle. After: the overseer joins all of them and passes a handoff forward.](docs/images/d0-problem.png)

## What you get

- **Autonomous development that finishes.** You describe the goal and approve the plan; the overseer breaks it into tasks, dispatches them, checks every report and keeps going until the work is done.
- **Context that survives limits.** The overseer's plan, decisions and next step live in your repository, not in one conversation. A new session, or a different tool, continues from there.
- **Providers mixed, subscriptions balanced.** The overseer spreads tasks across your accounts by fit, room left and cost, and mixes providers where it can, so a second model checks the first one's work.
- **Methods from real development.** The overseer follows practices distilled from real development experience: a tidy repository, docs kept in step with the code, a clean finish to every milestone, and one short warning when a cost looks overlooked.

![The owner directs the overseer, which leads Claude Code, Codex and Copilot members and saves a handoff for the next session.](docs/images/d1-hero.png)

![The overseer sends a task to Codex, the subscription with the most room left, while Claude Code and Copilot are nearly used up.](docs/images/d2-balance.png)

## Quick start

Windows (PowerShell):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1)))
```

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh
```

The installer shows its plan and asks before it changes anything. Then open a terminal in your repository, run `legion`, and say what you want done.

To bring in another subscription, tell the overseer "Add a Codex agent called `codex-a`" and log in once when it shows you how. On Codex, approve Legion's hooks once per account through `/hooks`.

## How work flows

![Work moves from Plan to Dispatch, Build, Review and finally Merge, which the owner approves.](docs/images/d3-flow.png)

The overseer plans a milestone with you, then dispatches each task to a member that builds it in its own worktree. Another agent reviews the result, from a different provider when you have one. Nothing reaches your main branch until you merge it.

## Remote control

![A phone connected to the overseer, which leads its members.](docs/images/d4-remote.png)

Optional: talk to the overseer from your phone while the work runs, answer its questions and get its reports. Telegram works today, and more channels are on the way. Say "use Telegram" to set it up; the [reference](docs/reference.md#telegram-command-menu) has the details.

## Knowledge

Legion can keep a shared memory of lessons that carry from one project to the next. It is optional; turn it on during setup. [How knowledge works](docs/reference.md#knowledge-baseline).

## Update and uninstall

Say "Update legion" or run `legion update`. `legion uninstall` removes Legion and keeps your settings and logins. [Update, uninstall and purge options](docs/reference.md#installer-parameters).

## Security

Members run with your full user rights so they can use your tools. They are told to stay in their repository and not to push or install anything, but that is an instruction, not a sandbox. Use accounts you trust, and keep tokens out of agents' reach. [Security details](docs/reference.md#security-legion-runs-without-a-sandbox).

## Learn more

- [Technical reference](docs/reference.md): every command and option.
- [DESIGN.md](DESIGN.md): architecture, for contributors.
- [AI.md](AI.md): contracts for AI agents that use Legion.

License: [MIT](LICENSE).
