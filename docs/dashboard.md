# The dashboard

The dashboard gives you one calm place in your browser to see what your Guardians are doing, answer what waits for you, read letters, and inspect plans, files and finished work. Open it from the Legion menu or run:

```sh
legion dashboard
```

The left menu lists **All work**, **Letters**, each **Project** with its pages, and each **Guardian** with its pages. This tour follows the menu from top to bottom and ends on a phone. For CLI and browser options, see [Check that Legion works](reference.md#check-that-legion-works).

A **Guardian** is your long-running coordinator for one or more projects (shown as **overseer** in Accounts at work), and each open chat with it is a **window**. A **member** is a short-lived agent a Guardian starts to build or review one task.

## All work

All work is the landing page. It gathers what needs a decision, new letters, running work, active accounts and subscription limits in one place.

<img src="images/dashboard-needs-you.png" alt="The All work page. 1: the questions that need you, one of them open with two answer buttons. 2: the Inbox with a letter that waits for you. 3: the running work, grouped by project." width="846">

1. **Needs you** holds questions and approvals from your Guardians. Open a line to read the full question, and press a prepared answer when choices are offered.
2. **Inbox** lists letters waiting for you, with a link to **All letters** below it.
3. **Now** groups running Guardians and members by project. Choose **Open \<project\>** to jump straight into that project's overview.

Beside them, **Accounts at work** shows which accounts each Guardian (labelled **overseer**) and its members are using, with quiet projects and Guardians listed underneath.

At the bottom of All work, **Limits** shows how much of each subscription's allowance is left when accounts are configured. Click a subscription box to see every account sharing it.

<img src="images/dashboard-limits.png" alt="The limits of three subscriptions. 1: a five-hour window that is running low, marked with an exclamation mark. 2: a weekly window with the time it resets. 3: a monthly allowance." width="846">

1. A short quota period (such as five hours) that is running low is marked with an exclamation mark.
2. A weekly quota period shows the remaining share and when it resets, if known.
3. A monthly allowance appears in the same way.

## Letters

**Letters** (the full list behind **Inbox**) holds messages arriving from outside forms, chat channels and other Guardians. Filter the list by **All**, **Needs you**, **Waiting and in work**, or **Finished**.

<img src="images/dashboard-letters.png" alt="The Letters page. 1: the list of letters with their sender, destination and state. 2: the opened letter text and its attached file. 3: Save as artifact below the file. 4: Give it to a Guardian, Put it back and Delete this letter." width="846">

1. Pick a letter in the list to open it beside the list.
2. Read the message and open or download any attached files.
3. **Save as artifact** copies the letter and its files into the project's (or Guardian's) saved **Artifacts** so they stay after the letter expires or is deleted. Once saved, the button changes to **Open the artifact**, which also works with a read-only token.
4. You can also assign the letter to a Guardian (**Give it to a Guardian**), return an active letter to the queue (**Put it back**), or delete it permanently (**Delete this letter**).

## Projects

Open a project in the left menu to reach its six pages: **Overview**, **Goals**, **Backlog**, **Documents**, **Artifacts** and **History**.

### Overview

The project overview focuses on what is happening in one project right now. **Needs you** appears at the top; any **Inbox** letters for the project sit below **Now**.

<img src="images/dashboard-guardian.png" alt="The Overview page of one project. 1: what the Guardian says about the work now. 2: three running tasks with their accounts and times. 3: the milestone in work with its tasks." width="846">

1. The Guardian's current story for the project, in plain words.
2. Members currently building or checking work, with the account and elapsed time for each.
3. **Milestones in work** and their tasks, with **Goals in work** below them.

### Goals

Your Guardian turns what you want into goals, milestones and tasks. Goals shows the project's plan, along with any milestones **Without a goal**. Filter the list by **All**, **In work**, **Paused**, or **Planned**.

<img src="images/dashboard-goals.png" alt="The Goals page. 1: four goals, one in work, one paused and two planned. 2: the milestone in work with its tasks. 3: the two milestones that come next." width="846">

