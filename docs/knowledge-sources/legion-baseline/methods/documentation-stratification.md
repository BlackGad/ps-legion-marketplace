# Documentation Stratification

## Intent

Documentation is an interface between the system and its audiences.

Different audiences require different information, levels of detail, and presentation styles. Documentation must be organized according to two dimensions: the reader's role (consumer or maintainer) and nature (human or AI).

| Layer | Audience | Preferred document | Purpose |
|---|---|---|---|
| Human Consumer | Product consumers | `README.md` | Adoption and usage |
| Human Maintainer | Developers and maintainers | `DESIGN.md` | Understanding and evolution |
| AI Consumer | AI systems consuming the product | `AI.md` | Efficient product consumption |
| AI Maintainer | AI development agents | `AGENTS.md` | Understanding and development |

Documentation Stratification is a continuous operational principle applicable to every documentation-related task, not a separate development stage.

## Governing Principles

- **KISS:** Maintain the minimum documentation necessary to communicate useful knowledge.
- **Audience Separation:** Every document must serve a clearly defined audience and purpose.
- **Layer-Scoped DRY:** Avoid duplication of knowledge within each documentation layer.
- **Plain Language:** Human-oriented documentation must be simple, natural, and accessible.
- **Human Readability:** Prioritize comprehension, organization, and visual presentation.
- **AI Efficiency:** Prioritize explicitness, actionable knowledge, and context efficiency.
- **Current-State Representation:** Describe the current system and its approved intent, not its development history.
- **Minimal Impact:** Preserve existing documentation wherever it remains valid.
- **Self-Sufficiency:** Primary documents should independently fulfill their essential purpose.
- **Progressive Disclosure:** Present essential information first and move advanced topics into dedicated documents.
- **Accuracy:** Maintain consistency with approved system behavior, contracts, and intent.

Every document, explanation, and instruction creates a maintenance obligation. Its informational value must justify its existence.

## 1. Human Consumer Layer

**Preferred document:** `README.md`

**Objective:** Enable human consumers to quickly understand, evaluate, adopt, and use the product.

### Content and Boundaries

Include information relevant to product consumption:

- Product purpose, value, capabilities, and use cases.
- Installation, prerequisites, and quick-start instructions.
- Practical usage examples.
- Public interfaces and configuration.
- Important limitations and behavioral guarantees.

Describe the product from the consumer's perspective. Do not expose private components, implementation details, or internal development mechanisms.

Public architectural intent may be explained where it helps consumers understand or correctly use the product.

Consumers should not need to understand how the product is implemented to use it.

### Presentation

This layer is written for humans, not AI systems or text-processing tools.

- Keep documentation concise, attractive, and well organized.
- Avoid walls of text and unnecessary theoretical explanations.
- Use meaningful headings, formatting, and practical examples.
- Use diagrams, screenshots, images, and comparison tables where they communicate information more effectively than text.
- Provide a short path from discovering the product to successfully using it.
- Keep advanced topics from obstructing the initial adoption experience.

Visual elements must provide informational value rather than decoration.

### Repository and Component Documentation

The root `README.md` is the public face of the repository. It should receive particular attention to clarity, presentation, and attractiveness.

Repositories containing multiple products or components may have separate component README files, especially when they are independently distributed.

The root README should introduce components and their relationships without reproducing their complete documentation.

Component READMEs must remain meaningful when distributed independently through packages, registries, websites, or other publication channels. They represent their respective products rather than merely describing repository directories.

### Advanced Topics

Keep the primary document concise and self-sufficient for common usage.

When advanced material gets in the way of first use, give it a focused section or guide that readers can reach in the published product. Each satellite document must have a distinct informational responsibility.

**Fundamental question:** How can a human consumer understand and use the product with minimum effort?

## 2. Human Maintainer Layer

**Preferred document:** `DESIGN.md`

The filename and organization may be adapted according to user preferences and project conventions.

**Objective:** Provide the knowledge necessary to understand, maintain, build, and extend the system.

### Content

Focus on information that is difficult, expensive, or impossible to infer directly from readable source code:

