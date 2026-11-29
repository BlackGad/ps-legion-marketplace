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
