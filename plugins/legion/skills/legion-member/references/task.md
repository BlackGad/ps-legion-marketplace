# Task inputs and checks

Read the staged brief named by `LEGION_TASK` all the way to the end. A reopened session gets a new brief and task. The brief includes the context pack, which gives the fixed boundaries, safety defaults and the member and tool skills. Read the named files and references when your first prompt or brief gives skill paths. Otherwise load the skills by name. The task and repository rules come from the brief and checkout. Follow the report destination in the brief's `## Member report` section.

Resolve checkout paths from the checkout root. The staged brief lists the attached basenames. Read named attachments by basename from the read-only inbox beside the checkout, given by `LEGION_INBOX`. On a resume, use the attachments supplied with the current brief. For strategy and other host records, use the attached whole JSON dumps. Leave MCP configuration unchanged. Your checkout is private: follow [Private checkout members](#private-checkout-members) for its history and commits.

If a tool refuses to read a file in the run folder, report the refused path and the tool's refusal as evidence. For any missing input, state exactly what the overseer must supply. Only stop the affected work if the evidence is essential.

## Private checkout members

The checkout starts with one Git commit. Git log and blame can only see that commit and any commits you add during the run. Ask the overseer for the exact history extract you need through the report.

When the staged brief leaves committing to you, commit a changed build on the checkout's current branch, `legion-result`. Never create or switch branches. Legion applies that branch after the build's writers stop; any other local branch with new commits arrives in the overseer's repository as a kept ref. Legion refuses to import changes under `.legion/`, new paths ignored by the host worktree, or changes to paths with `~` followed by a digit in any component.

For a Limited build, Legion makes the commit after the run. Leave the Git index and history alone. If the build changed files, write the commit message to `../out/commit.md`. If the limits refuse a write, leave it alone, name the path and the reason in the report and continue where you can.

On a case-insensitive disk, Legion leaves case-only renames out of the result, so rename through an intermediate name in two runs or have the overseer do it.

A review starts at the requested commit. Write its findings or evidence into the report, which Legion collects with any report fallback.

## Machine and folder safeguards

Local runs use the owner's host rights unless the staged brief says the run is Limited. Container runs use a private checkout and a dedicated account profile that other runs on that account may share. SSH runs use the worker login's rights.

- Read installed skills and plugin files in place, including those under the current account.
- Replace external tools in tests with the repository's fakes. Point every tool configuration environment variable at a temporary home.
- End a process only by the PID your own test started. Never stop processes by name.
- If a required tool is missing or the wrong version, stop the task and report the tool, required version, observed version or absence, and blocked check. Do not fetch a replacement, a portable copy in the checkout included, or change the machine setup to make a check pass. The overseer asks the owner how to proceed. A documented check may build the repository's locked project environment inside the checkout when its downloads are turned off, for example with `uv run --offline`. If that build needs a download, stop and report it the same way.
- Keep task file access, edits, and reports inside the assigned repository or worktree and within the assigned scope, except when writing to the report destination named in the staged brief. The attachment rule under [Task inputs and checks](#task-inputs-and-checks) also applies. Keep all scratch files, including temporary test homes, logs, and check output, under `.legion/temp/`. Use allowed installed tools in place and leave these locations unchanged. If other task inputs are outside the worktree or a check needs to write elsewhere, stop and report it. The overseer must supply the inputs or resolve the check before another run.
- Commit only locally with the repository's normal Git identity. Never set a name or email or use an isolated `HOME` for a task commit. Never add an attribution trailer. Never push through any command or service, and never amend, rebase, or rewrite commits.

Every member runs in a private checkout. In Private mode members receive no `.legion/` files. In Shared mode the tracked `.legion/` files come with the commit. In both modes the indexed gate scripts stay with the overseer, who runs them on the host. Member checks are tracked repository commands (for example `tools/check.py`). Follow [Task flow](../SKILL.md#task-flow) for which checks to run. If a script or rule needs changing, stop and report it; the overseer makes that change through the main tree.

## Build guidance

**Repository layout**

- Put new files with their peers and reserve the root for repository-wide files so people can find them. Keep one authoritative copy and leave no backups or superseded files in the tree (Repository Topology).
- Check who uses a file before moving or removing it and update its callers to keep working paths intact. Limit restructuring to what the task needs so the change is easy to review (Repository Topology).

**Documentation**

- Put essential guidance where readers already look for it and use words they understand. Create AI consumer docs only on explicit request (Documentation Stratification).
- Before committing, search the repository's docs for each name the change adds or changes. Update every affected description of the current contract in the same change so readers can trust it. Preserve accurate wording and remove stale claims. Include affected docs even if the brief leaves them out, unless it explicitly excludes them (Documentation Stratification).

Before committing, inspect `git diff --check` and the changed-file list against task scope. If you are making the commit, check the Git identity before committing and [check the resulting commits](#check-commit-attribution) before reporting. Record exact commands and results using [report-format.md](report-format.md).

## Check commit attribution

Run these in the assigned checkout. Replace `<base>` with the commit `HEAD` pointed to when your run started, before your first commit.

```text
git config user.email
git rev-parse --verify --end-of-options '<base>^{commit}'
git --no-pager log --no-notes --no-show-signature --format='%h %ae%n%(trailers:key=Co-Authored-By,unfold=true)%n%B' '<base>..HEAD' --
```

Stop if the email is missing or blank, the base is unknown, or a command fails. For every commit, compare the author address on its first line with the configured address. The next field, read by Git's trailer parser, must be empty. In the message, look for any line starting with `Generated with`, ignoring case, leading whitespace and an optional 🤖 prefix. Report findings to the overseer before handing off the commits.