- Architectural intent, structure, and major responsibilities.
- Component boundaries and interactions.
- Important architectural and design patterns.
- Design rationale, constraints, and relevant trade-offs.
- Non-obvious behavioral guarantees.
- State ownership and lifecycle considerations.
- Development gotchas and pitfalls.
- Build, test, and development procedures.
- Extension mechanisms and intended evolution.

Explain why the system is organized in a particular way, what must remain true, and how it can be safely extended.

### Relationship with Source Code

Source code is the primary representation of implementation details.

Maintainer documentation must complement readable code rather than reproduce it.

Do not systematically describe classes, methods, functions, internal control flows, or implementation details that are easily discoverable from the code.

Avoid exhaustive implementation inventories and documentation that requires updates after every routine code change.

If extensive documentation is necessary merely to explain ordinary implementation behavior, reconsider whether the implementation satisfies KISS and human readability.

### Presentation

Use simple language, concise explanations, architectural diagrams, tables, and examples where appropriate.

Keep the primary document focused on essential maintainer knowledge. Extract substantial specialized topics into satellite documents only where justified.

Describe the current architecture and its rationale, not the history of its construction.

**Fundamental question:** What does a human maintainer need to know that the code itself does not adequately communicate?

## 3. AI Consumer Layer

**Preferred document:** `AI.md`

**Creation policy:** Optional. Create only upon explicit user request.

**Objective:** Provide an AI-optimized representation of the knowledge necessary to correctly consume the product.

This layer is the AI-oriented counterpart of the Human Consumer Layer. It preserves the same consumer abstraction boundary without unnecessarily exposing implementation internals.

### Content

- Product capabilities and supported operations.
- Installation and initialization.
- Public interfaces and contracts.
- Input and output expectations.
- Configuration options and defaults.
- Practical usage examples.
- Constraints, limitations, and behavioral guarantees.
- Error conditions and expected handling.

### Presentation

- Prefer explicit, unambiguous, and structured information.
- Use consistent terminology.
- Avoid promotional language and decorative content.
- Avoid dependence on screenshots, images, or visual interpretation.
- Represent essential workflows and relationships textually.
- Minimize unnecessary context and token consumption.
- Avoid implicit assumptions and ambiguous references.

Do not assume a standardized mechanism for discovering, distributing, or supplying this documentation to AI consumers.

The filename, format, and distribution mechanism may be adapted to actual integration requirements. Do not introduce supporting infrastructure without an explicit need.

**Fundamental question:** What information does an AI consumer require to use the product correctly and efficiently?

## 4. AI Maintainer Layer

**Preferred document:** `AGENTS.md`

Equivalent agent-specific entry points may be used according to development tooling requirements.

**Objective:** Enable AI development agents to understand, maintain, and evolve the system consistently with its architectural intent and engineering expectations.

This layer is the AI-oriented counterpart of the Human Maintainer Layer, with additional responsibilities specific to agent-driven development.

### Content

Include information that materially improves agent behavior:

- Essential architectural context, intent, and constraints.
- Non-obvious behavioral guarantees.
- Development conventions and engineering principles.
- Build, test, and validation procedures.
- Known pitfalls and operational restrictions.
- Expectations for modifying and extending the system.
- Project-specific development workflows.

Distinguish descriptive knowledge, which explains the system, from prescriptive instructions, which establish how agents must operate within it.

Do not reproduce the entire Human Maintainer Layer merely to make it available to agents.

### Presentation

- Prefer concise, explicit, and actionable information.
- Distinguish mandatory requirements from recommendations.
- Preserve sufficient rationale for important constraints.
- Avoid information easily discoverable from source code.
- Scope specialized knowledge and instructions to relevant components or activities.
- Prefer on-demand knowledge over loading unnecessary information into every agent context.

### Multi-Agent Compatibility

Avoid independently maintaining equivalent instructions for different AI development systems.

Prefer canonical shared guidance. Agent-specific files should contain only genuine differences in capabilities, restrictions, behavior, or integration requirements.

Use native references, imports, discovery mechanisms, or lightweight adapters where supported and justified.

### Instruction Maintenance

Preserve durable and reusable knowledge.

Remove obsolete, redundant, and contradictory instructions. Prefer improving existing guidance over continuously introducing new rules.

Do not turn isolated mistakes into permanent instructions or compensate for poor architecture and unreliable tooling through increasingly extensive agent guidance.

