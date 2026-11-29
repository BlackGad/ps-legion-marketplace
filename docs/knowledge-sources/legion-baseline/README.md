# Legion baseline lessons

These lessons are shared guidance for owners who use legion. Each release ships a sealed checkpoint built from these sources.

To add a lesson, give it a stable `lb-<short-slug>` ID and use that ID as its Markdown filename. Describe when it applies, what to do, and why. Link to public guidance in this repository that supports the lesson. Write for any owner and use examples that can be shared publicly. Update an existing lesson under the same ID when it covers the same decision.

Full methods live in `methods/`. The source ledger records their stable IDs. The checkpoint carries the [method index](methods/index.md) and the full methods verbatim.

When the sources change, rebuild the checkpoint, seal it for a public audience with zero overrides, and verify the shipped copy. Review the source and checkpoint changes together.

## Add a method

Use this procedure when the owner gives the repository maintainer a new method.

1. Save the owner's text word for word as soon as it arrives.
2. Get a critical evaluation from a strong model from another provider. Have the owner approve the edits.
3. Put the approved method in full in `methods/`, give it a stable source ID, and add one index line with its name, when it applies, and its source file.
4. Bake at most a handful of rules into the skills. Keep each to one or two plain lines with its intent, action, and source method name.
5. Add a repository test that checks each baked rule names its source method. Use word-for-word tests only where the owner requires the full text, as with the closing prompts' stage sections.
6. Reseal and verify the public checkpoint, ship it in the release, and import it into the maintainer's own hub after updating.
