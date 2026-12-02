# Task loop

Use the terms and work sizes in [the overseer skill](../SKILL.md#terms-and-work-size).
Keep each dispatched worker owned through its report, review and owner update under [pending results](pending-results.md). For planned work, move the task to `active` at dispatch, `waiting` with `waitingOn` for a blocker, back to `active` on resume, and `done` after acceptance. Follow the milestone's task order and dependencies when selecting parallel lanes. Route a task cut via its milestone's [scope record and backlog extraction](roadmap.md#pick-up-and-extract-scope), then mark the task `dropped` with the reason. Keep its number through milestone close.

1. Read the task from the plan and its spec. For a small request, follow [Side work](roadmap.md#side-work) from its scoped brief through closure after delivery. Dispatch inside the assigned repository worktree. Put the available spec and plan, rules file, base commit, file scope, report path, checks, commit message, and stop points into [prompts/task.md](prompts/task.md). So the result is easy to find and its docs stay true, place each new file beside its peers and include every doc that describes the changed behavior in the file scope (Repository Topology, Documentation Stratification). Fill `{DOCS}` with those paths or “none, because …” and include any doc updates in the same commit. For an ad hoc brief, omit absent plan/spec inputs from the prompt. Keep every task input inside that worktree; copy ignored inputs into its `.legion/temp/` before dispatch if needed, and pass the local absolute paths. Use `legion-member` for the worker contract; do not duplicate it in the prompt.
2. Work through the [dispatch checklist](#dispatch-checklist) before each dispatch and resume, and read the repository workflow. Owner preferences always win; save newly stated preferences using the [shared memory rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules). Without preferences, follow [default routing](#default-routing). Check the legion consent below before launching. If no legion account is usable, follow [milestone-flow.md](milestone-flow.md#execution-choice) for a milestone. For ad hoc work, use the [overseer's in-session fallback](../SKILL.md#identity-and-hard-rules) if possible; otherwise record the blocked next action and tell the owner.
3. Create task prompt/report/log paths under the assigned worktree's `.legion/temp/`. Write a handoff row (with the routing line) and next action to disk **before** the tool skill launches the process, and add the member's session id to that row as soon as `legion run` reports it ([legion run and updates](#legion-run-and-updates)). Use `skills/legion-<agent.tool>/SKILL.md` and its run reference (stop if the tool skill is missing) with `LEGION_ROLE=member` and `LEGION_TASK=<prompt path>` on that process only. Set the process working directory to the assigned worktree and inherit the owner's environment. Legion runs without a sandbox; dispatch only the plan task or scoped ad hoc brief, inside that worktree. Long work runs in the background; wait for completion, do not poll logs. A simulation describes the proposed run without executing it; show commands only when requested or when the owner must run them themselves.
4. Read the report (if `<report>` is missing, the fallback its run recipe names: `<report>.stdout.md`, or `<report>.last.md` for Codex) and inspect status, commit message, changed-file list, and the risky change against the task scope, applying the "Repository layout" and "Documentation" checks in [reviews.md](reviews.md#ad-hoc-and-task-reviews). Check tests, script results, open questions, encoding, and user rulings. Fixed before/after gates come from `workflow.md` and `scripts/index.md`. Never run a missing or unindexed gate.
5. If a real defect remains, add the scoped fix to the plan or ad hoc brief before dispatch. A scope or API question goes to the owner. If a worker reports a missing or wrong-version tool, stop dispatching the blocked task and ask the owner how to proceed; do not tell legion to download or install it. If an account ran out mid-task, save a patch and fresh-run on another routed account; resume only on the original account and folder. Do not amend or force-push. Record the result, clear the row, and write the next handoff state before the next task; commit it with the task's stage.

Legion writes its report; overseer alone writes handoff. Delivery follows `workflow.md` and owner rulings. Do not merge to main for `merge-request` delivery.

Before dispatch in a worktree, prepare its configuration and scripts using [lanes.md](lanes.md), including the Private copies. In Private mode, all worktrees share `.git/info/exclude`. The `.legion/` entry keeps each worktree's prompts, reports, and logs out of code Git. Commit state through the owning Git repository in [takeover.md](takeover.md).

Immediately before starting the member, use the [lease check](takeover.md#lease-checks).

## Dispatch checklist

This is the first item of every dispatch, resume and review round. The question it answers: does this run use the right account and model, as the owner's notes and the limits say?

1. Read `legion limits` (free; it sends nothing). The table shows percent left; read the column header to know which window a number is. The Running column counts live members. Ping only when the owner asks, or when a run failed without a clear quota error. A clear quota error from the account establishes exhaustion. Tell the owner and route the work to another allowed account.
2. Read the [owner notes](../../legion-personalisation/references/fields.md) and the Guardian's profile again ([the rule](../SKILL.md#reread-notes)). Notes win for the roles and models they name.
3. Choose the account and model that will actually launch using the [model tiers](#model-tiers). For research and design, apply the routing rule there before any launch.
4. Write one routing line with the task, tier, account, model, and the notes line followed. Put it in the handoff row and at the top of the dispatch message. A run without a routing line is not dispatched.

## Model tiers

Use the cheapest tier whose capability covers the task. Step up after a failure. A tier means the same capability on every provider.

- **Light** follows exact written steps with little judgement. Examples include named fixes, doc edits, mechanical moves, digests, and judging against a fixed form.
- **Fast** handles small, self-contained work that calls for judgement in one place.
- **Working** builds across files, writes tests, and debugs to a spec.
- **Strong** holds the whole system in view for research, design, planning, reviews, and unclear failures.
- **Frontier** tackles the hardest open problems, only on the owner's word.

Run the milestone Judge on another provider than the work it judges. Keep model names in owner notes and the knowledge hub. Do not discover models or offer model lists for subscription accounts. Pass the full versioned name when selecting a model. Omit the flag when notes name none and the account default fits.

Research and design use the strong tier the owner allowed so the scope and design reflect the whole system. Launch with the account and model selected in the routing line. If the owner's named research model is unavailable, say so before spending on a substitute. Use an account default only when it fits the allowed tier and the owner's model choice.

Before the first strong-tier choice, read notes and the current conversation for an answer. If none exists, ask once: “Stronger models can cost more. May I use them for reviews, design and planning?” Wait for the answer. Save a free-form line in owner notes, such as “Strong models are allowed for reviews and design.” Save a refusal too, such as “Use each agent's default model; do not choose stronger models.” On refusal, pass no model flag. Never ask again while notes hold an answer; only a later owner change replaces it.

Tell the owner once: “The overseer works best when you start its session on a stronger model; it cannot switch its own model.” Record that this was said in owner notes so later sessions do not repeat it.

## Foundry runs

For a Foundry agent, resolve a requested tier word against separate tokens in discovered deployment names or models and pass the matching deployment name, newest numeric version first; use the token and version rules in [Foundry model mapping](../../legion-personalisation/references/foundry-models.md). If the word has no match or the newest versions tie, ask the owner about that choice only.

## Run command

`<home>` is the folder that contains `.legion`. Use the overseer's `LEGION_HOME` when set and your user folder otherwise. Never pass the `.legion` folder itself.

`<command>` in a tool's run recipe is `legion --home <home> run --account <id> --`. Use the uv tool on PATH and always pass `--home` because another home can hold an account with the same id. Legion starts the account's program with its own config folder and forwards every word after `--`.

## legion run and updates

Each `legion run` wrapper registers itself while its program runs. An update or full uninstall stops registered processes in the current legion home, with the initiating process and its ancestors exempt. A stopped wrapper ends the account's process tree by pid and prints `legion: stopped for an update` in its stderr message. When Codex reports a session id, `legion run` repeats it as `legion: session id <id>` on stderr when the run ends. Keep the task's stderr in its log and record the Codex id in the handoff row. At [takeover](takeover.md#takeover-and-handoff), resume a stopped Codex member with a recorded id on the same account and worktree. Rerun Claude and Copilot members, and Codex members without a recorded id, from the handoff's task file.

## Default routing

Owner notes win for the roles they name. Choose among allowed accounts by task tier, capacity and cost, and say which one. For task and ad hoc reviews, the reviewer is never the author and preferably uses another provider. If no other-provider account is usable, a distinct account of the same provider reviews and you tell the owner plainly that the review is not provider-independent; ask the owner only when no distinct account can review at all.

## First legion dispatch

Read notes and the current conversation for the owner's legion access answer. If an explicit answer exists, follow it and record it in notes if missing. Never ask again. If no answer exists, explain and ask before the first dispatch:

“Legion members run without a sandbox and with your full user rights so they can edit, run checks, and commit using your installed tools. Sandboxes can hide those tools. Workers must stay in their assigned repository or worktree, never push or touch other folders, and never download or install tools. If a tool is missing or the wrong version, they stop and report it. These are instructions, not an enforced access boundary. Do you allow legion work?”

Wait for the answer. Record approval or refusal as a plain sentence in owner notes, then re-read them. Reuse an explicit answer already given in the conversation. A refusal leaves legion unused; follow the execution fallback above. Only an explicit later change from the owner replaces the recorded answer. Add no JSON setting.
