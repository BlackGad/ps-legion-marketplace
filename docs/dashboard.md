# The dashboard

The dashboard gives you one calm place in your browser to see what your Guardians are doing, answer what waits for you, read letters, and inspect plans, files and finished work. Open it from the Legion menu or run:

```sh
legion dashboard
```

The left menu lists **All work**, **Letters**, each **Project** with its pages, and each **Guardian** with its pages. This tour follows the menu from top to bottom and ends on a phone. For tokens and browser options, see [Check that Legion works](reference.md#check-that-legion-works); for port and proxy setup, see [Open the dashboard on another device](reference.md#open-the-dashboard-on-another-device).

A **Guardian** is your long-running coordinator for one or more projects (labelled **overseer** in Accounts at work), and each open chat with it is a **window**. A **member** is a short-lived worker a Guardian starts to build or review one task.

On another device, a read-only token can browse every page and open saved artifacts; sending prepared answers, saving, giving, putting back or deleting letters, and pinning artifacts require a token with the **answer** right.

## All work

All work is the landing page. It gathers what needs a decision, new letters, running work, active accounts and subscription limits in one place.

<img src="images/dashboard-needs-you.png" alt="The All work page. 1: the questions that need you, one of them open with two answer buttons. 2: the Inbox with a letter that waits for you. 3: the running work, grouped by project." width="846">

1. **Needs you** holds questions and approvals from your Guardians. Open a line to read the full question, and press a prepared answer when choices are offered.
2. **Inbox** lists letters waiting for you, with a link to **All letters** below it.
3. **Now** groups running Guardians and members by project. Choose **Open \<project\>** to jump straight into that project's overview.

Beside them, **Accounts at work** shows which accounts each Guardian (labelled **overseer**) and its members are using, with quiet projects and Guardians listed underneath.

At the bottom of All work, **Limits** shows how much of each subscription's allowance is left when accounts are configured. Click a subscription box to see every account sharing it.

<img src="images/dashboard-limits.png" alt="The limits of three subscriptions. 1: a five-hour window that is running low, marked with an exclamation mark. 2: a weekly window with the time it resets. 3: a monthly allowance." width="846">

1. A short window that is running low is marked with an exclamation mark.
2. A weekly window shows the remaining share and when it resets, if known.
3. A monthly allowance appears in the same way.

## Letters

Letters holds messages arriving from outside forms, channels and other Guardians. Filter the list by **All**, **Needs you**, **Waiting and in work**, or **Finished**.

<img src="images/dashboard-letters.png" alt="The Letters page. 1: the list of letters with their sender, destination and state. 2: the opened letter text and its attached file. 3: Save as artifact below the file. 4: Give it to a Guardian, Put it back and Delete this letter." width="846">

1. Pick a letter in the list to open it beside the list.
2. Read the message and open or download any attached files.
3. **Save as artifact** copies the letter and its files into the project (or Guardian) so they stay after the letter expires or is deleted. Once saved, the button turns into **Open the artifact** (which a read-only token can also use).
4. You can also give the letter to a Guardian, put an in-work letter back in the queue, or delete it permanently.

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

The dashboard adapts to a phone screen without losing any page. The left menu folds behind the top-left button, and on overview pages the count of Needs you items stays visible in the top-right corner (list pages show their item count instead).

<img src="images/dashboard-phone.png" alt="The dashboard on two phones. 1: the questions that need you, on top of All work. 2: Milestones in work and Goals in work on the project page." width="846">

1. On **All work**, **Needs you** and **Now** open first while Inbox, Accounts at work and Limits fold into rows you tap to open.
2. On a project page, **Needs you**, **Milestones in work** and **Goals in work** open first while **Now** and **Inbox** fold (on a Guardian page, **Needs you**, **Windows** and **Now** open first). Opening a list item fills the screen with a back button to return to the list.

### Open the dashboard on your phone

Legion listens on your computer only, so you bring a private HTTPS way in; Tailscale is one example. At `/dashboard`, anyone who can reach your address sees only the sign-in page; anyone who holds a token can read everything on the dashboard, your letters included.

1. **Fix the port.** In `legion`, open **Options** → **Service** → **Port** and enter a free one, such as `8765`. The service restarts on it; one you started by hand needs your restart.
2. **Open the way in.** Your computer's full name will appear in public certificate logs. Install Tailscale on both devices, sign in, and enable MagicDNS and HTTPS Certificates on the **DNS** page of its admin console. Check `tailscale serve status` first. Then run `tailscale serve --bg 8765`; if port 443 is busy, add `--https=8443` and use 8443 in the address and to turn it off. It prints your address, `https://<your-computer>.<your-network>.ts.net`, open to your Tailscale network and to people you share this computer with. It stays on after a restart; `tailscale serve --https=443 off` ends it. [Tailscale Serve](https://tailscale.com/kb/1312/serve)
3. **Make a token.** On `legion`'s start page, open **Authorization** → **New token** and name it after the phone. It can read; switch on **answer** to also send prepared answers in your name. Copy it while it is shown and keep it in your password manager.
4. **Sign in** within ten minutes. On the phone, open your address with `/dashboard`, paste the token and select **Sign in**. Too late? Open the token in **Authorization** and choose **Change the token**. The sign-in lasts until you close the tab; after that, paste the token again.
5. **Save the address** under **Options** → **Service** → **Address for other devices**, and `/dashboard` in Telegram sends you the link.

**Lost the phone?** Open its token under **Authorization**, choose **Revoke** and type `yes`. An open page loses access at its next refresh; an offline one still shows what it had loaded. Use one token for each device.

Using another tunnel or your own proxy? First read [Open the dashboard on another device](reference.md#open-the-dashboard-on-another-device).

## Ask in the chat

In **Channels**, connect a [Telegram](reference.md#pairing-telegram) or [Microsoft Teams](reference.md#pairing-microsoft-teams) bot and choose a topic for your Guardian. Send it questions and read its reports. Approvals from a chat, such as a merge, need [Orders](design/post.md#orders), which you switch on for that topic; whoever controls the channel can then give orders in your name. With [voice set up](../plugins/legion/skills/legion-voice/SKILL.md), a Guardian can transcribe your Telegram voice messages and send spoken replies on request.

Telegram also takes commands, each sent on its own. Legion answers these four itself, with no Guardian and no subscription use:

| Command | What you get |
| --- | --- |
| `/status` | Whether Legion is running and what has a problem |
| `/limits` | The quota readings Legion has, and reported problems |
| `/inbox` | The letters that need you, or **No letters need you** |
| `/dashboard` | Your saved dashboard link, or where to set it |

`/dashboard` is in the bot's menu from the start; on the channel's page, add the others or your own that send prepared text to the topic.
