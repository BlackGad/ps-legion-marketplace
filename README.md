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

I kept hitting the same wall with AI coding. A long task would run out of usage halfway, and the context the session had built up went with it. The model that wrote the code also reviewed it. My other subscriptions sat idle, and I spent more time babysitting sessions than building. Legion is what I built to get past that.

It turns Claude Code, Codex CLI and Copilot CLI into one team. You talk to an **overseer**: it plans the work in your repository with you and hands each task to a **member** on whichever subscription has room. Another agent reviews the result, from a different provider when you have one. Progress lives in a handoff, so the next session picks up where the last one stopped.

![Before: one session stops at its usage limit while two other subscriptions sit idle. After: the overseer joins all of them and passes a handoff forward.](docs/images/d0-problem.png)

## What you get

- **Work that gets finished.** You describe the goal and agree on the plan. The overseer breaks it into tasks, sends them out, checks each report and keeps going until it is done.
- **Nothing lost at a limit.** The plan, the decisions and the next step live in your repository, not in one chat. When a session ends, the next one, even in a different tool, carries on from there.
- **All your subscriptions pulling together.** The overseer spreads tasks across your accounts by fit, room left and cost, and mixes providers where it can, so another agent checks the first one's work.
- **Habits from real projects.** The overseer works the way I learned to work over years of development: a tidy repository, docs kept in step with the code, a proper finish to every milestone, and a short heads-up when a cost looks overlooked.

![The owner directs the overseer, which leads Claude Code, Codex and Copilot members and saves a handoff for the next session.](docs/images/d1-hero.png)

![The overseer sends a task to Codex, the subscription with the most room left, while Claude Code and Copilot have less room left.](docs/images/d2-balance.png)

## Quick start

Windows (PowerShell):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1)))
```

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh
```

The installer shows its plan and asks before it changes anything. Then:

1. Open your AI tool and say "Add a Codex agent called `codex-a`" (or a Claude or Copilot one). It shows you a command to log in once. On Codex, approve Legion's hooks once per account through `/hooks`.
2. Open a terminal in your repository and run `legion`. On the first launch, choose an existing Guardian or create one with an ID, a display name, and a line about how it should speak. Agree to set up the repository when prompted. Legion remembers your choice in that checkout. Once the session opens, say what you want done.

Add more subscriptions the same way whenever you like.

Run `legion status` to see your Guardians, where they're awake, and which Guardian this repository is assigned to. It also shows the repository's active dispatches and finished dispatches until the overseer closes them.

After taking the repository lease, the overseer loads the current context with `legion takeover-brief --json`. [Takeover](docs/reference.md#modes)

The overseer uses the lease to start members with `dispatch` and close collected results with `dispatch_close`. Collect results with `legion wait`. [Member dispatches](docs/reference.md#member-dispatches)

## How work flows

![Work moves from Plan to Dispatch, Build, Review and finally Merge, which the owner approves.](docs/images/d3-flow.png)

You and the overseer plan a milestone together. It then hands each task to a member, which builds it in its own worktree. Another agent reviews the result, from a different provider when you have one. You choose how finished work lands: as a pull request you merge, or straight onto your branch.

When planning or finishing a goal or milestone, the overseer checks every parked request against the plans and what has shipped, then asks you to approve any proposed backlog changes together.

## Remote control

![A phone connected to the overseer, which leads its members.](docs/images/d4-remote.png)

Optional, for when you step away: keep talking to the overseer from your phone, answer its questions and read its reports. A Guardian can have its own Telegram channel. Legion connects that bot only to the admitted Guardian session. Just say "use Telegram" and the overseer walks you through it.

A bare `legion` launch connects the Guardian's current channels supported by the account's tool. Use `--no-channel` to start console-only for that launch.

Ask your overseer to move its Guardian to another prepared repository or give a channel to another Guardian. The initiating launch must let its active member dispatches finish before it can sleep. After you approve, `legion guardian conduct` starts a conductor. It sends the approved farewell with `legion guardian notify`, stops the initiating launch with `legion guardian sleep`, changes ownership with `legion guardian transfer`, and starts the initiator fresh with `legion guardian wake`. The conductor reports the outcome. When the new owning session owes a greeting, it sends it and confirms delivery with `legion channel greeted`. [Guardian transfers](docs/reference.md#guardian-transfers)

If Claude's Telegram receiver fails, Legion warns in Telegram and the terminal. Close and reopen the session to reconnect. Run `legion status` to find token files in tool-default folders that could let another session poll the same bot.

## Knowledge

Legion can keep a shared memory of lessons that carry from one project to the next. It is optional; turn it on during setup. [How knowledge works](docs/reference.md#knowledge-baseline).

## Update and uninstall

Say "Update legion" or run `legion update`. Before you approve a replacement, the update warns about active dispatches. If the update has to force-end a runner, restart the task in a fresh worktree. `legion uninstall` removes Legion and keeps your settings and logins. Uninstall and purge refuse and name any active dispatches. Let them finish before retrying. [Update, uninstall and purge options](docs/reference.md#installer-parameters).

## Security

Members run with your full user rights so they can use your tools. They are told to stay in their repository and not to push or install anything, but that is an instruction, not a sandbox. Use accounts you trust, and keep tokens out of agents' reach. [Security details](docs/reference.md#security-legion-runs-without-a-sandbox).

## Learn more

- [Technical reference](docs/reference.md): commands, installer options and files.
- [DESIGN.md](DESIGN.md): architecture, for contributors.
- [AI.md](AI.md): contracts for AI agents that use Legion.

License: [MIT](LICENSE).
