# Setup

Preserve unrelated orchestration files, including installed skills and plugins.

If install or update skips a tool, explain the printed reason. When the skill defines a version banner, the command on PATH must identify the expected CLI and meet any minimum version. With no usable CLI and no failed accounts, Legion installs or refreshes the `legion` command. Follow any PATH instructions first. For a first account, use the printed tool list and `legion account add <tool> <name>`. Ask before installing and have the owner run the sign-in command printed after account setup.

## Choose where notes live

Offer these once for a fresh setup. Put Private first and recommend it:

- **Private (default):** Orchestration notes and history stay on this PC in `.legion/`, with their own Git history. Nothing appears in the repo or on GitHub. To keep them on other machines, you can later push `.legion/` to a private repo.
- **Shared:** Orchestration notes are committed with the code. Teammates and other machines see them. Use this for private or team repos.

For an existing or incomplete setup, follow [storage and ignores](layout.md#storage-and-ignores) for Git evidence and when to ask the owner again.

## Create or update

1. Check the layout and gate with the owner: the mode above, which rules file is authoritative if unclear, and the one command that gates a task, if any. If no Design choice is agreed yet, ask once where the repository keeps its design, for example `DESIGN.md` or `docs/design/` (System Coherence). Offer missing Git tools through [tools.md](tools.md).
2. Run the setup script once as below; it creates missing files and commits the setup.
3. Re-read the result and refresh the place context after setup. Record the agreed Design path under [Repository choices](workflow-template.md#repository-choices) in `workflow.md`. In Shared mode, commit that edit to the code repository. Confirm every configured step resolves to an indexed script and `project.json` validated.
4. If the owner wants project-specific tools for container members, guide them through [reviewing, approving and trying a named container environment](contained.md).

## Setup script

For tool operations, read `skills/legion-<agent.tool>/SKILL.md` using the selected account's `agent.tool`; stop if it is missing.

One run does the whole fresh setup, `--mode shared` for the other choice (Private is the default):

```text
legion repository setup --repo <repo> [--mode shared] [--gate '<command>'] [--rules-file <file>]
```

It creates `project.json`, `workflow.md` with the rules block (Private) or the rules file block (Shared), the script index, history and local docs from the templates in this folder, applies the ignore rules in [layout.md](layout.md), and commits only the setup files it wrote or left pending, plus `.gitignore` and the rules file (Private in the inner repository); the owner's other files stay out. `--gate` also writes `check-task.ps1` and its index row. Existing files stay byte-identical; a partial setup prints a `skip:` line for each one it keeps. A setup path that has both staged and unstaged changes stops setup with a one-line message; it never commits the unstaged part, and the owner's untracked files stay out. It stops before any change when a file it must edit has uncommitted edits. It validates `project.json`; a repeat prints `skip: <Mode> orchestration (already done)`.

Setup checks the packaged tools' rules files and import syntax offline. With several known files, it uses the one all others import directly. Imports in prose and list items count. Pass `--rules-file` when the choice is ambiguous or the repository uses a different file.

The Design choice in `workflow.md` gives the home for product specs, and the plan path gives the home for local plans. Add strategy items through the [overseer's work cycle](roadmap.md). New scratch output belongs in `.legion/temp/`. Follow [takeover.md](takeover.md) to save the session handoff.

For container members that need custom repository tools, follow the [container environment setup and qualification guide](contained.md).

## Dismiss orchestration

Use `legion dismiss [--yes]` inside the repository, from a Guardian session or the owner's shell. Run it without `--yes` to show the owner the file changes, lane worktrees, including any with uncommitted work, other sessions that read this place, unfinished dispatches and the number of artifacts to be deleted before asking once. Collect the results the owner wants to keep. Copy those reports and `.files/` folders and any artifacts they want to keep to a location outside `.legion/` before dismissal. In the owner's terminal they can answer the prompt directly. If you show them the preview in chat, closed input declines and you can rerun with `--yes` after their approval. Removing Private orchestration deletes its local history. Shared file changes stay uncommitted. Open sessions keep their conversations and handoffs. They can reread this place and keep working in other repositories. Calls that require the removed setup report `This folder has no usable .legion setup. In a Git repository, legion repository setup creates it.` When the owner approves setup, run it in the repository. Report the final result, including any ignore lines left for the owner.

## Update Legion

Tell the owner “Save your work, close Legion, run `legion update` in a terminal, check its result, then run `legion` in your repository.”

If Windows schedules the command replacement, have the owner check the named log before reopening Legion. If uv fails or the new launcher cannot start, the log and Status say whether rollback left a working command and give the next command. When Legion cannot start, use the bootstrap line shown in the result. The bootstrap update line keeps the registered track. If the new command works and its source record is blocked, resolve the obstruction and choose Repair in Status or run the install command shown in the log. [Install reference](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#command-installation-and-path)

If the update asks you to clear stored mail, finish or delete the open letters and waiting messages in Inbox. Review the list of channels and own programs to connect again before approving the update.
