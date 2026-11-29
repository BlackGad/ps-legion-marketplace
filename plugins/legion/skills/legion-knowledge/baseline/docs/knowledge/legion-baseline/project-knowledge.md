# Legion baseline

## Purpose, audience, and current state

These public lessons are for owners and overseers who use legion to plan, assign, and review work. Read them when deciding how to run a task or check its result. Follow the owner's instructions within their stated scope.

## How the work fits together

The overseer assigns work and checks results. A member works in its assigned worktree, commits locally, and reports what happened. Assign independent tasks to separate lanes with clear file ownership. Sequence tasks that share files or depend on earlier results. Share the test worker budget when lanes run large suites. [lb-split-work]

Judge scheduling choices by whether they save the owner's time. Wait in the background and prepare the next task while members work. Batch reviews of combined changes, prepare questions ahead, and group small fixes. Run quick checks on each task and save expensive checks for planned stop points on a ready group of changes. Reuse approved reviews. [lb-save-owner-time]

## Decisions and alternatives

Use the owner's notes and current account capacity to choose an eligible account. Check when capacity was last observed. Pick a model tier for the capability the work needs and record the task, tier, account, model choice, and owner preference in the routing line. [lb-route-work]

Start with the standard library or an existing helper for platform details. When new code is needed, explain the missing behavior and test it at the boundary. [lb-reuse-platform-code]

Choose the simplest solution that meets the requirements. Make the code easy to follow with clear names, plain control flow, explicit behavior, and clear ownership. Remove duplication, simplify or delete code where possible, and justify any new abstraction. Keep the change in scope and preserve correctness and meaningful coverage. [lb-keep-it-simple]

## Facts and evidence

In Codex CLI, an enabled plugin can still have an untrusted hook. A change to a hook or its script can require trust again. Include any action the owner needs to take in the result, point them to `/hooks` in the affected account, and check the next startup if it depends on the hook. [lb-check-hook-trust]

## Requirements and limits

A member commits with the repository's effective Git identity and omits agent attribution. The overseer checks the commits and their expected base before pushing. [lb-use-repo-identity]

Use the tool's member run guide. Start in the assigned worktree and keep the task files there. Claude Code's strict MCP configuration keeps the overseer's channels out of the member run. Copilot CLI's member prompt points to a file inside the checkout. [lb-set-up-member-runs]

When writing or shortening a rule or brief, keep why the work matters, the question it answers, what must be kept, and what done looks like. Keep hard boundaries explicit. [lb-keep-task-intent]

## Workflows

Run required task checks as changes land. Batch independent review and broader checks on the combined work at the planned decision point. Investigate intermittent failures and rerun the checks affected by the fix. [lb-size-checks]

Review a fixed commit. Ask one independent reviewer to show what fails, when it fails, and what could fix it. Check the changed lines, fixes, and open acceptance issues on follow-up. Follow required CI for the current head commit through to completion. Investigate failures and watch the replacement run. [lb-review-changes] [lb-check-current-ci]

Test visible output and files with fakes at the tool boundary, using temporary configuration homes. Use isolated real-tool checks where supported and turn reproducible faults into focused tests. For upgrades, install legion in an isolated setup, run the supported update path with `legion update`, and check the result, installed versions, and existing settings and registrations. [lb-test-tool-boundaries] [lb-test-upgrades]

