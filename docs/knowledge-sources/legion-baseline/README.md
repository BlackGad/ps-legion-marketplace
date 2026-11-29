# Legion baseline lessons

These lessons are shared guidance for owners who use legion. Each release ships a sealed checkpoint built from these sources.

To add a lesson, give it a stable `lb-<short-slug>` ID and use that ID as its Markdown filename. Describe when it applies, what to do, and why. Link to public guidance in this repository that supports the lesson. Write for any owner and use examples that can be shared publicly. Update an existing lesson under the same ID when it covers the same decision.

Full methods live in `methods/`. The source ledger records their stable IDs. Lessons point readers to the methods, and the checkpoint carries the method files verbatim.

When the sources change, rebuild the checkpoint, seal it for a public audience with zero overrides, and verify the shipped copy. Review the source and checkpoint changes together.