**Fundamental question:** What does an AI maintainer need to understand and follow to develop the system correctly and efficiently?

## 5. Layer-Scoped DRY

DRY applies within each documentation layer, not indiscriminately across all layers.

### Within a Layer

Every topic should have one authoritative documentation home within its relevant scope.

- Avoid multiple documents explaining the same topic.
- Prefer updating an existing document over creating another with overlapping responsibilities.
- Consolidate fragmented explanations where appropriate.
- Remove superseded explanations and documents.
- Avoid independently maintained copies of equivalent instructions or information.

A primary document may contain a short introduction to a satellite topic, but should not reproduce its detailed explanation.

Separate distribution boundaries may justify limited repetition to preserve document self-sufficiency.

### Across Layers

The same knowledge may legitimately appear in multiple layers because different audiences require different representations.

For example, a configuration option may appear as:

- A practical usage explanation in `README.md`.
- Architectural rationale in `DESIGN.md`.
- An explicit input contract in `AI.md`.
- A development constraint in `AGENTS.md`.

Such representations are not considered a DRY violation.

When a public fact changes, check each place readers encounter it against the approved contract. Reuse an existing reference when readers can reach and use it directly.

Do not introduce document generation frameworks, synchronization infrastructure, or excessive cross-referencing solely to eliminate acceptable cross-layer repetition.

**One topic, one authoritative home, per layer and distribution scope.**

## 6. Plain Language

Human-oriented documentation must use simple, natural, direct, and accessible language.

- Prefer familiar words and straightforward sentences.
- Avoid unnecessary jargon, niche terminology, complex grammatical constructions, academic language, and excessive formality.
- Avoid unexplained acronyms and abbreviations.
- Explain essential specialized concepts when their meaning is not reasonably obvious to the intended audience.
- Prefer concrete explanations and practical examples over unnecessary abstractions.
- Preserve technical accuracy without introducing linguistic complexity.

The user may override the default tone, vocabulary, and expected level of expertise according to the target audience.

Even specialist documentation should remain clear and direct.

When several formulations communicate the same information accurately, prefer the one requiring the least reading effort.

The reader should spend cognitive effort understanding the system, not decoding the language used to describe it.

## 7. Current-State Representation

Documentation represents the current system, its capabilities, architecture, constraints, and approved intent.

It is not a development journal, task completion report, changelog, or historical record.

### Operational Rules

- Describe what exists, how it works, and why it exists.
- Integrate changes into the relevant existing content.
- Remove outdated information instead of appending historical corrections.
- Remove references to deleted, renamed, or superseded artifacts.
- Avoid explanations that require familiarity with previous implementations.
- Do not transfer development task summaries into permanent documentation.

Avoid narratives such as:

- Previously, the system worked differently.
- The old implementation was replaced.
- This component was recently introduced.
- A particular file was removed.
- The implementation was refactored.

Development history belongs to version control, pull requests, issue tracking, and dedicated development records.

### Architectural Rationale

Preserve the reasons, constraints, trade-offs, and guarantees that remain relevant to the current architecture.

Express them in terms of the current system rather than the sequence of changes that produced it.

**Avoid:**

> The previous implementation used multiple locks, but these were removed during refactoring.

**Prefer:**

> Each actor exclusively owns its state.

### Migration Exception

Historical comparisons are permitted when consumers or maintainers need to take action to migrate from a previous version.

Such information must be placed in clearly identified breaking-change or migration sections or dedicated migration documents.

Include affected versions, relevant changes, affected consumers, and required migration actions.

Do not include unrelated implementation history. Retain migration documentation only while it serves a practical migration need.

**Write documentation as if the current system were the first implementation the reader had ever encountered.**

## 8. Minimal Impact

Established documentation is a maintained artifact, not disposable generated content.

When the system changes, modify only the documentation content affected by the change.

- Preserve existing wording when it remains accurate, clear, and relevant.
- Preserve established structure, tone, terminology, formatting, and visual presentation.
- Do not paraphrase valid explanations merely because alternative wording is possible.
- Do not unnecessarily rename headings, files, or sections.
- Do not introduce unrelated stylistic improvements.
- Update affected statements directly rather than rewriting entire sections or documents.
- Remove obsolete information with minimal impact on surrounding content.
- Avoid unnecessary Git diffs and associated review effort.

