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

Your AI coding agent is fast until it hits a limit, forgets the plan or quietly approves its own mistakes. Legion turns it into a team that finishes real work on its own: an **overseer** keeps the plan and the record, **members** do the tasks, and you step in only for the decisions that are yours. One subscription is enough. Add more, and the team gets more room and a second opinion from another provider.

**Built for professionals.** If you are an experienced developer, Legion multiplies you. It is not a factory that builds projects for you: you keep the ideas, the direction and the architecture, and Legion takes the mechanical work off your hands and keeps it moving. Your experience is what keeps the product sound; without it, quality drifts no matter how many agents run. With it, you get a team that brings your ideas to life at your pace, not theirs.

![Before: one session stops at its usage limit while two other subscriptions sit idle. After: the overseer joins all of them and passes a handoff forward.](docs/images/d0-problem.png)

## Why I built Legion

I develop with several AI subscriptions at once, from different providers. Each one runs out of limits at a different time. Again and again my work stalled while one subscription was resting and the others sat idle, waiting for me to notice and move the work over by hand.

Long sessions also forget. A context compaction or a restart, and the plan, the decisions and who was doing what were gone. One agent doing everything was slow, and it reviewed its own work; when a different provider reviewed it, it caught more. Running several agents by hand fixed the speed but meant juggling terminals, worktrees and branches until I lost track. I wanted to step away from the desk and still steer from my phone. And the lessons I learned on one project were lost by the next.

I did not want a machine that writes software instead of me. I wanted my experience to drive the product while the mechanical work got done. So I built one overseer to do the part I kept doing badly. It keeps the plan and the record, hands each task to a member on whichever subscription has room, has another provider review the result when one is available, asks me only the real decisions, and carries what it learned to the next project. Legion is made for autonomous development with a high rate of success, and the way it works is distilled from my own development experience.

## What Legion gives you

![The owner directs the overseer, which leads Claude Code, Codex and Copilot members and saves a handoff for the next session.](docs/images/d1-hero.png)

### A lead you know by name

The overseer is a role. The one who plays it for you is a **Guardian**: a lasting identity with its own name, its own manner and its own notes on how you like to work. You create it once and meet it again every day. It is not tied to one project. Open it in another repository, and it is the same Guardian with the same habits. Several Guardians can also share one repository, each with its own work.

### Work keeps moving across subscriptions

Start with a Claude Code, Codex CLI or Copilot CLI subscription. Antigravity CLI can join as a local member. When you have others, bring them too. The overseer balances tasks between them by fit, room left and cost, so when one account runs low the work simply goes on elsewhere. Providers and models mix freely in one team.

