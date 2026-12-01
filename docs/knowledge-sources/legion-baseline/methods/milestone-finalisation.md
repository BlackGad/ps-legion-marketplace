# Milestone finalisation method

## Motivation

During milestone implementation, features are developed incrementally. Each feature is designed based on its immediate requirements, existing implementation, and the system knowledge available at that moment.

Although individual implementations may be reasonable in isolation, their combination does not necessarily produce a coherent, simple, or maintainable system.

This problem is particularly significant in AI-assisted development, where agents tend to optimize locally, preserve historical decisions, introduce independent abstractions, and accumulate code faster than humans can comprehend it.

To address this, every milestone should conclude with a dedicated system-wide finalization process:

**Implementation -> Inquisition -> Synthesis -> Purification -> Judgment -> Reflection**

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
- Leave reusable engineering knowledge to Reflection rather than filing it during cleanup.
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

## 5. Reflection

**Objective:** Look back on the accepted milestone and keep only what it taught that will change how future work is done, in any project.

A milestone teaches far more than it ships, and almost all of it is local: a wrong path, a forgotten file, a quirk of one tool. Rarely, it reveals an idea that explains why the work went well or badly, an idea that would have saved real effort had it been known at the start. Reflection exists to catch that idea before it disappears with the milestone's context, and to keep shared knowledge a treasure rather than a pile.

Reflection follows an accepted Judgment. It is performed by the agent that holds the milestone conversation, because it needs the whole story and the owner's answer.

### What it keeps

An idea or intent, stated as an insight with the evidence that taught it: why something worked or failed, and how that changes the approach next time. Not a fact and not a rule list. A rule without its reason is followed blindly or dropped at the first inconvenience; an idea lets the next agent judge a case nobody foresaw.

For example:

- A reviewer finds only what its brief makes it enumerate. Two reviews of the same work found different defects because they were asked different questions, not because of the model; the brief is part of the review.
- A test that fails only under parallel load is a lead to a real race, not noise. Calling it flaky closes the investigation that would have found the defect.

It never keeps mechanical slips (a mistyped path, an empty file from a quoting error, a commit that swept in extra files), facts the code or documentation already holds, or one-off accidents. They are fixed where they happened; recording them buries the ideas that matter.

### The transfer test

Kept knowledge must change how work goes in an unrelated project. Tell it without this project's names, files or history. If it no longer makes sense, it is a note for this project, not shared knowledge.

### Strictness

Most milestones teach nothing new worth keeping. Nothing worth keeping is a valid and common result, recorded plainly. A proposal must pass the transfer test, change future behavior, and hold up against what is already recorded. When in doubt, leave it out. With knowledge off, Reflection is a brief look-back with no hub access, proposal or filing; record "knowledge off; no lesson proposed".

### Against existing knowledge

Before proposing, read what the knowledge hub already holds: the owner's own lessons and the shared baseline. Each proposal carries one verdict:

- **New lesson:** nothing recorded holds the idea.
- **Update of an existing lesson:** a recorded lesson already holds the idea. Deepen or correct it instead of adding a near-copy; name it and show what changes.
- **Contradiction with a recorded lesson:** the idea conflicts with a recorded lesson. Name it, quote both, and say which should stand and why. The owner decides.

### The owner's yes

Reflection proposes; the owner decides. Each proposal is set apart like a Constructive Dissent warning, under the heading `LEGION KNOWLEDGE GATE - Reflect`: the verdict, what was learned, what it changes, and why it is worth keeping, a line or two each. It speaks to a person, not like a diff. Nothing is filed without the owner's yes.

### Operational Constraints

- Work on the knowledge hub only through its own methods (the llm-wiki query to find related or contradicting lessons, and its ingest, compile and lessons-learned flows to file), never by writing hub files by hand.
- Record the result with the milestone: the filed lessons, or nothing worth keeping.

### Expected Outcome

Either nothing, said plainly, or a few owner-approved lessons, each an idea that will make future work better in any project. The hub grows wiser without growing larger than it must.

**Fundamental question: What did this teach that is worth carrying to the next project?**

## Separation of Responsibilities

| Stage | Primary concern | Responsibility | Nature |
|---|---|---|---|
| Implementation | Functionality | Deliver required capabilities. | Constructive |
| Inquisition | Necessity | Eliminate unnecessary problems and challenge assumptions. | Analytical |
| Synthesis | Architecture | Establish the simplest coherent system structure. | Transformative |
| Purification | Simplicity | Reduce complexity and synchronize artifacts. | Subtractive |
| Judgment | Confidence | Independently assess and accept the result. | Evaluative |
| Reflection | Learning | Keep only transferable insight the owner approves. | Reflective |

The separation is intentional:

- Inquisition eliminates unnecessary problems.
- Synthesis simplifies solutions to necessary problems.
- Purification eliminates unnecessary implementation.
- Judgment establishes confidence in what remains.
- Reflection keeps what the milestone taught, and only what is worth keeping.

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

**Make it work. Question its necessity. Reimagine its structure. Remove its excess. Judge its quality. Keep what it taught.**
