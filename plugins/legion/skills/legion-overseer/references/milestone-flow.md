# Milestone state machine

Use the terms in [the overseer skill](../SKILL.md#terms-and-work-size) and the [model tiers](task-loop.md#model-tiers) to route the closing stages. Use `State` in the handoff for the current stage; write each transition to disk at once and commit it with its stage. Save state and close-out history in the owning Git repository using [takeover.md](takeover.md). For a fixed repo step, resolve its script name from the gates named in `workflow.md` and `scripts/index.md`; create/index a missing fixed script before invoking it. Plans and specs live at the paths recorded in `workflow.md`. Give those paths to installed method skills in place of their defaults.

When the owner starts a goal milestone, check the active-milestone rule in [roadmap.md](roadmap.md), set its status to `active`, and commit it with the stage.

| State | Enter when | Action and exit condition |
| --- | --- | --- |
| Research | Owner starts or selects a milestone | Read the goal's roadmap when present, existing specs when present, code, and reuse evidence; consult `legion-knowledge`. Apply the work-size suggestion in the overseer skill; the owner decides. Exit with a research note, scope, task split, and questions. |
| Design questions | Research exposes owner choices | Ask the owner; record numbered user rulings. Exit when no design question remains. |
| Spec | Research and design questions settled | Use the installed brainstorming method to write the milestone spec at the spec path in `workflow.md`. Without that method, write a short spec from research and owner rulings. Keep it local. Exit only after the owner approves the spec. |
| Plan draft | Owner approved the spec | Use the installed planning method when present and [prompts/plan-skeleton.md](prompts/plan-skeleton.md); include contracts, tests, commit messages, review focus. Use the plan path in `workflow.md` (local, never committed). Answer the method's execution choice with legion through [task-loop.md](task-loop.md), or offer the fallback below when no legion account is usable. Exit with the plan saved. |
| Plan dry-run | Plan saved | One independent read-only dry-run with [prompts/dry-run.md](prompts/dry-run.md). Exit with report. |
| Rulings | Dry-run report exists | Decide bookkeeping; bring design changes to owner. Rewrite and review plan. Exit with the rulings written into the local plan. |
| Tasks | Plan ready | Run [task-loop.md](task-loop.md), or the owner's chosen fallback below. Exit when all task results, reviews, and required task gates are recorded. |
| Milestone gate | Tasks complete | Run indexed milestone scripts once from base. Exit with read results. |
| Gate fixes | Gate fails | Scope a fix using installed debugging/TDD methods; rerun affected gates. Exit when clean. |
| Performance check | Gate clean | Compare named paired runs for time and allocation when the repo has a budget; profile suspicious results. Exit within budget or with explained gap sent to owner. |
| Playground | Gate clean | When the repository's scripts index lists a playground, run it at this stop point with [playground.md](playground.md). Otherwise skip. Exit with the faults found turned into deterministic tests. |
| Rethink | Gate and playground clean | One read-only run with [prompts/rethink.md](prompts/rethink.md): Inquisition, then Synthesis, from [finalisation.md](finalisation.md). Decisions that change product scope or contracts go to the owner. Exit with decisions recorded. |
| Simplify | Rethink decisions settled | One run with [prompts/simplify.md](prompts/simplify.md): apply the Synthesis decisions, then Purification. Exit with cheap checks green and the changes committed. |
| Judge | Simplify done | One fresh-context run with [prompts/judge.md](prompts/judge.md) on a frozen commit; it is the only end review. A finding goes back to the stage that owns it; repeat only the affected checks. Exit with an acceptance decision. |
| Close-out | Tasks, gates and the Judge complete | Archive milestone evidence in `state/history/`. For a goal milestone, set its roadmap status to `done` and link that history. Propose roadmap changes learned during the milestone; wait for the owner's yes before changing its structure. Standalone milestones skip roadmap edits. Consult/file `legion-knowledge`, clean temp after needed reports are archived, and commit handoff and roadmap edits with the stage. Exit when milestone is closed. |

## Execution choice

Legion runs plan tasks. Check owner routing, exclusions, paid-use approval, and the dispatch checklist in [task-loop.md](task-loop.md) before deciding no legion account is usable. If none is usable, tell the owner and offer the installed planning method's own execution. Proceed with that method only if the owner chooses it. Keep the milestone's gates, closing stages (Rethink, Simplify, Judge), and close-out. If the owner declines, or no method execution is available, record the pause and exact next action in the handoff and wait. This also applies when legion becomes unavailable during task execution.

Open an investigation with [prompts/investigation.md](prompts/investigation.md) for intermittent failures; do not mark them green by rerunning alone. Report close-out only after every task and gate passed.
