# Milestone state machine

Use the terms in [the overseer skill](../SKILL.md#terms-and-work-size) and the [model tiers](task-loop.md#model-tiers) to route the closing stages. Use `State` in the handoff for the current stage; write each transition to disk at once and commit it with its stage. Save state and close-out history in the owning Git repository using [takeover.md](takeover.md). For a fixed repo step, resolve its script name from the gates named in `workflow.md` and `scripts/index.md`; create/index a missing fixed script before invoking it. Plans and specs live at the paths recorded in `workflow.md`. Give those paths to installed method skills in place of their defaults.

When the owner starts a goal milestone, check the active-milestone rule in [roadmap.md](roadmap.md), set its status to `active`, and commit it with the stage.

The full milestone finalisation method comes with the [legion knowledge baseline](../../legion-knowledge/references/baseline.md). The closing prompts carry the method sections each run needs.

| State | Enter when | Action and exit condition |
| --- | --- | --- |
| Research | Owner starts or selects a milestone | Launch research through the [dispatch checklist](task-loop.md#dispatch-checklist) using the [research and design routing rule](task-loop.md#model-tiers). Read the roadmap and existing specs when present, code, and reuse evidence. Consult `legion-knowledge`. Exit with a research note, scope, task split, and questions. |
| Design questions | Research exposes owner choices | Ask the owner; record numbered user rulings. Exit when no design question remains. |
| Spec | Research and design questions settled | Draft through the [research and design routing rule](task-loop.md#model-tiers), using the installed brainstorming method when present. Write the local spec at the path in `workflow.md` from research and owner rulings. Record the [correction trace](#correction-trace). Exit only after the owner approves the spec. |
| Plan draft | Owner approved the spec | Use the installed planning method when present and [prompts/plan-skeleton.md](prompts/plan-skeleton.md); include contracts, tests, commit messages, review focus. Use the plan path in `workflow.md` (local, never committed). Answer the method's execution choice with legion through [task-loop.md](task-loop.md), or offer the fallback below when no legion account is usable. Exit with the plan saved. |
| Plan dry-run | Plan saved | One independent dry-run via the [frozen review route](reviews.md#frozen-review-route) with [prompts/dry-run.md](prompts/dry-run.md). Exit with a verified report. |
| Rulings | Dry-run report exists | Decide bookkeeping; bring design changes to owner. Rewrite and review plan. Exit with the rulings written into the local plan. |
| Tasks | Plan ready | Run [task-loop.md](task-loop.md), or the owner's chosen fallback below. Exit when all task results, reviews, and required task gates are recorded. |
| Milestone gate | Tasks complete | Run indexed milestone scripts once from base. Exit with read results. |
| Gate fixes | Gate fails | Scope a fix using installed debugging/TDD methods; rerun affected gates. Exit when clean. |
| Performance check | Gate clean | Compare named paired runs for time and allocation when the repo has a budget; profile suspicious results. Exit within budget or with explained gap sent to owner. |
| Playground | Gate clean | When the repository's scripts index lists a playground, run it at this stop point with [playground.md](playground.md). Otherwise skip. Exit with the faults found turned into deterministic tests. |
| Rethink | Gate and playground clean | One run via the [frozen review route](reviews.md#frozen-review-route) with [prompts/rethink.md](prompts/rethink.md): Inquisition, then Synthesis. Decisions that change product scope or contracts go to the owner. Exit with decisions recorded. |
| Simplify | Rethink decisions settled | One run with [prompts/simplify.md](prompts/simplify.md): apply the Synthesis decisions, then Purification. Exit with cheap checks green and the changes committed. |
| Judge | Simplify done | One fresh-context run via the [frozen review route](reviews.md#frozen-review-route) with [prompts/judge.md](prompts/judge.md). This is the only end review. Record the Judge's [correction trace](#correction-trace) and acceptance decision. Send each finding back to its owning stage and repeat only the affected checks. |
| Close-out | Tasks, gates and the Judge complete | Archive milestone evidence in `state/history/`. For a goal milestone, set its roadmap status to `done` and link that history. Propose roadmap changes learned during the milestone; wait for the owner's yes before changing its structure. Standalone milestones skip roadmap edits. Consult/file `legion-knowledge`, clean temp after needed reports are archived, and commit handoff and roadmap edits with the stage. Exit when milestone is closed. |

## Correction trace

Keep the reason for each owner correction available across handoffs and account changes. At spec approval, record each applicable correction in the shared milestone handoff with its original incident evidence, the rule or behavior the spec commits to ship, and how the Judge can check it. Give the Judge that record. Before close-out, add the Judge's evidence linking each incident to the actual shipped rule or behavior, with any unresolved gap, and archive the trace with milestone history.

## Execution choice

Legion runs plan tasks. Check owner routing, exclusions, paid-use approval, and the dispatch checklist in [task-loop.md](task-loop.md) before deciding no legion account is usable. If none is usable, tell the owner and offer the installed planning method's own execution. Proceed with that method only if the owner chooses it. Keep the milestone's gates, closing stages (Rethink, Simplify, Judge), and close-out. If the owner declines, or no method execution is available, record the pause and exact next action in the handoff and wait. This also applies when legion becomes unavailable during task execution.

Open an investigation with [prompts/investigation.md](prompts/investigation.md) for intermittent failures; do not mark them green by rerunning alone. Report close-out only after every task and gate passed.
