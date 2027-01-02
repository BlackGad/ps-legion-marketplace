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

Your AI coding agent is fast until it hits a limit, forgets the plan or approves its own mistakes. Legion turns it into a team that works on its own: an **overseer** keeps the plan and the record, **members** do the tasks, and you step in for the decisions that are yours. Start with one account. Add another for extra capacity or a different provider's perspective.

**Built for professionals.** If you are an experienced developer, Legion lets you get more done at once. It is not a factory that builds projects for you: you keep the ideas, the direction and the architecture, and Legion does the mechanical work. Without your experience, quality drifts no matter how many agents run.

## Why I built Legion

I develop with several AI subscriptions at once, from different providers. Each one runs out of limits at a different time. Again and again my work stalled while one subscription was resting and the others sat idle, waiting for me to notice and move the work over by hand.

Long sessions also forget. A context compaction or a restart, and the plan, the decisions and who was doing what were gone. One agent doing everything was slow and reviewed its own work. When a different provider reviewed the work, it caught more. Running several agents by hand fixed the speed but meant juggling terminals, worktrees and branches until I lost track. I wanted to step away from the desk and still steer from my phone. And the lessons I learned on one project were lost by the next.

I did not want a machine that writes software instead of me. So I built one overseer to do the part I kept doing badly. It keeps the plan and the record, hands each task to an account with room, has another provider review the result when one is available, asks me only the real decisions, and carries lessons to the next project.

## Quick start

Windows (PowerShell):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1)))
```

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh
```

The installer shows its plan and asks before it changes anything. If your terminal cannot find `legion`, open a new one. Then:

1. Add an account with `claude`, `codex` or `copilot`, for example `legion account add codex codex-a`. Approve the setup and run the sign-in command it prints.
2. In your project folder, run `legion`. Choose **New session**, pick or create a **Guardian** (your named overseer), choose the account if asked, and say what you want done.

Later, pick a recent session to reopen it. To add another account, ask your Guardian: "Add a Codex account called `codex-b`." `legion status` shows what is set up, and `legion update` keeps Legion current. [Commands, update and uninstall](docs/reference.md)

## What Legion gives you

![The owner directs the overseer, which leads Claude Code, Codex and Copilot members and saves a handoff for the next session.](docs/images/d1-hero.png)

### A lead you know by name

The overseer is a role, played for you by a **Guardian**: a lasting identity with its own name, manner and notes on how you like to work. It is not tied to one project, and several Guardians can share one repository, each with its own work.

### Work keeps moving across subscriptions

