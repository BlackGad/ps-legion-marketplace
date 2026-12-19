# Playground at a stop point

Why: tests prove what was thought of; an agent acting like a real owner finds what is confusing, slow or broken in a flow nobody scripted. Question it answers: does the change still feel right to a new owner? Keep: the judge only observes and reports; the overseer owns the container, the safety scan and the verdict. Done looks like: a filled report per intent, every fault turned into a deterministic test, every container stopped and scanned.

## When

At a stop point (milestone gate, before marking the PR ready), for a repository whose `.legion/scripts/index.md` lists a playground. Read that repository's playground guide first; it names the commands, limits and report form. Skip the step when none is listed.

## Steps

1. **Select.** List the intents whose covered paths the diff touches against the base branch. Run only those. Intents that declare secrets (real credentials) are never selected; run one only on the owner's word.
2. **Start one disposable container per intent.** Respect the guide's limits on how many run at once and on which operating mode. Commit first: only the committed branch is copied in. Note each container name and its exec prefix.
3. **Brief a [light-tier judge](task-loop.md#model-tiers)** with the intent file as written, the exec prefix and the fixed report form. The judge acts only through the prefix, within the intent's time budget, and writes the filled report. Tell the judge to pipe each prompt answer as a line of input through the supplied prefix with `docker exec -i`. When the intent tests the branch build, tell the judge to install it from the copied source using the repository guide.
4. **Stop and scan.** The overseer, never the judge, stops the container with the guide's stop command and runs the leak scan it provides. A leak, a changed credential or an incomplete scan leaves the container stopped for inspection; tell the owner.
5. **Read the report.** Judge it as a new owner would: not-smooth items and failures matter even when every command exited 0.
6. **Fault to test.** Each real fault becomes a deterministic test first, watched failing, then fixed. The playground never replaces CI or the milestone gate.

## Boundaries

- The judge never stops a container, never reads or writes outside the prefix and never uses real credentials unless the intent declares them.
- Tests and gates never start a container.
- Report to the owner in plain words: what was tried, what was not smooth, what was fixed. The evidence stays in the report file.