1. Pick a goal on the left to open its plan on the right.
2. Open a milestone to see its tasks, their status and its closing steps. One milestone opens at a time.
3. Planned milestones stay visible below, and any linked artifacts appear at the foot of the goal.

### Backlog

Backlog keeps ideas and requests parked for later, separate from the active plan.

<img src="images/dashboard-backlog.png" alt="The Backlog page. 1: filters for All, New this week and Older. 2: parked items with their dates and artifact counts. 3: the opened item with Why it matters, Your words, Where it comes from and linked artifacts." width="846">

1. Filter by **All**, **New this week**, or **Older**.
2. Pick a parked item in the list; rows show when it was parked and how many artifacts it links to.
3. Read why it matters, your original words, where it came from, and open any linked artifacts.

### Documents

Documents lets you read the committed files in the project's `docs/` folder directly in the browser.

<img src="images/dashboard-documents.png" alt="The Documents page. 1: search box to find files by name. 2: folders and markdown documents in the project's docs folder. 3: the opened document with larger view, download and formatted text." width="846">

1. Filter the tree by file name.
2. Browse folders and pick a document on the left.
3. Read formatted text (including Mermaid diagrams), switch to a larger view, or download the file.

### Artifacts

Artifacts holds drawings, reports, comparisons and other files your Guardians save for you. Search by name or `#tag`, or filter by **Pinned** and tags.

<img src="images/dashboard-artifacts.png" alt="The Artifacts page. 1: the list of artifacts, the pinned one first. 2: a drawing of a card payment, opened beside the list. 3: a link to the milestone that uses it." width="846">

1. Pick an artifact on the left; press the star beside a row to pin it so it stays at the top.
2. Inspect drawings, formatted notes or data files beside the list, expand them to a larger view, or download them.
3. Jump straight to the goal, milestone, task or backlog item that uses the artifact.

Each Guardian also has an **Artifacts** page under **Guardians** in the menu. It works in the same way for files saved with that Guardian rather than one project.

### History

History records finished and removed goals, milestones, tasks and backlog items so you can check what was delivered or why something was dropped.

<img src="images/dashboard-history.png" alt="The History page. 1: filters for Today, Yesterday, Week, All and Custom range. 2: closed items grouped by day. 3: the opened milestone with its result, your words, tasks and linked artifacts." width="846">

1. Filter by **Today**, **Yesterday**, **Week**, **All**, or a **Custom range**.
2. Entries are grouped by day.
3. Open an entry to read its result or removal reason, your original words, the tasks inside it, and any artifacts it left behind.

## Guardians

Open a Guardian in the left menu to see its **Overview** and its **Artifacts** (described above).

### Overview

The Guardian overview shows everything one Guardian is handling across its open windows and projects. Any **Needs you** items and **Inbox** letters for that Guardian appear above its windows.

<img src="images/dashboard-guardian-page.png" alt="The Overview page of one Guardian. 1: open Guardian windows and their stories. 2: running members with a link to open the project. 3: accounts at work for this Guardian." width="846">

1. Open windows for this Guardian and what each is working on.
2. Members currently running for this Guardian, with links into each project.
3. **Accounts at work** showing which accounts this Guardian and its members are using.

## On your phone

### Open the dashboard on your phone

Legion listens on your computer only, so you need your own private HTTPS tunnel (such as Tailscale) to reach it from a phone. Anyone who opens `/dashboard` sees only the sign-in page, but anyone with a token can read everything on the dashboard, including your letters.

When you open the dashboard on another device, you sign in with a **token** (a device passcode you create in `legion`). A read-only token can browse every page and open saved artifacts. To send prepared answers, manage letters (save, give, put back or delete), or pin artifacts, give the token the **answer** right.

