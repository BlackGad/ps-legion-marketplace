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

[Try Legion](#quick-start)

**Built for professionals.** If you are an experienced developer, Legion multiplies you. It is not a factory that builds projects for you: you keep the ideas, the direction and the architecture, and Legion does the mechanical work. Without your experience, quality drifts no matter how many agents run.

![Before: one session stops at its usage limit while two other subscriptions sit idle. After: the overseer joins all of them and passes a handoff forward.](docs/images/d0-problem.png)

## Why I built Legion

I develop with several AI subscriptions at once, from different providers. Each one runs out of limits at a different time. Again and again my work stalled while one subscription was resting and the others sat idle, waiting for me to notice and move the work over by hand.

Long sessions also forget. A context compaction or a restart, and the plan, the decisions and who was doing what were gone. One agent doing everything was slow, and it reviewed its own work; when a different provider reviewed it, it caught more. Running several agents by hand fixed the speed but meant juggling terminals, worktrees and branches until I lost track. I wanted to step away from the desk and still steer from my phone. And the lessons I learned on one project were lost by the next.

I did not want a machine that writes software instead of me. So I built one overseer to do the part I kept doing badly. It keeps the plan and the record, hands each task to an account with room, has another provider review the result when one is available, asks me only the real decisions, and carries lessons to the next project.

## What Legion gives you

![The owner directs the overseer, which leads Claude Code, Codex and Copilot members and saves a handoff for the next session.](docs/images/d1-hero.png)

### A lead you know by name

The overseer is a role, played for you by a **Guardian**: a lasting identity with its own name, manner and notes on how you like to work. It is not tied to one project, and several Guardians can share one repository, each with its own work.

### Work keeps moving across subscriptions

Your Guardian runs on Claude Code, Codex CLI or Copilot CLI; Antigravity CLI can join as a local member. An **account** is a subscription you signed in to. The overseer balances tasks between accounts by fit, room left and cost, and can send the next task to another eligible one. To move your own session, choose **Continue on another account**. On this computer an account stays an ordinary tool you can [run directly](docs/reference.md#run-an-accounts-tool-directly).

![The overseer sends a task to Codex, the subscription with the most room left, while Claude Code and Copilot have less room left.](docs/images/d2-balance.png)

### Choose where each member works

You choose a place for each account:

- **On your computer**, with the tools you already have.
- **In a container**, fresh for each task, with its own checkout. You can [prepare an environment](docs/reference.md#named-container-base) for special tools.
- **On another computer**, which Legion calls a **worker**: a Windows PC, a Linux PC or a Mac.

The place also decides how much a member can touch. [You choose how much to trust](#security)

### The overseer remembers

The plan, the decisions and the next step are saved in files, not in one chat. The next session can read them and carry on, even in another tool. Members do the heavy work, so the overseer's context stays small.

### A second opinion on changes

A fresh session reviews changes before they land. By default the overseer prefers another eligible provider. With one account it can use that account again.

![Work moves from Plan to Dispatch, Build, Review and finally Merge, which the owner approves.](docs/images/d3-flow.png)

### You decide what matters

You and the overseer agree on the goal and the plan; then it keeps going until the milestone is done. It brings you the real decisions: a choice of direction, a cost, a risk worth a yes. Finished work lands as a pull request you merge or straight onto your branch, as you choose.

### See where everything stands

Open the dashboard in your browser:

```sh
legion dashboard
```

<img src="docs/images/dashboard-needs-you.png" alt="The All work page. 1: the questions that need you, one of them open with two answer buttons. 2: the Inbox with a letter that waits for you. 3: the running work, grouped by project." width="846">

#### See what waits for you

1. Questions from your Guardians. Open one for advice, and pick a prepared answer when offered.
2. Letters that need your attention.
3. Running work, grouped by project.

<img src="docs/images/dashboard-guardian.png" alt="The page of one project. 1: what the Guardian says about the work now. 2: three running tasks with their accounts and times. 3: the milestone in work with its tasks." width="846">

#### Follow your Guardian at work

1. The Guardian's own words about the work.
2. What is being built and checked now, and for how long.
3. The milestone in work and its tasks.

<img src="docs/images/dashboard-goals.png" alt="The Goals page. 1: four goals, one in work, one paused and two planned. 2: the milestone in work with its tasks. 3: the two milestones that come next." width="846">

#### Keep a plan you can read

Your Guardian turns what you want into goals, milestones and tasks.

1. Goals in work, paused and planned.
2. The milestone in work with its tasks.
3. What comes next.

<img src="docs/images/dashboard-artifacts.png" alt="The Artifacts page. 1: the list of artifacts, the pinned one first. 2: a drawing of a card payment, opened beside the list. 3: a link to the milestone that uses it." width="846">

#### Find the drawings and reports

1. The project's saved artifacts, pinned first.
2. A drawing, opened beside the list.
3. The work it belongs to.

<img src="docs/images/dashboard-limits.png" alt="The limits of three subscriptions. 1: a five-hour window that is running low, marked with an exclamation mark. 2: a weekly window with the time it resets. 3: a monthly allowance." width="846">

#### Know how much room you have

1. A window that is running low is marked.
2. A window says when it resets, if known.
3. A monthly allowance shows in the same way.

### Steer from your phone

This is optional: open the dashboard in your phone's browser, chat with a Guardian, or both. Your computer stays on with Legion running.

<img src="docs/images/dashboard-phone.png" alt="The dashboard on two phones. 1: the questions that need you, on top of the first screen. 2: the Guardian's story on the project page." width="846">

1. What needs you stays on top.
2. The Guardian's story reads without side scrolling.

#### Open the dashboard on your phone

Legion listens on your computer only, so you bring a private HTTPS way in; Tailscale is one example. Anyone who can reach the address sees only the sign-in page; anyone who holds a token can read everything on the dashboard, your letters included.

1. **Fix the port.** In `legion`, open **Options** → **Service** → **Port** and enter a free one, such as `8765`.
2. **Open the way in.** Your computer's full name will appear in public certificate logs. Install Tailscale on both devices, sign in, and enable MagicDNS and HTTPS Certificates on the **DNS** page of its admin console. Check `tailscale serve status` first. If port 443 is free, run `tailscale serve --bg 8765`. It prints your address, `https://<your-computer>.<your-network>.ts.net`, open to your Tailscale network and to people you share this computer with. It stays on after a restart; `tailscale serve --https=443 off` ends it. [Tailscale Serve](https://tailscale.com/kb/1312/serve)
3. **Make a token.** Open **Authorization** → **New token** and name it after the phone. It can read; switch on **answer** to also send prepared answers in your name. Copy it while it is shown and keep it in your password manager.
4. **Sign in** within ten minutes. On the phone, open your address with `/dashboard`, paste the token and select **Sign in**. Too late? Open the token in **Authorization** and choose **Change the token**. The sign-in lasts until you close the tab.
5. **Save the address** under **Options** → **Service** → **Address for other devices**, and `/dashboard` in Telegram sends you the link.

**Lost the phone?** Open its token under **Authorization**, choose **Revoke** and type `yes`. An open page loses access at its next refresh; an offline one still shows what it had loaded. Use one token for each device.

Using another tunnel or your own proxy? First read [Open the dashboard on another device](docs/reference.md#open-the-dashboard-on-another-device).

#### Ask in the chat

In **Channels**, connect a [Telegram](docs/reference.md#pairing-telegram) or [Microsoft Teams](docs/reference.md#pairing-microsoft-teams) bot and choose a topic for your Guardian. Send it questions and read its reports. Approvals from a chat, such as a merge, need [Orders](docs/design/post.md#orders), which you switch on for that topic; whoever controls the channel can then give orders in your name. With [voice set up](plugins/legion/skills/legion-voice/SKILL.md), a Guardian can transcribe your Telegram voice messages and send spoken replies on request.

Telegram also takes commands, each sent on its own. Legion answers these four itself, with no Guardian and no subscription use:

| Command | What you get |
| --- | --- |
| `/status` | Whether Legion is running and what has a problem |
| `/limits` | The quota readings Legion has, and reported problems |
| `/inbox` | The letters that need you, or **No letters need you** |
| `/dashboard` | Your saved dashboard link, or where to set it |

`/dashboard` is in the bot's menu from the start; add the others on the channel's page. There you can also add a command that sends prepared text to the topic.

### Lessons that carry over

The overseer works the way I learned to work: a tidy repository, docs kept in step with the code, a proper finish to every milestone. Turn on [shared knowledge](docs/reference.md#knowledge-baseline) and it also carries lessons from one project to the next.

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
2. In your project folder, run `legion`. Choose **New session**, pick or create a Guardian, choose the account if asked, and say what you want done.

Later, pick a recent session to reopen it. To add another account, ask your Guardian: "Add a Codex account called `codex-b`." `legion status` shows what is set up, and `legion update` keeps Legion current. [Commands, update and uninstall](docs/reference.md)

### Optional: another computer as a worker

On the computer running Legion, run `legion remote setup build-box`. Run the line it prints as administrator on the worker, and check the SSH fingerprint when asked. Then ask your Guardian to add a Codex account on build-box, review the plan and run the sign-in command yourself. Guides: [Windows](docs/remote-windows.md), [Linux](docs/remote-linux.md), [macOS](docs/remote-macos.md).

## Working with Legion: hints from real use

A feature can work and still be built in a way that is hard to keep. Here is how one project went for me.

1. **The specification was ignored.** The project had a large architecture specification. Legion's first run read the code around it, which worked, but not the specification, and it broke it. I told it to read and follow the specification, and to tell me first when the work contradicts it, because something simple in words can be too hard to build. Legion saved the rule and followed it after that.
2. **The feature came with extras.** It added things I did not ask for, such as JSON serialization for entities that should be binary only. One library did not work on all platforms, so it replaced it with our own, which I had allowed. Then it also switched old code to the new library. We were building a new way next to the old one, so I told it old code must work as before. It fixed this.
3. **The pull request was too big to review.** Next I got 11k changed lines. Nobody can really review that. So I changed the process for this project: stacked pull requests, each a finished, independent feature of a reasonable size. I could review every change.
4. **The series lost its coherence.** The split had left a lot of repeated documentation and many tests that checked almost the same things. So now I add one more milestone after a series: less code and fewer repeated tests, with no lost features.

The result was good for the business, but it was built in a way that would cost a lot of technical debt later. You are the one who can see that early. Build the habit of correcting Legion and telling it how to work. Legion is not a magic box. It works well when you guide it.

## What is coming

Next on the road:

- **More channels:** Slack next to Telegram and Microsoft Teams.
- **More tools and models:** fuller support for Antigravity CLI, OpenCode and models that run on your own computer.

## Security

An agent that runs commands can break things, even when it means well. You choose how much risk fits, from the most separate to the most free:

1. **A computer of its own.** Members work on your other machine, under their own login. They get a copy of the project and can reach whatever that login permits.
2. **A container on your computer.** The member runs without special rights and sees its own checkout; the rest of your files stay outside. Tasks on one account share its sign-in folder. It can reach the internet.
3. **On your computer, Limited.** The coding tool keeps the member to writing in its checkout and a few folders. It helps against accidents. How strict it is depends on the tool and system, and it is no wall against code you do not trust.
4. **On your computer, Full access.** The member runs with your permissions. Staying in its checkout is only an instruction.

On first setup in a terminal, Legion offers Full access by default; change it under **Options** → **Local members** → **Access**. [How the places differ](docs/reference.md#member-placement)

## Learn more

- [Setups that work](docs/setups.md): real setups, or share yours in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251).
- [Technical reference](docs/reference.md): commands, installer options and files.
- [DESIGN.md](DESIGN.md): architecture, for contributors.
- [AI.md](AI.md): contracts for AI agents that use Legion.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to send a pull request.

License: [MIT](LICENSE).
