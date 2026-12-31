import unicodedata
from pathlib import Path
from typing import Any

import pytest
from legion.services.artifacts import project_packs
from legion.services.dispatch import _attachments
from strategy_fixtures import (
    DOCS,
    GOAL,
    item,
    write_json,
    write_tasks,
)
from test_dispatch import DispatchBench, admit_without_running
from test_dispatch import dispatch as dispatch_fixture

pytestmark = pytest.mark.integration

dispatch = dispatch_fixture

KEY = f"{DOCS}/1"
GONE = "20260101-000000-dead"
UNREADABLE = "Agreed files not supplied: the task could not be read."


def artifact(bench: DispatchBench, title: str, **files: str) -> str:
    packs = project_packs(bench.repo)
    created: Any = packs.create(title=title)
    identifier = created["pack"]["id"]
    for name, text in files.items():
        packs.put_file(identifier, f"{name}.html", path=None, text=text, home=bench.home, guardian="none", adding=True)
    return identifier


def roadmap(bench: DispatchBench, *, task: list[str], milestone: list[str] | None = None, goal: list[str] | None = None) -> Path:
    folder = bench.repo / ".legion/state/goals" / GOAL
    write_json(folder / "goal.json", item(GOAL, "Build docs", "active", artifactIds=goal or []))
    inside = folder / "milestones" / DOCS
    write_json(inside / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL, artifactIds=milestone or []))
    write_tasks(inside, GOAL, DOCS, [("1", "Write intro", "active", None)])
    path = inside / "tasks/1.json"
    write_json(path, item("1", "Write intro", "active", goalId=GOAL, milestoneId=DOCS, artifactIds=task))
    return path


def inbox(bench: DispatchBench) -> dict[str, str]:
    (snapshot,) = bench.snapshots()
    return {path.name: path.read_text(encoding="utf-8") for path in (snapshot / "inbox").iterdir()}


def run(bench: DispatchBench, id: str, **options: Any) -> dict[str, Any]:
    bench.admit(id, **options)
    assert bench.wait(id).returncode == 0
    return bench.member_records()[-1]


def test_artifacts_of_task_milestone_and_goal_arrive_once_and_the_brief_lists_them(dispatch: DispatchBench, tmp_path: Path) -> None:
    drawing = artifact(dispatch, "Drawing", **{unicodedata.normalize("NFC", "Entwurf-é"): "drawing"})
    notes = artifact(dispatch, "Notes", notes="notes")
    rules = artifact(dispatch, "Rules", rules="rules")
    roadmap(dispatch, task=[drawing], milestone=[notes, drawing], goal=[rules, notes])
    named = tmp_path / "input.txt"
    named.write_text("named", encoding="utf-8")
    record = run(dispatch, "run-1", task_key=KEY, attachments=[named])
    assert sorted(record["inbox_files"]) == ["agreed-1-Entwurf--.html", "agreed-2-notes.html", "agreed-3-rules.html", "input.txt"]
    listed = [
        f"`agreed-1-Entwurf--.html` (artifact {drawing}, file `{unicodedata.normalize('NFC', 'Entwurf-é')}.html`)",
        f"`agreed-2-notes.html` (artifact {notes}, file `notes.html`)",
        f"`agreed-3-rules.html` (artifact {rules}, file `rules.html`)",
    ]
    assert f"Agreed files are {', '.join(listed)}." in record["stdin"]


def test_a_name_taken_by_a_named_file_in_any_capitals_gets_the_next_number(dispatch: DispatchBench, tmp_path: Path) -> None:
    drawing = artifact(dispatch, "Drawing", page="new")
    roadmap(dispatch, task=[drawing])
    named = tmp_path / "Agreed-1-Page.html"
    named.write_text("old", encoding="utf-8")
    record = run(dispatch, "run-1", task_key=KEY, attachments=[named])
    assert record["inbox_files"] == {"Agreed-1-Page.html": [b"old".hex(), False], "agreed-2-page.html": [b"new".hex(), False]}
    assert f"Agreed files are `agreed-2-page.html` (artifact {drawing}, file `page.html`)." in record["stdin"]


def test_the_brief_names_the_agreed_artifacts_that_were_not_supplied(dispatch: DispatchBench) -> None:
    kept = artifact(dispatch, "Research", page="research")
    roadmap(dispatch, task=[GONE], goal=[kept])
    brief = run(dispatch, "run-1", task_key=KEY)["stdin"]
    assert f"Agreed files are `agreed-1-page.html` (artifact {kept}, file `page.html`)." in brief
    assert f"Agreed files not supplied: {GONE}." in brief