In Legion, a subscription you signed in to is an **account**. An account on this computer also stays an ordinary command line tool. You can open it yourself, for example to sign in again or add a plugin. [Run an account's tool directly](docs/reference.md#run-an-accounts-tool-directly)

![The overseer sends a task to Codex, the subscription with the most room left, while Claude Code and Copilot have less room left.](docs/images/d2-balance.png)

### Choose where each member works

Some work needs the tools on your computer. Some should stay far away from it. And some needs a Mac when you sit at a Windows PC. So you choose a place for each account, and the overseer works with all of them in the same way:

- **On your computer.** Quick to set up, with the tools you already have.
- **In a container.** Each task gets a fresh container on your computer, with its own checkout. If your project needs special tools, you can [prepare an environment](docs/reference.md#named-container-base) for it.
- **On another computer.** Legion calls it a **worker**. A [Windows PC](docs/remote-windows.md), a [Linux PC](docs/remote-linux.md) or a [Mac](docs/remote-macos.md) takes the load off your desk, and a guided setup prepares it.

The place also decides how much a member can touch. [You choose how much to trust](#security)

### The overseer remembers

The plan, the decisions and the next step are saved in files, not in one chat. The overseer's own context stays small and clean because members do the heavy work. When a session ends or restarts, the next one, even in a different tool, reads the record and carries on where the last one stopped.

### A second opinion on every result

Each result gets a fresh pair of eyes: a separate member reviews it before the work lands. With one account, that is a new session that did not do the work. By default, when you have an eligible account with another provider, the review goes there, so the blind spots of one model are caught by another.

![Work moves from Plan to Dispatch, Build, Review and finally Merge, which the owner approves.](docs/images/d3-flow.png)

### You decide what matters

You and the overseer agree on the goal and the plan; then it breaks the plan into tasks and keeps going until the milestone is done. It brings you only real decisions: a choice of direction, a cost that looks overlooked, a risk worth a yes. You also choose how finished work lands, as a pull request you merge or straight onto your branch.

### See where everything stands

Open the dashboard in your browser:

```sh
legion dashboard
```

<img src="docs/images/dashboard-needs-you.png" alt="The All work page. 1: the questions that need you, one of them open with two answer buttons. 2: the Inbox with a letter that waits for you. 3: the running work, grouped by project." width="846">

#### See what waits for you

One page puts your decisions first, above the work that goes on without you.

1. Questions your Guardians have for you. Open one to read the advice and pick a prepared answer.
2. Letters that wait for your answer.
3. Running work, grouped by project.

<img src="docs/images/dashboard-guardian.png" alt="The page of one project. 1: what the Guardian says about the work now. 2: three running tasks with their accounts and times. 3: the milestone in work with its tasks." width="846">

#### Follow your Guardian at work

A project page tells you what is happening now, in plain words.

1. The Guardian's own words about the work.
2. What is being built and checked right now, and for how long.
3. The milestone in work and its tasks.

<img src="docs/images/dashboard-goals.png" alt="The Goals page. 1: four goals, one in work, one paused and two planned. 2: the milestone in work with its tasks. 3: the two milestones that come next." width="846">

#### Keep a plan you can read

You tell your Guardian what you want to reach. It turns that into goals, milestones and tasks with you, and keeps them up to date.

1. All goals of the project: in work, paused and planned.
2. The milestone in work with its tasks.
3. What comes next.

<img src="docs/images/dashboard-artifacts.png" alt="The Artifacts page. 1: the list of artifacts, the pinned one first. 2: a drawing of a card payment, opened beside the list. 3: a link to the milestone that uses it." width="846">

#### Find the drawings and reports

What the team writes and draws for a project is kept together and opens in the page.

1. The project's artifacts, with pinned ones first.
2. A drawing, opened beside the list.
3. The work it belongs to.

<img src="docs/images/dashboard-limits.png" alt="The limits of three subscriptions. 1: a five-hour window that is running low, marked with an exclamation mark. 2: a weekly window with the time it resets. 3: a monthly allowance." width="846">

#### Know how much room you have

Your subscriptions stand side by side with what each has left.

1. A window that is running low is marked.
2. Each window says when it resets.
3. A monthly allowance shows in the same way.

### Steer from your phone

Remote control is optional, for when you step away. You can open the dashboard in your phone's browser, talk to a Guardian in a chat, or both. Your computer stays on with Legion running.

<img src="docs/images/dashboard-phone.png" alt="The dashboard on two phones. 1: the questions that need you, on top of the first screen. 2: the Guardian's story on the project page." width="846">

1. What needs you stays on top.
2. The Guardian's story reads without side scrolling.

#### Open the dashboard on your phone

Legion listens on your computer only, so you bring the way in: a private network, another tunnel, or your own hosting behind a proxy. Tailscale is one example:

1. **Fix the port.** In `legion`, open **Options** → **Service** → **Port**. Without a fixed port it changes at each start.
2. **Open the way in.** Install Tailscale on the computer and the phone, sign in on both, and switch on HTTPS certificates on its admin page. On the computer, run `tailscale serve --bg <port>`. The dashboard is then at `https://<your-computer>.<your-network>.ts.net` for devices in your Tailscale network, and for anyone you share this computer with there. It stays on after a restart, and `tailscale serve --https=443 off` ends it. The computer and network names appear in public certificate logs. See [Tailscale Serve](https://tailscale.com/kb/1312/serve).
3. **Make a token for the phone.** In `legion`, open **Authorization** → **New token** and name it after the device. Every token can read: it sees the whole dashboard and your letters. Add **answer** and it can also send the prepared answers in your name. Copy the token when it is shown, because the text appears only then, and sign in with it within ten minutes.
4. **Sign in on the phone.** Open your address with `/dashboard` at the end, paste the token and select **Sign in**. The sign-in lasts as long as the browser tab and survives a reload. After you close the tab, paste the token again, so keep it in your password manager.

**Lost a phone, or a token got into the wrong hands?** Open that token under **Authorization** and select **Revoke**, or **Change the token**. The old token stops working, and an open page loses access at its next refresh, usually within seconds. With one token for each device, the others stay signed in.

Any other tunnel or proxy works if it serves HTTPS and passes on the address the browser asked for (the `Host` header). If it rewrites that, Legion takes the phone for the computer itself, and the page only says "Run legion dashboard again." instead of asking for your token. Prefer a private way in over a public one. [More on remote access](docs/reference.md#check-that-legion-works).

Save your address under **Options** → **Service** → **Address for other devices**, and Legion can send you the link in the chat.

#### Ask in the chat

Connect Telegram or Microsoft Teams from **Channels** in Legion and choose a topic for the Guardian you want to talk to. Keep talking to it from your phone, answer its questions and read its reports while the work goes on. In Telegram it can also transcribe your voice messages on your machine and send an audio reply when you ask.

Telegram also takes commands. Legion answers these four itself, so they need no Guardian and use no subscription:

| Command | What you get |
| --- | --- |
| `/status` | Whether Legion is running and what has a problem |
| `/limits` | What is left on each account |
| `/inbox` | The letters that need you, or **No letters need you** |
| `/dashboard` | The link to your dashboard |

`/dashboard` is in the bot's menu from the start. Type the others, or add them to the menu on the channel's page in Legion. There you can also add your own commands, each sending a message you prepared to the Guardian of the topic.

### Lessons that carry over

The overseer works the way I learned to work: a tidy repository, docs kept in step with the code, a proper finish to every milestone. Turn on the shared knowledge during setup and it also keeps the lessons from each project, so the next one starts smarter. [How knowledge works](docs/reference.md#knowledge-baseline)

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

1. Run `legion account add <tool> <name>` with a tool from the installer's list. Approve the setup, then run the sign-in command it gives you.
2. Run `legion` from any folder. Choose **New session** to pick or create a Guardian, then say what you want done.

On your next visit, pick a recent session to open it in its repository with the conversation you left there.

To add another subscription, ask your Guardian: "Add a Codex account called `codex-a`." `legion status` shows what is set up, and `legion update` keeps Legion current. [Commands, update and uninstall](docs/reference.md)

### Optional: another computer as a worker

Run this on the computer running Legion and follow the prompts.

```sh
legion remote setup build-box
```

Then tell your Guardian "Add a Codex account on build-box", and it takes over from there. See the worker guide for [Windows](docs/remote-windows.md), [Linux](docs/remote-linux.md) or [macOS](docs/remote-macos.md).

## Working with Legion: hints from real use

Legion delivers working features. But a feature can work and still be built in a way that is hard to keep. This is where your experience matters. Here is how one project went for me.

1. **The specification was ignored.** The project had a large architecture specification. Legion's first run read the code around it, which worked, but it did not read the specification. It changed things that should stay the same, and it broke the specification. I told it to read and follow the specification. I also told it to tell me first when something in the work contradicts the specification. Theory and practice can differ, and something simple in words can be too hard to build. Legion saved this rule in its notes, memory and knowledge, and it followed the rule after that.
2. **The feature came with extras.** It built what I asked for, and it added things I did not ask for. For example, it added JSON serialization to entities that should be serialized only as binary. One library did not work on all platforms, so it replaced it with our own library. I had allowed that. Then it also switched old code to the new library. That old code should have stayed as it was, because we were building a new way next to it. I told it that old code must work as before and only new code uses the new library. It fixed this.
3. **The pull request was too big to review.** Next I got a pull request with 11k changed lines. Nobody can really review that. So I changed the process for this project: stacked pull requests, each one a finished, independent feature of a reasonable size. Legion worked this way from then on, and I could review every change.
4. **The series lost its coherence.** When the feature was done, the split had left a lot of repeated documentation. Many tests also checked almost the same things. So now I add one more milestone after a series. Its goal is less code and fewer repeated tests, with no lost features. Legion now plans with this in mind too.

The result was good for the business. But it was built in a way that would cost a lot of technical debt later. You are the one who can see that early.

These are things you can run into. Your flow may go differently from what you expect. That is normal. Build the habit of correcting Legion and telling it how to work. Say it once, and Legion keeps it in its notes and knowledge. Legion is not a magic box. It works well when you guide it.

## What is coming

Legion grows with the way I work. Next on the road:

- **More channels:** Slack next to Telegram and Microsoft Teams.
- **More tools and models:** fuller support for Antigravity CLI, OpenCode and models that run on your own computer.

## Security

An agent that runs commands can break things, even when it means well. How much of that risk is fine depends on your code, your computer and your day. So you choose, step by step, from the most separate to the most free:

1. **A computer of its own.** Members work on another machine, under their own login. They get a copy of the project, and the rest of your files are not there. The machine is yours, so you also decide what it may reach on the network.
2. **A container on your computer.** The member runs as a user without special rights. It sees its own checkout and the folder with its sign-in, and the rest of your files stay outside. It can reach the internet.
3. **On your computer, with limits.** This mode is called **Limited**. The coding tool keeps the member to writing in its checkout and the few folders it needs. It helps against accidents. How strict it is depends on the tool and your system, and it is no wall against code you do not trust.
4. **On your computer, with Full access.** The member can do what you can do. Everything works, and nothing stands in its way. It is told to stay in its checkout, but nothing holds it there.

The installer asks you to choose between the last two, with Full access preselected, and you can change it later in **Options**. You can also mix the steps: your own project on your desk, unknown code in a container, the long night build on the PC in the corner. [How the places differ](docs/reference.md#member-placement)

## Learn more

- [Setups that work](docs/setups.md): real setups, or share yours in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251).
- [Technical reference](docs/reference.md): commands, installer options and files.
- [DESIGN.md](DESIGN.md): architecture, for contributors.
- [AI.md](AI.md): contracts for AI agents that use Legion.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to send a pull request.

License: [MIT](LICENSE).
