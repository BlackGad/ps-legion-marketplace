import json
from pathlib import Path
from typing import Any

import pytest
from legion.services.artifacts import project_packs
from legion.services.strategy import (
    StrategyError,
    backlog_list,
    backlog_show,
    goals_show,
)
from strategy_fixtures import (
    DOCS,
    GOAL,
    ITEM_ONE,
    ITEM_TWO,
    SIDE,
)
from test_strategy_writes import (
    git,
    make_repo,
    mcp_write,
    plain_repo,
    refuse,
    stored,
    write,
    write_json,
)

GONE = "20260101-000000-dead"
TASK_FILE = f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return plain_repo(tmp_path, monkeypatch)


def artifact(repo: Path, title: str, description: str | None = None) -> str:
    packs = project_packs(repo)
    created: Any = packs.create(title=title, description=description)
    identifier = created["pack"]["id"]
    packs.put_file(identifier, "page.html", path=None, text="<p>", home=repo.parent, guardian="none", adding=True)
    return identifier


def task_item(repo: Path, **more: object) -> dict[str, object]:
    return {"id": "2", "revision": stored(repo, TASK_FILE)["revision"], "goalId": GOAL, "milestoneId": DOCS, **more}


def set_task(repo: Path, ids: list[str]) -> None:
    write(repo, "goals_write", action="set", item=task_item(repo, artifactIds=ids))


def test_artifacts_attach_in_order_without_doubles_and_an_empty_list_clears(repo: Path) -> None:
    first, second = artifact(repo, "Drawing"), artifact(repo, "Notes")
    set_task(repo, [second, first, second])
    assert stored(repo, TASK_FILE)["artifactIds"] == [second, first]
    write(repo, "goals_write", action="set", item=task_item(repo, title="Edit more"))
    assert stored(repo, TASK_FILE)["artifactIds"] == [second, first]
    set_task(repo, [])
    assert "artifactIds" not in stored(repo, TASK_FILE)


def test_an_added_unknown_artifact_is_refused(repo: Path) -> None:
    message = f"This project has no artifact {GONE}. List its artifacts first."
    refuse(repo, "goals_write", message, action="set", item=task_item(repo, artifactIds=[GONE]))
    refuse(repo, "backlog_write", message, action="add", item={"title": "Later", "origin": "owner", "reason": "asked", "artifactIds": [GONE]}, intent="Keep it.")


def test_an_old_missing_artifact_does_not_block_an_edit(repo: Path) -> None:
    write_json(repo / ".legion/state" / TASK_FILE, {**stored(repo, TASK_FILE), "artifactIds": [GONE]})
    good = artifact(repo, "Drawing")
    set_task(repo, [GONE, good])
    assert stored(repo, TASK_FILE)["artifactIds"] == [GONE, good]


def test_pickup_hands_the_artifacts_to_the_new_item(repo: Path) -> None:
    identifier = artifact(repo, "Drawing")
    write(repo, "backlog_write", action="set", item={"id": ITEM_ONE, "revision": 1, "artifactIds": [identifier]})
    taken = write(repo, "backlog_write", action="pick_up", item={"id": ITEM_ONE, "revision": 2}, target={"kind": "goal", "description": "Short names."})
    assert taken["item"]["artifactIds"] == [identifier]


def test_the_filed_entry_holds_its_own_artifacts_and_those_inside(repo: Path) -> None:
    own, inner = artifact(repo, "Plan"), artifact(repo, "Drawing")
    write(repo, "goals_write", action="set", item={"id": GOAL, "revision": 1, "artifactIds": [own]})
    set_task(repo, [inner, own])
    revision = stored(repo, f"goals/{GOAL}/goal.json")["revision"]
    tags: dict[str, str] = {}
    write(repo, "goals_write", action="move", item={"id": GOAL, "revision": revision, "status": "dropped"}, why="Not needed.", force=True, tags=tags)
    closed = goals_show(repo, GOAL, all_items=True).closed
    assert closed is not None
    assert closed.artifact_ids == [own, inner]


def test_one_read_returns_a_task_with_its_artifacts_and_those_above_it(repo: Path) -> None:
    drawing, plan = artifact(repo, "Drawing", "The agreed page"), artifact(repo, "Plan")
    write_json(repo / ".legion/state" / TASK_FILE, {**stored(repo, TASK_FILE), "artifactIds": [drawing, GONE]})
    write(repo, "goals_write", action="set", item={"id": DOCS, "goalId": GOAL, "revision": 1, "artifactIds": [plan]})
    notes = repo / ".legion/state" / f"goals/{GOAL}/milestones/{DOCS}/tasks/2.md"
    notes.write_text("> Owner\n", encoding="utf-8")

    shown = goals_show(repo, f"{DOCS}/2").model_dump(mode="json", by_alias=True)

    assert [task["id"] for task in shown["goal"]["milestones"][0]["tasks"]] == ["2"]
    assert shown["markdown"] == str(notes.resolve())
    task = {"kind": "task", "id": f"{DOCS}/2", "title": "Edit"}
    first, missing, above = shown["artifacts"]
    assert first == {
        "id": drawing,
        "on": task,
        "title": "Drawing",
        "description": "The agreed page",
        "day": f"{drawing[:4]}-{drawing[4:6]}-{drawing[6:8]}",
        "folder": str((repo / ".legion/docs" / drawing).resolve()),
        "files": ["page.html"],
    }
    assert missing == {"id": GONE, "on": task, "missing": True}
    assert (above["id"], above["on"]["kind"]) == (plan, "milestone")


