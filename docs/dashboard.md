# The dashboard

The dashboard gives you one calm place in your browser to see what your Guardians are doing, answer what waits for you, read letters, and inspect plans, files and finished work. Open it from the Legion menu or run:

```sh
legion dashboard
```

The left menu lists **All work**, **Letters**, each **Project** with its pages, and each **Guardian** with its pages. This tour follows the menu from top to bottom and ends on a phone. For port, token, keyboard and browser options, see [the dashboard reference](reference.md#read-status-before-making-changes).

## All work

All work is the landing page. It gathers what needs a decision, new letters, running work, active accounts and subscription limits in one place.

<img src="images/dashboard-needs-you.png" alt="The All work page. 1: the questions that need you, one of them open with two answer buttons. 2: the Inbox with a letter that waits for you. 3: the running work, grouped by project." width="846">

1. **Needs you** holds questions and approvals from your Guardians. Open a line to read the full question, and press a prepared answer when choices are offered.
2. **Inbox** lists letters waiting for you, with a link to **All letters** below it.
3. **Now** groups running Guardians and members by project. Choose **Open \<project\>** to jump straight into that project's overview.

Beside them, **Accounts at work** shows which accounts each Guardian and its members are using, with quiet Guardians listed underneath.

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
3. **Save as artifact** copies the letter and its files into the project (or Guardian) so they stay after the letter expires or is deleted. Once saved, the button turns into **Open the artifact**.
4. On the Legion computer or with an answer token, you can give the letter to a Guardian, put an in-work letter back in the queue, or delete it permanently.

## Projects

Open a project in the left menu to reach its six pages: **Overview**, **Goals**, **Backlog**, **Documents**, **Artifacts** and **History**.

### Overview

The project overview focuses on what is happening in one project right now. Any Needs you items or Inbox letters for that project appear at the top.

<img src="images/dashboard-guardian.png" alt="The Overview page of one project. 1: what the Guardian says about the work now. 2: three running tasks with their accounts and times. 3: the milestone in work with its tasks." width="846">

1. The Guardian's current story for the project, in plain words.
2. Members currently building or checking work, with the account and elapsed time for each.
3. Active milestones and their tasks, with a link to the goal they belong to.

### Goals

Goals shows the project's plan as goals, milestones and tasks. Filter the list by **All**, **In work**, **Paused**, or **Planned**.

<img src="images/dashboard-goals.png" alt="The Goals page. 1: four goals, one in work, one paused and two planned. 2: the milestone in work with its tasks. 3: the two milestones that come next." width="846">

1. Pick a goal on the left to open its plan on the right.
2. Open a milestone to see its tasks, their status and any linked artifacts. One milestone opens at a time.
3. Planned milestones stay visible below so you can see what comes next.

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

Artifacts holds drawings, reports, comparisons and other packs your Guardians save for you. Search by name or `#tag`, or filter by **Pinned** and tags.

<img src="images/dashboard-artifacts.png" alt="The Artifacts page. 1: the list of artifacts, the pinned one first. 2: a drawing of a card payment, opened beside the list. 3: a link to the milestone that uses it." width="846">

1. Pick an artifact pack on the left; pinned packs appear first.
2. Inspect drawings, formatted notes or data files beside the list, expand them to a larger view, or download them.
3. Jump straight to the goal, milestone, task or backlog item that uses the pack.

Each Guardian also has an **Artifacts** page under **Guardians** in the menu. It works in the same way for files saved with that Guardian rather than one project.

### History

History records finished and removed goals, milestones, tasks and backlog items so you can check what was delivered or why something was dropped.

<img src="images/dashboard-history.png" alt="The History page. 1: filters for Today, Yesterday, Week, All and Custom range. 2: closed items grouped by day. 3: the opened milestone with its result, your words, tasks and linked artifacts." width="846">

1. Filter by **Today**, **Yesterday**, **Week**, **All**, or a **Custom range**.
2. Entries are grouped by finish day (or filing day when the finish time is unknown).
3. Open an entry to read its result or removal reason, your original words, the tasks inside it, and any artifacts it left behind.

## Guardians

Open a Guardian in the left menu to see its **Overview** and its **Artifacts** (described above).

### Overview

The Guardian overview shows everything one Guardian is handling across its open windows and projects.

<img src="images/dashboard-guardian-page.png" alt="The Overview page of one Guardian. 1: open Guardian windows and their stories. 2: running members with a link to open the project. 3: accounts at work for this Guardian." width="846">

1. Open windows for this Guardian and what each is working on.
2. Members currently running for this Guardian, with links into each project.
3. **Accounts at work** showing which accounts this Guardian and its members are using.

## On your phone

The dashboard adapts to a phone screen without losing any page. The left menu folds behind the top-left button, and the count of Needs you items stays visible in the top-right corner.

<img src="images/dashboard-phone.png" alt="The dashboard on two phones. 1: the questions that need you, on top of the first screen. 2: the Guardian's story on the project page." width="846">

1. On **All work**, **Needs you** opens first while Inbox, Now, Accounts at work and Limits fold into rows you tap to open.
2. On a project or Guardian page, **Now** opens first with a **Read more** toggle for longer stories. Opening a list item fills the screen with a back button to return to the list.

To reach the dashboard from a phone or another device over HTTPS, see [Open the dashboard on another device](reference.md#open-the-dashboard-on-another-device).
