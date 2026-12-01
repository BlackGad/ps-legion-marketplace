# Legion baseline lessons

These lessons are shared guidance for owners who use legion. Each release ships a sealed checkpoint built from these sources.

To add a lesson, give it a stable `lb-<short-slug>` ID and use that ID as its Markdown filename. Describe when it applies, what to do, and why. Link to public guidance in this repository that supports the lesson. Write for any owner and use examples that can be shared publicly. Update an existing lesson under the same ID when it covers the same decision.

Full methods live in `methods/`. The source ledger records their stable IDs. The checkpoint carries the [method index](methods/index.md) and the full methods verbatim.

When the sources change, rebuild the checkpoint, seal it for a public audience with zero overrides, and verify the shipped copy. Review the source and checkpoint changes together.

## Rebuild the checkpoint

For a switch check, use a scratch directory as the repository root and copy this source tree to `docs/knowledge-sources/legion-baseline/` inside it. For either a check or a release, copy the current bundle from `plugins/legion/skills/legion-knowledge/baseline/docs/knowledge/legion-baseline/` to a scratch stage.

Update the synthesis in `project-knowledge.md` to reflect the source changes. Keep the method index and full methods verbatim. For sources added or removed, update `sources.md`, `checkpoint.json` → `inputs`, and `coverage.section_map` together. Drop coverage rows whose sources were all removed. For a release, record the producing revision in `project.revision`.

In Bash, set `stage` to the absolute path of the staged bundle and `wiki_helper` to the absolute path of `bin/llm-wiki` from the installed wiki plugin. Run this from the source tree's repository root.

```bash
uv run --offline --no-project --no-python-downloads --python 3.12 python -c '
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

manifest_path = Path(sys.argv[1]) / "checkpoint.json"
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
for source in manifest["inputs"]:
    content = Path(source["path"]).read_bytes()
    source["sha256"] = sha256(content).hexdigest()
    source["words"] = len(re.findall(r"\b[\w][\w\x27-]*\b", content.decode("utf-8")))
manifest["coverage"]["source_word_count"] = sum(source["words"] for source in manifest["inputs"])
manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
' "$stage"
uv run --offline --no-project --no-python-downloads --python 3.12 python "$wiki_helper" checkpoint seal "$stage" --audience public --json
uv run --offline --no-project --no-python-downloads --python 3.12 python "$wiki_helper" checkpoint verify "$stage" --json
```

Require `passed` and zero overrides. For a release, copy all five staged files back to the shipped bundle and verify that copy too.

## Add a method

Use this procedure when the owner gives the repository maintainer a new method.

1. Save the owner's text word for word as soon as it arrives.
2. Get a critical evaluation from a strong model from another provider. Have the owner approve the edits.
3. Put the approved method in full in `methods/`, give it a stable source ID, and add one index line with its name, when it applies, and its source file.
4. Bake at most a handful of rules into the skills. Keep each to one or two plain lines with its intent, action, and source method name.
5. Add a repository test that checks each baked rule names its source method. Use word-for-word tests only where the owner requires the full text, as with the closing prompts' stage sections.
6. Reseal and verify the public checkpoint, ship it in the release, and import it into the maintainer's own hub after updating.

## Change a method

Use this procedure when the owner changes a method that skills already enact.

1. Update the method in `methods/` with the owner's approved text. The method holds the intent.
2. Find every skill step that serves the changed intent: baked rules, flows, prompts and references. Re-examine each with one question: does this still serve the intent? Rewrite what no longer does in that skill's own flow and words, and remove wording that now contradicts the method. Method text is never pasted into skills; the closing prompts' stage sections are the one word-for-word exception the owner requires.
3. Update the repository tests that hold the changed rules, and the baseline lessons that point to the method.
4. Rebuild, seal and verify the checkpoint as above.
5. The Judge of that work checks enactment: each affected skill step still serves the method's intent. It does not check text equality.