1. **Set a fixed port.** In `legion`, open **Options** → **Service** → **Port** and enter a free port, such as `8765`. Legion restarts the background service automatically; if you started the service manually, restart it yourself.
2. **Expose the port with Tailscale.** Install Tailscale on both devices, sign in, and enable **MagicDNS** and **HTTPS Certificates** on the **DNS** page of the Tailscale admin console. (Note: issuing an HTTPS certificate puts your computer's full Tailscale name in public certificate logs.) Run `tailscale serve status` on your computer to check that port 443 is free, then run `tailscale serve --bg 8765`. The command prints your address (`https://<your-computer>.<your-network>.ts.net`), which is reachable by your Tailscale network and anyone you share this computer with. [Tailscale Serve](https://tailscale.com/kb/1312/serve)
3. **Make a token.** On `legion`'s start page, open **Authorization** → **New token** and name it after the phone. It can read; switch on **answer** to also send prepared answers in your name. Copy it while it is shown and keep it in your password manager.
4. **Sign in within ten minutes.** On your phone, open `https://<your-address>/dashboard`, paste the token and select **Sign in**. If ten minutes pass first, open the token in **Authorization** and choose **Change the token**. Your sign-in lasts until you close the browser tab; after that, paste the token again.
5. **Tell Legion the address.** In `legion`, open **Options** → **Service** → **Address for other devices** and enter the address from step 2.

**What "Address for other devices" does.** It tells Legion where your other devices find the dashboard, for example `https://<your-computer>.<your-network>.ts.net`, with `:8443` at the end if you use that port. You can leave out `/dashboard`; Legion adds it. When you send `/dashboard` to your Telegram bot, Legion answers with this link, so you do not have to remember it. The link holds no token. The option only saves the address: the tunnel from step 2 opens the way in, and the dashboard works on your phone without the option, too. Clear the field to remove the address. Changes work at once.

**Busy port or turning Tailscale off.** If port 443 is already in use, run `tailscale serve --bg --https=8443 8765` instead and add `:8443` to your address. Tailscale Serve stays active after a reboot; stop it later with `tailscale serve --https=443 off` (or `--https=8443 off`).

**Lost the phone?** Open its token under **Authorization**, choose **Revoke** and type `yes`. An open page loses access at its next refresh; an offline one still shows what it had loaded. Use one token for each device.

Using another tunnel or your own proxy? First read [Open the dashboard on another device](reference.md#open-the-dashboard-on-another-device).

### How the pages fold on a phone

The dashboard adapts to a phone screen without losing any page. The left menu folds behind the top-left button, and on overview pages the count of Needs you items stays visible in the top-right corner (list pages show their item count instead).

<img src="images/dashboard-phone.png" alt="The dashboard on two phones. 1: the questions that need you, on top of All work. 2: Milestones in work and Goals in work on the project page." width="846">

1. On **All work**, **Needs you** and **Now** open first while Inbox, Accounts at work and Limits fold into rows you tap to open.
2. On a project page, **Needs you**, **Milestones in work** and **Goals in work** open first, while **Now** and **Inbox** fold. On a Guardian page, **Needs you**, **Windows** and **Now** open first. Tapping a list item opens it full screen with a back button.

## Ask in the chat

In `legion`'s **Channels** menu, connect a [Telegram](reference.md#pairing-telegram) or [Microsoft Teams](reference.md#pairing-microsoft-teams) bot and choose a topic for your Guardian so you can send questions and read its reports. To approve actions like merges from chat, switch on [Orders](design/post.md#orders) for that topic. Warning: whoever controls the channel can then give orders in your name. With [voice set up](../plugins/legion/skills/legion-voice/SKILL.md), a Guardian can also transcribe your Telegram voice messages and send spoken replies on request.

Telegram also takes commands, each sent on its own. Legion answers these four itself, with no Guardian and no subscription use:

| Command | What you get |
| --- | --- |
| `/status` | Whether Legion is running and what has a problem |
| `/limits` | The quota readings Legion has, and reported problems |
| `/inbox` | The letters that need you, or **No letters need you** |
| `/dashboard` | Your saved dashboard link, or where to set it |

`/dashboard` is in the bot's menu by default. Open the channel's page in `legion` to add the other three commands, or to add custom commands that send preset text to the topic.