def test_one_backlog_item_reads_with_its_artifacts(repo: Path) -> None:
    identifier = artifact(repo, "Drawing")
    write(repo, "backlog_write", action="set", item={"id": ITEM_ONE, "revision": 1, "artifactIds": [identifier]})
    shown = backlog_show(repo, ITEM_ONE)
    assert shown.artifacts is not None
    assert [(entry.id, entry.title) for entry in shown.artifacts] == [(identifier, "Drawing")]
    assert shown.markdown is None


def test_a_history_row_cannot_name_a_notes_file_outside_history(repo: Path) -> None:
    table = repo / ".legion/state/history/goals-2026.md"
    with table.open("a", encoding="utf-8") as file:
        file.write(f"| {GONE} | goal | Old goal | - | 2026-11-02 | done | finished | ../backlog/{ITEM_ONE}.json |\n")
    shown = goals_show(repo, GONE, all_items=True)
    assert shown.closed is not None
    assert shown.markdown is None


def test_a_task_key_that_fits_two_goals_is_refused(repo: Path) -> None:
    other = repo / f".legion/state/goals/{SIDE}/milestones/{DOCS}"
    write_json(other / "milestone.json", {"id": DOCS, "goalId": SIDE, "title": "Copy", "status": "planned", "revision": 1})
    write_json(other / "tasks/2.json", {**stored(repo, TASK_FILE), "goalId": SIDE})
    write_json(other / "tasks/order.json", ["2"])
    with pytest.raises(StrategyError, match="milestone ID matches several goals"):
        goals_show(repo, f"{DOCS}/2")


def test_a_goal_found_by_its_title_reads_its_own_artifacts(repo: Path) -> None:
    identifier = artifact(repo, "Plan")
    goal_file = f"goals/{GOAL}/goal.json"
    write_json(repo / ".legion/state" / goal_file, {**stored(repo, goal_file), "title": f"{DOCS}/notes", "artifactIds": [identifier]})
    milestone_file = f"goals/{GOAL}/milestones/{DOCS}/milestone.json"
    write_json(repo / ".legion/state" / milestone_file, {**stored(repo, milestone_file), "artifactIds": [identifier]})
    shown = goals_show(repo, f"{DOCS}/notes")
    assert shown.artifacts is not None
    assert [entry.on.kind for entry in shown.artifacts] == ["goal"]


@pytest.mark.integration
@pytest.mark.parametrize("damaged", [False, True])
def test_filing_offers_only_artifacts_without_other_users(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damaged: bool) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    unused, shared, archived = (artifact(repo, title) for title in ("Ready to remove", "Still on the backlog", "Still in History"))
    unrelated = artifact(repo, "Unrelated")
    (repo / ".legion/docs" / unrelated / "index.json").write_text("{", encoding="utf-8")
    for key, ids in ((ITEM_ONE, [unused, shared, archived]), (ITEM_TWO, [shared])):
        current = stored(repo, f"backlog/{key}.json")
        write_json(repo / f".legion/state/backlog/{key}.json", {**current, "artifactIds": ids})
    folder = repo / ".legion/state/history"
    legacy = folder / "backlog-2026.md"
    legacy.write_text(legacy.read_text(encoding="utf-8").replace("| broken row |\n", ""), encoding="utf-8")
    (folder / "20260719-1000-goal-fixture.md").write_text(
        f'---\nlegion-history: 1\nkind: "goal"\nid: "{GOAL}"\ntitle: "Old work"\noutcome: "done"\nclosed: "2026-07-19T10:00:00Z"\nartifactIds: {json.dumps([archived])}\n---\n',
        encoding="utf-8",
    )
    if damaged:
        (folder / "20260719-1010-goal-damaged.md").write_text("---\nlegion-history: 1\n", encoding="utf-8")
    git(repo, "add", ".legion/state")
    git(repo, "commit", "-qm", "Fixture artifacts")
    tags = backlog_list(repo).tags | backlog_show(repo, ITEM_ONE).tags
    answer = mcp_write(repo, "backlog_write", action="move", item={"id": ITEM_ONE, "revision": 1, "status": "dropped"}, why="No longer needed.", tags=tags)
    assert (repo / ".legion/state" / answer["history"]).is_file()
    if damaged:
        assert "unusedArtifacts" not in answer
    else:
        assert answer["unusedArtifacts"] == [{"id": unused, "title": "Ready to remove"}]
    assert project_packs(repo).ids() == {unused, shared, archived, unrelated}