The extent of documentation changes must be proportional to the affected knowledge, not the extent of implementation changes.

A significant internal refactoring may require no documentation changes. A small change to a public contract may affect several layers.

Larger transformations are justified when existing documentation no longer serves its purpose, substantial knowledge becomes invalid, structural problems violate documentation principles, or the user explicitly requests rewriting.

Even then, preserve unaffected content wherever reasonably possible.

Current-State Representation requires replacing outdated information, not rewriting valid content.

**If existing documentation remains correct, relevant, readable, and appropriate for its audience, leave it unchanged.**

## 9. Primary and Satellite Documents

Give each audience with a real documentation need a clear starting point. Audiences may share one when it serves both.

Primary documents provide orientation and essential knowledge. Satellite documents provide focused depth where necessary.

- Give every satellite document a distinct informational responsibility.
- Avoid competing entry points within the same scope.
- Avoid overlapping topics and excessive document fragmentation.
- Do not create documents merely because a documentation category exists.
- Prefer the minimum number of documents needed for effective communication.

### Cross-Referencing and Portability

Cross-document linking is a user-defined and publication-specific decision.

Documentation may be published through repositories, packages, websites, or external wikis with different navigation and URL structures.

Do not assume repository-relative links remain valid after publication. Do not make essential information dependent on fragile references.

Allow maintainers to control publication-specific navigation. Avoid complex infrastructure introduced solely to maintain cross-document links.

## 10. Operational Rules

When performing documentation-related tasks:

1. Identify the intended audience and affected documentation layers.
2. Locate the existing authoritative home for the affected knowledge.
3. Determine whether a documentation change is actually necessary.
4. Prefer updating existing documents over creating new ones.
5. Preserve audience boundaries and within-layer DRY.
6. Use language and presentation appropriate to the audience.
7. Update only affected content and remove obsolete information.
8. Maintain factual consistency across affected layers.

These are decision rules, not a mandatory reporting or review procedure.

## 11. Evaluation Criteria

| Criterion | Desired outcome |
|---|---|
| Audience relevance | Increase |
| Human readability and visual clarity | Increase |
| Information accuracy | Increase |
| Useful knowledge density | Increase |
| Self-sufficiency | Preserve or improve |
| Reading and comprehension effort | Decrease |
| Linguistic complexity | Decrease |
| Within-layer duplication | Decrease |
| Overlapping document responsibilities | Decrease |
| Unnecessary document count and volume | Decrease |
| Maintenance effort | Decrease |
| AI context consumption | Decrease |
| Unnecessary documentation churn | Decrease |
| Obsolete references | Eliminate |
| Development narratives | Eliminate |
| Abstraction boundary violations | Eliminate |

These are qualitative evaluation indicators, not mandatory metrics or numerical targets.

## 12. Scope and Methodology KISS

Documentation Stratification governs documentation audiences, content, language, presentation, knowledge representation, duplication, and maintenance.

Repository Topology governs artifact placement and repository organization.

Application architecture and implementation belong to their respective engineering principles.

The documentation methodology itself must comply with KISS:

- Do not require all four layers for every project or component.
- Do not create documents without an actual informational need.
- Do not create AI consumer documentation without explicit user request.
- Do not enforce arbitrary templates, document sizes, or hierarchies.
- Do not introduce mandatory documentation reports or review stages.
- Do not document information adequately communicated by readable code.
- Do not sacrifice consumption efficiency for theoretical DRY.
- Do not introduce unnecessary documentation infrastructure.
- Do not modify documentation merely to demonstrate activity.

## Fundamental Philosophy

Documentation should deliver the right knowledge to the right audience in the most appropriate form.

- `README.md` enables human adoption.
- `DESIGN.md` enables human maintenance and evolution.
- `AI.md` enables AI consumption.
- `AGENTS.md` enables AI maintenance and evolution.

Each layer is independently consumable, internally non-redundant, and optimized for its audience.

Human documentation must be easy to read. AI documentation must be efficient to consume. All documentation must represent the current system and remain stable unless the knowledge it communicates changes.

**Document the system, not the journey of building it.**

**Minimum documentation. Maximum useful understanding. Minimum unnecessary change.**
