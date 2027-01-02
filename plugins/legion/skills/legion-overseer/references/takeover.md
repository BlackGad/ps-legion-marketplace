# Takeover and handoff

Apply the member guard in [legion-overseer](../SKILL.md) before any takeover.

Reconcile all promised future outcomes under [pending results](pending-results.md), including hosted checks and external jobs as well as worker rows.

## Launch context

On the owner's request or the Legion start prompt, call `overseer`. Pass the call ID as `session` if the hook gave one or this chat already has one. If you lost the call ID in an open chat, call `overseer` with the short ID to continue the same session in a new conversation. Otherwise, without an ID or when the answer says the ID belongs to a different launch, call `overseer({})`. If the answer lists choices, ask which one the owner wants unless the owner already named it. In an open chat, pass the Guardian ID as `guardian` for a new session or the short ID as `session` to continue. Give the chat's folder as `path`, and its tool as `tool` when the app does not identify it. If there are no Guardians, ask for a name and one duty and pass them in `name` and `duty` after the owner answers. If the tool is missing or still fails, tell the owner and do not act as a Guardian.

The `overseer` answer starts the base context. Pass its call ID as `session` with each Guardian call, including every page. For shell calls from an open chat, use `--input -` to pass it on standard input. Keep the call ID and short ID in any summary of an open chat. The short ID is the four characters before the first hyphen in the call ID. A waiting letter cannot wake an open chat. Legion cannot remind an open chat at the end of a turn. Wait for each run you start and collect it. Guardian tool replies can remind you when you call them again. Follow its `context` continuation using the [paging rule](read-tools.md#paged-reads) and load the skills in the full answer before acting. Read the place with `context({"path":"<folder>"})` before working there. Follow the context pack for owner notes, routing lines, the Guardian's profile and repository rules. For shell use in an attached launch, read the base with `legion mcp context` and the place with `legion mcp context -p path <folder>`. Put `--home <home>` before `mcp` for an explicit home. Tell the owner once per session if you see a size warning. If owner notes or the Guardian profile are missing, stop and tell the owner. If the answer names an unreadable file, follow the repair and reread before writes or dispatch. Save durable choices through [personalisation](../../legion-personalisation/SKILL.md#durable-choices).

When the owner tells you a file changed or a tool names a required read, read that answer again from page one. If a write was refused, retry it after following every page of the requested answers. Follow the fix Legion gives for an unreadable context file, then read that answer again. Changes to handoffs and to other Guardians leave your completed read current. A note you save leaves the affected read current if nothing else in that answer changed. When your tool shortens the conversation, reread the base and current place before continuing. If a change affects work in progress, tell the owner in one line what changes and continue under the current instructions. After a compaction or restart, also reread recorded rulings and the strategy items before answering about plans.

If the base or `overseer` says your session was removed, stop Guardian work in that chat.

## Story and title

In a Legion window, follow **Keep the owner with you** in the base context. Call `story({"session":"<call ID>","title":"Shop payments","text":"<new story>"})` when work starts, changes or reaches a new wait. Give it a one-line title of at most 60 characters. Use a few plain words for work the owner would recognise. Put progress and waits in the story. A title the owner set stays in place, and the answer says so. If the story could not be saved after the title was set, retry with the title and story together.

An open chat has no story tool. When the work is clear there, call `overseer({"session":"<call ID>","title":"<short title>"})`. Keep the call ID in this session and out of titles, notes, handoffs and messages.

## Takeover brief

After the full context read, call `status` once with `view=takeover` and finish any pages using the shared rule above. If discovery or startup fails, report the fallback and run `legion mcp status -p view takeover`. Set `repo` to the place you want to read. In the shell, pass `-p repo <folder>` when it differs from the current directory. On refusal, follow the [takeover checks](#takeover-checks).

Use the session handoff preview. If it is `truncated`, read all pages of `context({"handoff_session":"<short ID>"})` using `launch.session` from the brief. Start from the [template](handoff-template.md) for a missing or empty handoff. If the part is damaged, use the same context call to read its available text and repair message. Keep the work you can recover and save a replacement with the returned tag. Check the project and scripts files the brief points to. For a collection marked `partial`, run its `full_read` command from the brief's repository. If strategy reports `interrupted`, show the owner the message before any roadmap write and follow the [strategy recovery and tag rules](read-tools.md#strategy).

At the first takeover of a repository, ask the owner once whether any code must stay unchanged, and save the answer through [Durable choices](../../legion-personalisation/SKILL.md#durable-choices), with shared scope only when the team shares the choice. Every member brief carries that list.

Read only the follow-ups the takeover needs:

- Check [Inbox](inbox.md) for waiting owner letters.
- Check code Git status and recent commits. In Private mode, check the inner Git status and log too.
- Open the relevant history, spec and plan when present. Use the [strategy reads](read-tools.md) for IDs, order and detail. The brief counts the tasks of finished milestones and lists open small requests and started standalone milestones in `strategy.onItsOwn`. It marks planned requests and shows up to 50 entries by default. Use `strategy.next` for the proposal, pause lines and waiting reasons. If it is null, report `strategy.nextProblem` when present and read the lists again. Follow [takeover status](roadmap.md#takeover-status) when replying.
- Read the limits lines in this brief. Watch `low` windows and prefer `expiring unused` quota when the owner's routing allows it. Use [Account limits](read-tools.md#account-limits) for live checks and [Overseer account warnings](read-tools.md#overseer-account-warnings) for thresholds and repeat warnings.

Commit history detail and item notes in the Git repository that owns `.legion/state`. Private uses `git -C <repo>/.legion` with paths such as `state/history/<file>`. Shared uses `git -C <repo>` with `.legion/state/...` paths. Keep code commits in the outer repo. Stage only the intended files. The strategy tools commit structured changes themselves.

The owner can also open a Guardian from any folder with `legion`. An unattended launch uses `legion --guardian <id> --account <id>`.

## Takeover checks

At takeover, continue only after a complete context read and a successful takeover brief. Goals and backlog writes, dispatch and manual settlement check whether this session has read the current base and the relevant place.

For a failed context read or brief, including any refusal, stop overseer work and tell the owner the reason in one message in the current chat or as an answer to the letter. If Legion says to open the repository through Legion, ask the owner to open a Guardian with `legion`. After fixing the cause, start again with the full context read.

## Save the handoff

Save at the end of each piece of work and before you end or hand over, before asking the owner a question after the context read, and before the tool shortens the conversation when it gives you notice.

Use the [template](handoff-template.md). Start with `## Now` on the first line, close any code fences in that section, and keep it within 1 KiB (1,024 UTF-8 bytes including the heading). The whole handoff can use up to 1 MiB. Keep branch and base together. Record pending work, decisions and the exact next action. Put finished milestone evidence in its companion or link it there. Finishing a milestone on its own files its companion with the milestone. Otherwise, finishing the goal files the companion with the goal.

Each save replaces the whole part, so send everything still needed. If you no longer have the full text in view, read it first with `context({"handoff_session":"<short ID>"})` and follow its pages. Keep it short because every save and full read uses context for the entire text.

Read the full handoff with `context({"handoff_session":"<short ID>"})` and follow every page. Use the returned `tags` in `overseer({"session":"<call ID>","handoff":"<complete handoff text>","tags":{"handoff.md":"<tag from the read>"}})`. The save returns the new tag. If Legion says the file changed, follow its read call, join the saved work with your changes and retry with the current tag. If Legion cannot read the file, retry the read and check file access before saving. The base shows summaries of other sessions of this Guardian for information about their work. Keep your session's work in its own part.

## Reconcile running work

At takeover, including after context compaction, recover unresolved promises, evidence and local scratch references from the handoff. Reconcile every open dispatch from the brief and its continuations with every dispatch ID in the handoff. Members run detached. Read base context before settling a run, including a run started by a peer. Read place context when the run names a repository. Follow the recorded review and approval steps. If a dispatch request was interrupted, its ID may be recorded only in the handoff. Check each ID once with `legion wait <id> --timeout 0`. Record the result in one row per ID, then act on it. Check each `## Needs you` bullet and remove what is settled.

- If the journal knows the ID, keep its reservation and never dispatch a known ID again. Re-arm [pending waits](pending-results.md) or follow [settlement](task-loop.md#settle-and-close) for a terminal run.
- If stderr confirms `unknown dispatch <id>` for a current interrupted request, load the exact saved request and repeat it with the same ID and inputs. If the scratch file is unavailable, record the blocker and recover the inputs before retrying. For any other exit 2 diagnostic, follow the [wait results](task-loop.md#wait-results) before retrying.
- Resume any recorded review and next action even if its dispatch is already closed.

For a `Legion running` row with no dispatch ID, check first for a report under the [member contract](../../legion-member/SKILL.md). If only a task commit exists, review it against the plan or scoped brief and record the missing report. Otherwise check work left in the worktree. Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`, list untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/` preserving their relative paths, and record the paths in the handoff. Then dispatch afresh under a new ID with the patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves.

After every row is checked, [report takeover status](roadmap.md#takeover-status) in the owner's preferred style using the shared [terms](terms.md). [Save the reconciled handoff](#save-the-handoff) before new dispatch or milestone questions. Record each milestone step before taking it.

### Record a dispatch before calling

Save the exact MCP arguments, with `action: start` beside the `request` object holding `kind` and `task`, in the repository’s ignored local `.legion/temp/dispatch-requests/<id>.json` before writing the handoff row. For work without a repository, keep the saved request beside the brief in `dispatch-requests/<id>.json`. To replay from the shell, run `legion mcp dispatch --input <file>` with that file. Write the routing line, task, prompt/report/log paths when known, base commit, start time, dispatch ID and scratch reference in the row. Use a repository-relative reference when the dispatch names a project. Keep attachment paths and filenames out of the handoff and committed state. Set the next action to wait for the dispatch, then review. Add the session ID when `legion wait` reports it. Use this for reviews and ad hoc runs too.
