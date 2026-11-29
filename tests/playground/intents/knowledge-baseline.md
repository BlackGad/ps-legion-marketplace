---
covers: plugins/legion/src/legion/hook/*, plugins/legion/skills/legion-knowledge/baseline/*, docs/knowledge-sources/*
os: linux
budget: 15
---
Goal: install legion from this checkout, turn knowledge on with an empty hub folder, and check that the shipped knowledge baseline is announced as not imported.

You play: a new owner on a fresh machine. Nobody is logged in and you have no tokens. Never install llm-wiki and do not run the import itself; it needs the wiki plugin and is covered elsewhere. Work only through the container.

Do, in this order:
1. Install legion from the checkout (`sh /work/legion/install.sh --source /work/legion`). Create an empty hub folder and turn knowledge on with it. Find the documented way in `docs/reference.md` or the legion-knowledge skill; do not guess flags.
2. Bundle: the five files under `skills/legion-knowledge/baseline/docs/knowledge/legion-baseline/` exist in the installed plugin, and `checkpoint.json` there has the same `checkpoint_id` as the checkout's.
3. Hook: run the overseer session-start hook the way `docs/reference.md` or the hook tests describe, using the installed command, not the checkout, from a repository with `.legion/state/`. Its output contains `Legion baseline <12 hex> (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".`, and the hex matches the start of the shipped id.
4. Marker: write `<hub>/topics/legion-baseline/.legion-baseline.json` as `{"checkpointId": "<full shipped id>"}`; the line is gone. Change it to an old id; the line is back.
5. Member mode (`LEGION_ROLE=member` with `LEGION_TASK` set) never shows the line.
6. A broken marker (invalid JSON, `[]`, and `{}` without `checkpointId`) shows the line, because the import did not finish. It never shows an error or traceback.

Watch for:
- Wording of the baseline line: would an owner understand what it asks and why?
- Slow steps: time each one; the hook should answer in well under 10 seconds.
- Anything written outside `~/.legion` and the hub (compare `find` listings of the home folder before and after).
- Exit codes: the hook exits 0 in every case above, including the broken markers.
