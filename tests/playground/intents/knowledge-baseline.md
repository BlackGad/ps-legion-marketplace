---
covers: plugins/legion/src/legion/hook/*, plugins/legion/skills/legion-knowledge/baseline/*, plugins/legion/skills/legion-knowledge/references/baseline.md, plugins/legion/skills/legion-knowledge/references/consult.md, docs/knowledge-sources/*
os: linux
budget: 20
---
Goal: install legion from this checkout, turn knowledge on with an empty hub folder, check the llm-wiki plugin in every account and that the shipped knowledge baseline is announced as not imported.

You play: a new owner on a fresh machine. Nobody is logged in and you have no tokens. Work only through the container and check the installed hook using fixture topic directories. The overseer runs the [guided baseline switch](../../../plugins/legion/skills/legion-knowledge/SKILL.md#guided-baseline-switch) separately in a wiki-capable hub.

Do, in this order:
1. Install legion from the checkout (`sh /work/legion/install.sh --source /work/legion`). Create an empty hub folder and turn knowledge on with it. Find the documented way in `docs/reference.md` or the legion-knowledge skill; do not guess flags.
2. Bundle: the five files under `skills/legion-knowledge/baseline/docs/knowledge/legion-baseline/` exist in the installed plugin, and `checkpoint.json` there has the same `checkpoint_id` as the checkout's.
3. Hook: run the overseer session-start hook the way `docs/reference.md` or the hook tests describe, using the installed command, not the checkout, from a repository with `.legion/state/`. Its output contains `Legion baseline <12 hex> (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".`, and the hex matches the start of the shipped id.
4. Create `topics/legion-baseline-<12 hex>/` using the shipped ID and a distinct title in its `_index.md`. Confirm it is absent from the listing. Add a second topic and title for an old checkpoint ID. Write `<hub>/.legion-baseline.json` as `{"checkpointId": "<full shipped id>", "topic": "legion-baseline-<12 hex>"}`. Only the shipped topic appears and the notice is gone. Change both fields to match the old topic. The notice returns, only the old baseline topic appears, and the shipped topic stays hidden.
5. Member mode (`LEGION_ROLE=member` with `LEGION_TASK` set) never shows the line.
6. A broken completion record (invalid JSON, `[]`, and `{}`) brings back the notice and hides both baseline topics. A valid record whose topic has moved to `topics/.archive/` has the same result.
7. Installation: with knowledge on (`legion install --knowledge --yes`), the pinned llm-wiki plugin is installed and enabled in every registered account. If none is registered, add a Claude and a Codex account without logging in (`legion account add`). For each tool, show where you saw it: `legion status` and the tool's own plugin list with the account folder variable set.
8. A repeat `legion install --knowledge --yes` prints `already done` for the hub and every account and changes nothing (compare listings before and after).
9. `legion install --no-knowledge --yes` removes the llm-wiki plugin and its marketplace from every account and keeps the hub and `~/.legion` pointer.
10. `legion install --knowledge --yes` again restores the plugin in every account.

Watch for:
- Wording of the baseline line: would an owner understand what it asks and why?
- Slow steps: time each one; the hook should answer in well under 10 seconds.
- Anything written outside `~/.legion` and the hub (compare `find` listings of the home folder before and after).
- Exit codes: the hook exits 0 without a traceback in every case above.