At milestone close, use the [full Milestone finalisation method](#milestone-finalisation-method). The Rethink, Simplify, and Judge prompts carry the sections each run needs. Use `git diff --stat` to track production lines, test lines, and modules alongside correctness, readability, and meaningful coverage. [lb-finish-milestone]

Use [Repository Topology](#repository-topology) when planning, making, or reviewing a repository change. It guides where files live and how to handle them as the repository changes. [lb-repository-topology]

## Risks and recovery

Keep completed steps intact when an operation is interrupted. Test how an incomplete operation recovers and how a completed one behaves when repeated. [lb-retry-safely]

If a watch ends early or a member may need help, check whether the process is live and read its output before intervening. Resume by the recorded session ID in the original account and worktree when supported. If an account limit requires a switch, hand an allowed account the task, saved changes, and remaining checks in a fresh run. [lb-recover-member] [lb-resume-member]

Use responsive waits when channels are connected. Blocking terminal dialogs leave incoming channel messages unanswered. Send one question at a time in the console and on connected channels, accept the answer where it arrives, and confirm it on the other channels. Escape Telegram messages for the selected format and pass it explicitly on every send. [lb-keep-owner-reachable] [lb-format-replies]

## Terms

A **lane** is an independent stream of work in its own worktree. A **gate** is a check the repository requires at a given stage. The **Judge** is the independent reviewer at milestone close.

## Gaps

Exact checks, capacity limits, and supported update paths depend on the repository and current tool versions. Use the repository's current guidance for those details.

## Next actions

Where a lesson applies, follow its public evidence link for the current procedure. If work changes the lesson, update the public source and its evidence before refreshing this checkpoint.

## Scope, trust, and refresh

The source ledger links every lesson and method to its public source in the legion repository. The checkpoint is shared guidance. Use the evidence revision and source hashes to check provenance. Refresh from reviewed public sources, preserve their IDs, and seal and verify the new bundle.

# Method index

- Milestone finalisation applies when complete milestone work is ready for system-wide review, simplification, and final judgment. Source `milestone-finalisation.md`.
- Repository Topology applies to repository tasks involving file placement, structure, configuration, development tooling, ownership, lifecycle, or navigation. Source `repository-topology.md`.

# Milestone finalisation method

## Motivation

During milestone implementation, features are developed incrementally. Each feature is designed based on its immediate requirements, existing implementation, and the system knowledge available at that moment.

Although individual implementations may be reasonable in isolation, their combination does not necessarily produce a coherent, simple, or maintainable system.

This problem is particularly significant in AI-assisted development, where agents tend to optimize locally, preserve historical decisions, introduce independent abstractions, and accumulate code faster than humans can comprehend it.

To address this, every milestone should conclude with a dedicated system-wide finalization process:

**Implementation -> Inquisition -> Synthesis -> Purification -> Judgment**

The objective is to increase system capabilities without introducing proportional growth in architectural complexity, implementation surface, or human cognitive load.

## Governing Principles

The primary engineering quality criteria are:

- **KISS (Keep It Simple, Stupid):** Prefer the simplest solution that satisfies actual system requirements.
- **Human Readability:** Optimize architecture and implementation for human comprehension rather than machine generation, syntactic compactness, or theoretical elegance.

All transformations must preserve correctness, intended functionality, contractual guarantees, and approved requirements.

Additional principles:

- Codebase reduction is a strong positive indicator, but not an absolute objective.
- Prefer fewer concepts, abstractions, components, dependencies, and mechanisms.
- Prefer explicit behavior over implicit mechanisms and hidden conventions.
- Minimize the amount of context a developer must acquire to understand a particular behavior.
- Avoid speculative abstractions, premature generalization, and unnecessary extensibility.
- Architectural patterns are instruments for solving problems, not objectives themselves.
- Complexity must be justified by actual requirements.
- Existing implementation decisions must not be considered permanent constraints.
- Do not transfer complexity elsewhere merely to reduce code size.
- Do not sacrifice readability, correctness, or meaningful test coverage to achieve reduction.

When multiple solutions satisfy the same requirements, prefer the one that is easier for a human to understand, requires fewer concepts, and maintains less code.

## 1. Inquisition

**Objective:** Challenge the necessity of existing requirements, assumptions, architectural decisions, and implementation mechanisms before attempting to improve them.

Inquisition is a system-wide investigation conducted with the complete knowledge accumulated during milestone implementation.

### Responsibilities

- Understand the resulting system, its behavior, responsibilities, and constraints.
- Identify behavioral invariants and contractual guarantees that must be preserved.
- Establish behavioral or performance baselines where necessary.
- Reevaluate assumptions and decisions made during incremental development.
- Identify speculative requirements, unnecessary flexibility, and premature generalization.
- Challenge the necessity of existing components, abstractions, mechanisms, and dependencies.
- Identify artificial problems introduced by previous implementation decisions.
- Distinguish inherent domain complexity from accidental technical complexity.
- Identify problems that can be eliminated rather than solved.
- Question whether requirements can be satisfied through fundamentally simpler approaches.

### Operational Constraints

- Inquisition is primarily an analytical, read-only stage.
- Existing decisions must be challenged but not rejected without evidence.
- Valid requirements must not be silently removed or weakened.
- Changes to product scope or behavioral contracts require explicit approval.
- Findings must be actionable and proportionate to their expected value.
- Avoid producing unnecessary analysis artifacts or extensive reports.

### Expected Outcome

A validated understanding of what the system actually needs, what must be preserved, and which assumptions, mechanisms, or problems can be eliminated.

**Fundamental question: Should it exist?**

## 2. Synthesis

**Objective:** Transform independently developed features into a coherent, intentional, simple, and human-readable system architecture.

Once milestone functionality is complete and its necessity has been examined, the architecture must be reconsidered holistically rather than through the historical sequence of feature implementation.

### Responsibilities

- Review the complete architecture rather than individual features in isolation.
- Identify recurring concepts, implicit abstractions, fragmented processes, and duplicated responsibilities.
- Reconsider component boundaries, responsibilities, state ownership, and interactions.
- Encapsulate cohesive entities, processes, state, and lifecycle management.
- Simplify control flow, data flow, communication, and dependency relationships.
- Merge, split, reorganize, replace, or eliminate components where justified.
- Identify opportunities to replace fragmented implementations with cohesive domain-oriented structures.
- Evaluate architectural and design patterns where they address actual system complexity.

Potential patterns may include the Actor Model, Event Sourcing, state machines, pipelines, or other approaches. These are examples, not prescribed solutions.

### Operational Constraints

- Apply KISS and human readability as the primary architectural quality criteria.
- Architectural sophistication must never be pursued for its own sake.
- Every new abstraction, pattern, component, or dependency must justify its existence.
- Prefer eliminating complexity over managing it through additional mechanisms.
- Preserve approved requirements, behavioral guarantees, and functional coverage.
- Significant architectural transformations must have clear rationale and demonstrable benefits.
- Architectural review does not imply that architectural changes are mandatory.

### Expected Outcome

A coherent architecture that appears intentionally designed as a complete system rather than assembled incrementally from independent features.

The resulting system should require fewer concepts, less contextual knowledge, and less cognitive effort to understand and maintain.

**Fundamental question: What is the simplest coherent way for it to exist?**

## 3. Purification

**Objective:** Eliminate unnecessary implementation complexity, obsolete artifacts, and historical baggage while restoring consistency across the entire project.

Purification is primarily a subtractive process conducted after architectural synthesis.

### Responsibilities

- Remove dead, obsolete, redundant, and unreachable code.
- Eliminate superseded implementations, temporary solutions, and unnecessary compatibility layers.
- Remove unjustified abstractions, dependencies, configurations, and infrastructure.
- Reduce duplication, fragmentation, indirection, and accidental complexity.
- Simplify unnecessarily complicated implementations.
- Improve naming, explicitness, consistency, and human readability.
- Remove obsolete or redundant tests while preserving meaningful behavioral coverage.
- Remove stale comments, TODOs, references, and historical artifacts.
- Resynchronize documentation, specifications, diagrams, development instructions, agent guidance, and relevant knowledge artifacts.
- Resolve inconsistencies between approved requirements, architecture, implementation, and documentation.
- Extract genuinely reusable engineering knowledge from milestone implementation where appropriate.
- Remove obsolete or redundant development instructions rather than continuously accumulating new ones.

### Operational Constraints

- Codebase reduction is a strong positive indicator.
- Reduction must be evaluated across the entire system, not individual components.
- Do not achieve reduction through code compression, hidden complexity, weakened correctness, or reduced behavioral coverage.
- Documentation must accurately represent the system and its approved intent.
- Implementation defects must not be legitimized by modifying documentation to match incorrect behavior.
- Prefer deletion and simplification over additional mechanisms.
- Every remaining artifact should have a clear and justified purpose.

### Expected Outcome

A lean, consistent, human-readable, and self-describing codebase with minimal unnecessary implementation surface and historical baggage.

All relevant project artifacts accurately represent the resulting system.

**Fundamental question: What can be removed or simplified without losing value?**

## 4. Judgment

**Objective:** Independently evaluate the resulting system and determine whether the milestone satisfies its functional and engineering quality criteria.

Judgment is an independent acceptance assessment, not another implementation or refactoring stage.

### Responsibilities

- Verify milestone requirements and intended functionality.
- Verify preservation of behavioral invariants and contractual guarantees.
- Identify regressions introduced during Synthesis or Purification.
- Evaluate architectural coherence and separation of responsibilities.
- Evaluate compliance with KISS and human readability.
- Identify remaining unjustified complexity, abstractions, and dependencies.
- Evaluate relevant concurrency, lifecycle, resource management, security, and failure-handling concerns.
- Verify consistency between implementation, tests, documentation, specifications, and instructions.
- Assess whether the transformations produced genuine engineering improvements.
- Determine whether the milestone is ready for acceptance.

### Operational Constraints

- Judgment should preferably be performed by an independent agent with fresh context.
- The evaluating agent should not inherit the reasoning or assumptions of the agents responsible for transformation without independently examining them.
- Judgment is a read-only assessment; running tests and analysis tools is permitted.
- Findings must be evidence-based, actionable, and proportionate to their significance.
- Subjective architectural preferences must not be presented as defects.
- Avoid speculative findings and unnecessary defensive programming.
- Discovered issues must be returned to the appropriate preceding stage for resolution.
- Repeat only affected validation activities after corrections unless the changes invalidate the wider assessment.
- Do not introduce endless review cycles over insignificant improvements.

### Expected Outcome

An independent, evidence-based acceptance decision identifying whether the milestone is complete or whether material issues require further work.

**Fundamental question: Is the resulting system worthy of acceptance?**

## Separation of Responsibilities

| Stage | Primary concern | Responsibility | Nature |
|---|---|---|---|
| Implementation | Functionality | Deliver required capabilities. | Constructive |
| Inquisition | Necessity | Eliminate unnecessary problems and challenge assumptions. | Analytical |
| Synthesis | Architecture | Establish the simplest coherent system structure. | Transformative |
| Purification | Simplicity | Reduce complexity and synchronize artifacts. | Subtractive |
| Judgment | Confidence | Independently assess and accept the result. | Evaluative |

The separation is intentional:

- Inquisition eliminates unnecessary problems.
- Synthesis simplifies solutions to necessary problems.
- Purification eliminates unnecessary implementation.
- Judgment establishes confidence in what remains.

## Evaluation Criteria

The following indicators should guide evaluation of milestone transformations:

| Indicator | Desired direction |
|---|---|
| Functional capabilities | Fulfill milestone requirements |
| Correctness | Preserve or improve |
| Human readability | Increase |
| Cognitive load | Decrease |
| Conceptual complexity | Decrease |
| Production code size | Decrease where possible |
| Number of architectural concepts | Decrease or remain justified |
| Number of abstractions | Decrease or remain justified |
| Layers of indirection | Decrease |
| Dependency count | Decrease or remain justified |
| Duplicated responsibilities | Decrease |
| Implicit behavior | Decrease |
| Meaningful behavioral coverage | Preserve or increase |
| Documentation accuracy | Increase |
| Architectural coherence | Increase |

These are evaluation indicators, not mandatory numerical targets. They must be interpreted in the context of actual system requirements.

## Methodology KISS

The methodology itself must comply with KISS.

- Every stage is mandatory in evaluation, but optional in transformation.
- A stage may successfully conclude that no changes are necessary.
- Execution depth must be proportional to milestone size, complexity, and risk.
- Avoid duplicated investigations and unnecessary context consumption.
- Reuse verified findings and existing project artifacts between stages.
- Avoid mandatory reports, documents, metrics, or other artifacts that do not provide practical value.
- Do not establish separate stages for activities that can naturally be incorporated into existing stages.
- Agents must never introduce changes merely to demonstrate that a stage has been executed.
- Stop when acceptance criteria are satisfied. Do not pursue theoretical perfection.

## Fundamental Philosophy

Incremental implementation reveals the actual domain, its boundaries, and its complexity. Periodic milestone finalization uses this accumulated knowledge to deliberately reshape the system.

The objective is not to maximize code production, architectural sophistication, abstraction reuse, or automation.

The objective is to maximize useful system capabilities per unit of human cognitive load.

**Make it work. Question its necessity. Reimagine its structure. Remove its excess. Judge its quality.**

# Repository Topology

## Intent

The repository is the face of development and the primary interface through which humans and AI agents interact with the project.

Its structure must be intentional, predictable, consistent, and self-explanatory.

A developer should intuitively know where to find an existing artifact, where to modify a particular concern, and where to place something new.

Repository Topology establishes continuous operational rules for working with repositories. These rules apply to every repository-related task, regardless of its purpose, scope, or development stage.

## Governing Principles

- **KISS:** Minimize organizational complexity and unnecessary indirection.
- **DRY:** Avoid duplication of configuration, automation, and development mechanisms.
- **Discoverability:** Make artifact locations intuitive and predictable.
- **Consistency:** Similar responsibilities must follow similar organizational conventions.
- **Human Readability:** Repository structure must communicate its intent.
- **Single Source of Truth:** Shared configuration and development mechanisms must have identifiable authoritative sources.
- **Locality:** Keep related artifacts reasonably close to their owners.

## 1. Structural Organization

Every repository artifact must have a natural and justified location according to its responsibility.

- Organize source code, tests, documentation, scripts, configuration, tools, and infrastructure into recognizable locations.
- Maintain clear responsibility boundaries between directories.
- Follow established repository and ecosystem conventions.
- Use meaningful file and directory names.
- Maintain consistent structures across comparable components.
- Avoid unnecessary directory nesting.
- Avoid fragmentation of related artifacts.
- Avoid generic dumping-ground directories.
- Do not create directories for hypothetical future needs.

When introducing a new artifact, determine its appropriate location based on its responsibility rather than convenience at the moment of creation.

If no appropriate location exists, establish one consistent with the overall repository structure.

## 2. Repository Root

The repository root represents the project as a whole. It must not become a general-purpose storage location.

Root-level artifacts must be justified by at least one of the following:

- Repository-wide responsibility.
- Primary development entry point.
- Ecosystem or tooling requirement.
- Repository-wide configuration or behavior.

Supporting scripts, documentation, temporary artifacts, and component-specific files should reside in their respective locations.

Do not introduce custom tooling, wrappers, or symlinks merely to achieve a visually cleaner root.

Root cleanliness is a consequence of good organization, not an objective in isolation.

## 3. Configuration Management

Configuration must be treated as a coherent system rather than a collection of independently maintained files.

When introducing or modifying configuration:

- Investigate existing configuration before creating new files or declarations.
- Reuse existing configuration mechanisms wherever appropriate.
- Define shared values, versions, and defaults once wherever reasonably possible.
- Prefer native configuration inheritance and composition.
- Keep overrides explicit, minimal, and discoverable.
- Avoid independently maintaining equivalent configuration.
- Isolate genuine environment-specific and component-specific differences.
- Respect tooling requirements and conventional file locations.
- Avoid unnecessary configuration layers and custom configuration frameworks.
- Never commit secrets or sensitive local configuration.

Do not artificially couple independent configuration values merely because they happen to be equal.

A single conceptual configuration change should require a single authoritative modification wherever reasonably possible.

## 4. Scripts and Development Automation

Development operations must have predictable locations and canonical implementations.

When introducing or modifying automation:

- Investigate existing scripts, commands, and development mechanisms before creating new ones.
- Extend or reuse existing mechanisms where appropriate.
- Use the established location for development commands and tools. Create a dedicated location only when an actual need justifies it, such as making them easier to find.
- Consolidate duplicated automation logic.
- Avoid independently implementing equivalent procedures across scripts, CI workflows, and agent integrations.
- Prefer conventional ecosystem tooling over custom implementations.
- Provide discoverable entry points for common development operations.
- Avoid unnecessary wrappers and execution indirection.
- Keep automation human-readable and proportionate to its responsibilities.

Humans, CI systems, and AI agents should execute the same canonical development procedures wherever practical.

## 5. Locality and Ownership

Every artifact must have an identifiable responsibility and owner.

- Repository-wide concerns belong in shared locations.
- Component-specific concerns belong near their owning components where appropriate.
- Artifacts that evolve together should remain reasonably close to one another.
- Centralize genuinely shared concerns.
- Avoid scattering a single responsibility across unrelated locations.
- Avoid centralizing unrelated artifacts solely because they have the same file type.

Centralization must improve discoverability and maintainability without introducing unnecessary dependencies or indirection.

## 6. Artifact Lifecycle

Repository operations must account for the lifecycle of affected artifacts.

- Do not leave superseded files alongside their replacements.
- Before removing an apparently obsolete artifact, check the affected workflows and supported entry points that could still depend on it.
- Do not create backup copies of version-controlled files.
- Do not retain temporary investigation or development artifacts without justification.
- Separate maintained artifacts from generated and disposable artifacts.
- Keep build outputs, caches, logs, and temporary files in predictable locations.
- Maintain appropriate ignore rules.
- Distinguish authoritative sources from generated representations.
- Use version control for historical recovery rather than maintaining historical copies.

Every newly introduced artifact creates an ongoing maintenance obligation. Its existence must be justified.

## 7. Operational Rules

When performing any repository-related task:

1. Understand the existing organization relevant to the task.
2. Identify existing artifacts and mechanisms that may already satisfy the need.
3. Prefer modifying, extending, consolidating, or reusing existing artifacts over creating new ones, where appropriate.
4. Place new artifacts according to their responsibilities and established conventions.
5. Maintain configuration and automation DRY.
6. Update affected references when artifacts are moved or replaced.
7. Remove artifacts made obsolete by the operation.
8. Preserve tooling compatibility and existing development workflows.
9. Leave the affected repository area at least as organized and discoverable as it was before the operation.

Repository organization is part of task correctness, not an optional improvement.

However, unrelated repository restructuring must not be introduced as a side effect of an otherwise localized task.

## 8. Decision Criteria

Before introducing a file, directory, configuration, script, or development mechanism, consider:

- Does it already exist?
- Can an existing artifact satisfy this responsibility?
- Is a separate artifact genuinely necessary?
- Is its location predictable?
- Is its ownership clear?
- Does it introduce duplication?
- Does it introduce unnecessary indirection?
- Will a developer intuitively know where to find it?

These questions are decision criteria, not a mandatory reporting checklist.

## 9. Anti-Patterns

- Root directory pollution.
- Scattered configuration.
- Independently maintained equivalent configuration.
- Duplicated automation logic.
- Multiple competing development entry points.
- Orphaned files.
- Unclear artifact ownership.
- Arbitrary directory structures.
- Excessive directory nesting.
- Artificial centralization.
- Unnecessary configuration inheritance.
- Wrapper scripts wrapping other wrapper scripts.
- Backup copies of version-controlled artifacts.
- Temporary artifacts becoming permanent.
- Premature directory creation.
- Custom infrastructure introduced solely to enforce organization.
- Unrelated repository restructuring during localized tasks.

## 10. Scope Boundaries

Repository Topology governs:

- Artifact placement and organization.
- Structural conventions.
- Configuration consolidation.
- Development automation organization.
- Artifact ownership and locality.
- Artifact lifecycle.
- Repository navigation and discoverability.

Repository Topology does not govern:

- Documentation content, quality, or knowledge management.
- Specification methodology.
- AI agent instruction content.
- Application architecture and implementation design.
- Milestone finalization procedures.

These concerns belong to their respective engineering principles.

Repository Topology defines their structural homes without assuming responsibility for their content.

## 11. Evaluation Criteria

| Criterion | Desired outcome |
|---|---|
| Discoverability | Artifact locations are intuitive and predictable. |
| Root cleanliness | Every root-level artifact is justified. |
| Configuration duplication | Minimized. |
| Automation duplication | Minimized. |
| Structural consistency | Similar responsibilities follow similar conventions. |
| Ownership | Every artifact has a clear responsibility. |
| Locality | Related artifacts remain reasonably close. |
| Directory depth | Every level provides meaningful organization. |
| Indirection | Minimized. |
| Artifact count | Every maintained artifact is justified. |
| Tooling compatibility | Preserved without unnecessary infrastructure. |
| Human cognitive load | Minimized. |

These are qualitative evaluation criteria, not mandatory metrics or numerical targets.

## Methodology KISS

Repository Topology must not introduce unnecessary procedural overhead.

- Do not introduce mandatory reports or checklists for routine operations.
- Do not require repository-wide analysis for localized tasks.
- Do not introduce organizational infrastructure without demonstrable value.
- Do not enforce arbitrary directory templates across different ecosystems.
- Do not sacrifice simplicity or tooling compatibility for structural uniformity.
- Do not interpret structural improvement as permission for unrelated changes.

The methodology should guide everyday engineering decisions naturally.

## Fundamental Philosophy

The repository is a user interface for development.

Its organization should be as intentional and intuitive as a well-designed public API.

A developer should know where to look, where to make a change, where to place something new, and which artifact is authoritative.

**Predictable locations. Clear ownership. Canonical configuration. Unified automation. Minimal indirection.**