def test_a_file_that_cannot_be_supplied_leaves_all_agreed_files_out(dispatch: DispatchBench, tmp_path: Path) -> None:
    good, long = artifact(dispatch, "Good", page="x"), artifact(dispatch, "Long")
    (dispatch.repo / ".legion/docs" / long / f"{'n' * 120}.md").write_text("x", encoding="utf-8")
    roadmap(dispatch, task=[good], milestone=[long])
    named = tmp_path / "input.txt"
    named.write_text("named", encoding="utf-8")
    receipt = admit_without_running(dispatch, "run-1", task_key=KEY, attachments=[named])
    assert receipt.warning == f"Agreed files not supplied: {good}, {long}."
    assert inbox(dispatch) == {"input.txt": "named"}


@pytest.mark.parametrize("dispatch", ["worktree"], indirect=True)
def test_a_home_inside_the_checkout_starts_without_the_agreed_files(dispatch: DispatchBench) -> None:
    drawing = artifact(dispatch, "Drawing", page="x")
    roadmap(dispatch, task=[drawing])
    assert admit_without_running(dispatch, "run-1", task_key=KEY).warning == f"Agreed files not supplied: {drawing}."
    assert not dispatch.snapshots()


def test_missing_and_damaged_artifacts_are_named_and_the_others_arrive(dispatch: DispatchBench) -> None:
    kept, damaged = artifact(dispatch, "Drawing", page="kept"), artifact(dispatch, "Damaged", page="x")
    (dispatch.repo / ".legion/docs" / damaged / "index.json").write_text("{", encoding="utf-8")
    roadmap(dispatch, task=[GONE, kept], milestone=[damaged])
    assert admit_without_running(dispatch, "run-1", task_key=KEY).warning == f"Agreed files not supplied: {GONE}, {damaged}."
    assert inbox(dispatch) == {"agreed-1-page.html": "kept"}


@pytest.mark.parametrize("fault", ["damaged task", "no such task", "recased milestone folder"])
def test_a_task_that_cannot_be_read_warns_and_no_goal_title_stands_in(dispatch: DispatchBench, fault: str) -> None:
    drawing = artifact(dispatch, "Drawing", page="x")
    task = roadmap(dispatch, task=[], goal=[drawing])
    key = KEY
    if fault == "damaged task":
        task.write_text("{", encoding="utf-8")
    elif fault == "recased milestone folder":
        folder = task.parents[1]
        folder.rename(folder.with_name(DOCS.upper()))
    else:
        # A goal whose title holds the key of a task that is not there.
        key = KEY.replace(DOCS, GONE)
        write_json(task.parents[3] / "goal.json", item(GOAL, f"About {key}", "active", artifactIds=[drawing]))
    assert admit_without_running(dispatch, "run-1", task_key=key).warning == UNREADABLE
    assert not dispatch.snapshots()


def test_the_size_warning_counts_the_agreed_files_and_supplies_them(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 4)
    roadmap(dispatch, task=[artifact(dispatch, "Drawing", page="abcde")])
    assert admit_without_running(dispatch, "run-1", task_key=KEY).warning == "Warning: attachments exceed 4 bytes in total."
    assert inbox(dispatch) == {"agreed-1-page.html": "abcde"}


def test_a_run_without_a_task_key_gets_only_the_named_files(dispatch: DispatchBench, tmp_path: Path) -> None:
    roadmap(dispatch, task=[artifact(dispatch, "Drawing", page="x")])
    named = tmp_path / "agreed-1-notes.txt"
    named.write_text("named", encoding="utf-8")
    record = run(dispatch, "run-1", attachments=[named])
    assert list(record["inbox_files"]) == ["agreed-1-notes.txt"]
    assert "Agreed files are" not in record["stdin"]


def test_a_repeat_stays_a_repeat_and_a_resume_reads_the_artifacts_again(dispatch: DispatchBench) -> None:
    drawing = artifact(dispatch, "Drawing", page="first")
    roadmap(dispatch, task=[drawing])
    first = run(dispatch, "first", task_key=KEY)
    project_packs(dispatch.repo).put_file(drawing, "page.html", path=None, text="second", home=dispatch.home, guardian="none", adding=False)
    assert dispatch.admit("first", task_key=KEY).skip
    brief = dispatch.temp / "second-brief.md"
    brief.write_text("Continue.", encoding="utf-8")
    second = run(dispatch, "second", brief=brief, resume="first")
    assert first["inbox_files"] == {"agreed-1-page.html": [b"first".hex(), False]}
    assert second["inbox_files"] == {"agreed-1-page.html": [b"second".hex(), False]}