Your Guardian runs on Claude Code, Codex CLI or Copilot CLI; Antigravity CLI can join as a local member. An **account** is a subscription you signed in to. The overseer spreads tasks across your accounts by fit, quota left and cost. When one runs low, the next task can go to another. To move a Guardian session, open `legion` and choose **Continue on another account**. On this computer an account stays an ordinary tool you can [run directly](docs/reference.md#run-an-accounts-tool-directly).

### Choose where each member works

You choose a place for each account:

- **On your computer**, with the tools you already have.
- **In a container**, fresh for each task, with its own checkout. You can [prepare an environment](docs/reference.md#named-container-base) for special tools.
- **On another computer**, which Legion calls a **worker**: a Windows PC, a Linux PC or a Mac.

To set up a worker (for example, `build-box`), run `legion remote setup build-box` on your computer, then run the command it prints as administrator on the worker. Back on your computer, accept the SSH fingerprint only if it matches. Then ask your Guardian to add an account on `build-box` (for example, Codex), review the plan and sign in yourself. Guides: [Windows](docs/remote-windows.md), [Linux](docs/remote-linux.md), [macOS](docs/remote-macos.md).

Where a member runs also decides what it can reach: see [Security](#security).

### The overseer remembers

The plan, the decisions and the next step are saved in files, not in one chat. The next session can read them and carry on, even in another tool. Members do the heavy work, so the overseer's context stays small.

### A second opinion on changes

A fresh session reviews changes before they land. By default the overseer prefers another eligible provider. With one account it can use that account again.

![Work moves from Plan to Dispatch, Build, Review and finally Merge, which the owner approves.](docs/images/d3-flow.png)

### You decide what matters

You and the overseer agree on the goal and the plan. It then works through the milestone and pauses when it is blocked or needs a real decision from you: a choice of direction, a cost or a risk you must approve. Finished work lands as a pull request you merge or straight onto your branch.

### See where everything stands

Open it in your browser:

```sh
legion dashboard
```

<img src="docs/images/dashboard-needs-you.png" alt="The All work page. 1: the questions that need you, one of them open with two answer buttons. 2: the Inbox with a letter that waits for you. 3: the running work, grouped by project." width="846">

1. Questions from your Guardians. Open one for advice, and pick a prepared answer when offered.
2. **Letters** (incoming messages from forms, chat channels or other Guardians) that need your attention.
3. Running work, grouped by project.

It also shows each Guardian at work, your goals, saved **artifacts** (reports, drawings and other files Guardians keep for you) and subscription limits. For a tour of every page, see the [dashboard guide](docs/dashboard.md).

### Steer from your phone

Optional: while your computer stays on with Legion running, you can use Legion from your phone in two ways.

- **Phone browser:** Open the dashboard over your own private HTTPS tunnel (such as Tailscale). Anyone with a sign-in token can read everything on it, including your letters. See [On your phone](docs/dashboard.md#on-your-phone).
- **Chat:** In `legion`'s **Channels** menu, connect a [Telegram](docs/reference.md#pairing-telegram) or [Microsoft Teams](docs/reference.md#pairing-microsoft-teams) bot to talk to a Guardian. See [Ask in the chat](docs/dashboard.md#ask-in-the-chat) for setup and commands.

### Lessons that carry over

The overseer works the way I learned to work: a tidy repository, docs kept in step with the code, a proper finish to every milestone. Turn on [shared knowledge](docs/reference.md#knowledge-baseline) and it also carries lessons from one project to the next.

## Working with Legion: hints from real use

A feature can work and still be built in a way that is hard to keep. Here is how one project went for me.

1. **The specification was ignored.** The project had a large architecture specification. Legion's first run read the surrounding code, which worked, but not the specification, and broke it. I told it to read and follow the specification, and to tell me first when the work contradicts it, because something simple in words can be too hard to build. Legion saved the rule and followed it after that.
2. **The feature came with extras.** It added things I did not ask for, such as JSON serialization for entities that should be binary only. One library did not work on all platforms, so it replaced it with our own, which I had allowed. Then it also switched old code to the new library. We were building a new way next to the old one, so I told it old code must work as before. It fixed this.
3. **The pull request was too big to review.** Next I got 11k changed lines. Nobody can really review that. So I changed the process for this project: stacked pull requests, each a finished, independent feature of a reasonable size. I could review every change.
4. **The series lost its coherence.** The split had left a lot of repeated documentation and many tests that checked almost the same things. So now I add one more milestone after a series: less code and fewer repeated tests, with no lost features.

The result was good for the business, but it was built in a way that would cost a lot of technical debt later. You are the one who can see that early. Build the habit of correcting Legion and telling it how to work. Legion is not a magic box. It works well when you guide it.

## What is coming

Next on the road:

- **More channels:** Slack next to Telegram and Microsoft Teams.
- **More tools and models:** fuller support for Antigravity CLI, OpenCode and models that run on your own computer.

## Security

An agent that runs commands can break things, even when it means well. You choose how far each member stays from your own files, starting with the farthest:

1. **A computer of its own.** Members work on your other machine, under their own login. They get a copy of the project and can reach whatever that login permits.
2. **A container on your computer.** The member runs without special rights and sees its own checkout; the rest of your files stay outside. Tasks on one account share its sign-in folder. It can reach the internet.
3. **On your computer, Limited.** The coding tool lets the member write only in its checkout and a few folders. It helps against accidents. How strict it is depends on the tool and system, and it is no wall against code you do not trust.
4. **On your computer, Full access.** The member runs with your permissions. Staying in its checkout is only an instruction.

On first setup in a terminal, Legion offers Full access by default. To change it, run `legion` and open **Options** → **Local members** → **Access**. [How the places differ](docs/reference.md#member-placement)

## Learn more

- [Setups that work](docs/setups.md): real setups, or share yours in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251).
- [Technical reference](docs/reference.md): commands, installer options and files.
- [DESIGN.md](DESIGN.md): architecture, for contributors.
- [AI.md](AI.md): contracts for AI agents that use Legion.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to send a pull request.

License: [MIT](LICENSE).
