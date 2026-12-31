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
UNREADABLE = "Agreed files not supplied: the roadmap could not be read."


def artifact(bench: DispatchBench, title: str, **files: str) -> str:
    packs = project_packs(bench.repo)
    created: Any = packs.create(title=title)
    identifier = created["pack"]["id"]
    for name, text in files.items():
        packs.put_file(identifier, f"{name}.html", path=None, text=text, home=bench.home, guardian="none", adding=True)
    return identifier


def roadmap(bench: DispatchBench, *, task: list[str], milestone: list[str], goal: list[str]) -> Path:
    folder = bench.repo / ".legion/state/goals" / GOAL
    write_json(folder / "goal.json", item(GOAL, "Build docs", "active", artifactIds=goal))
    inside = folder / "milestones" / DOCS
    write_json(inside / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL, artifactIds=milestone))
    write_tasks(inside, GOAL, DOCS, [("1", "Write intro", "active", None)])
    path = inside / "tasks/1.json"
    write_json(path, item("1", "Write intro", "active", goalId=GOAL, milestoneId=DOCS, artifactIds=task))
    return path


def inbox(bench: DispatchBench) -> dict[str, str]:
    (snapshot,) = bench.snapshots()
    return {path.name: path.read_text(encoding="utf-8") for path in (snapshot / "inbox").iterdir()}


def test_artifacts_of_task_milestone_and_goal_arrive_once_after_named_files(dispatch: DispatchBench, tmp_path: Path) -> None:
    drawing = artifact(dispatch, "Drawing", **{unicodedata.normalize("NFC", "Entwurf-é"): "drawing"})
    notes = artifact(dispatch, "Notes", notes="notes")
    rules = artifact(dispatch, "Rules", rules="rules")
    roadmap(dispatch, task=[drawing], milestone=[notes, drawing], goal=[rules, notes])
    named = tmp_path / "input.txt"
    named.write_text("named", encoding="utf-8")
    assert admit_without_running(dispatch, "run-1", task_key=KEY, attachments=[named]).warning is None
    assert inbox(dispatch) == {"input.txt": "named", "agreed-1-Entwurf--.html": "drawing", "agreed-2-notes.html": "notes", "agreed-3-rules.html": "rules"}


def test_a_missing_artifact_is_named_and_the_run_starts(dispatch: DispatchBench) -> None:
    kept = artifact(dispatch, "Drawing", page="kept")
    damaged = artifact(dispatch, "Damaged", page="x")
    (dispatch.repo / ".legion/docs" / damaged / "index.json").write_text("{", encoding="utf-8")
    roadmap(dispatch, task=[GONE, kept], milestone=[damaged], goal=[])
    assert admit_without_running(dispatch, "run-1", task_key=KEY).warning == f"Agreed files not supplied: {GONE}, {damaged}."
    assert inbox(dispatch) == {"agreed-1-page.html": "kept"}


def test_nothing_to_supply_leaves_no_inbox(dispatch: DispatchBench) -> None:
    roadmap(dispatch, task=[GONE], milestone=[], goal=[])
    assert admit_without_running(dispatch, "run-1", task_key=KEY).warning == f"Agreed files not supplied: {GONE}."
    assert not dispatch.snapshots()


@pytest.mark.parametrize(("damaged", "warning"), [(True, UNREADABLE), (False, None)])
def test_only_a_damaged_roadmap_warns_when_the_task_is_not_found(dispatch: DispatchBench, damaged: bool, warning: str | None) -> None:
    task = roadmap(dispatch, task=[], milestone=[], goal=[])
    if damaged:
        task.write_text("{", encoding="utf-8")
    else:
        task.unlink()
        write_json(task.parent / "order.json", [])
    assert admit_without_running(dispatch, "run-1", task_key=KEY).warning == warning


def test_agreed_files_over_the_size_limit_are_left_out_from_the_end(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 5)
    first, large, last = artifact(dispatch, "First", a="abc"), artifact(dispatch, "Large", b="abcd"), artifact(dispatch, "Last", c="a")
    roadmap(dispatch, task=[first], milestone=[large], goal=[last])
    assert admit_without_running(dispatch, "run-1", task_key=KEY).warning == f"Agreed files not supplied: {large}, {last}."
    assert inbox(dispatch) == {"agreed-1-a.html": "abc"}


def test_the_size_warning_and_the_left_out_artifacts_stand_together(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 4)
    drawing = artifact(dispatch, "Drawing", page="x")
    roadmap(dispatch, task=[drawing], milestone=[], goal=[])
    named = tmp_path / "movie.dat"
    named.write_bytes(b"abcde")
    warning = admit_without_running(dispatch, "run-1", task_key=KEY, attachments=[named]).warning
    assert warning == f"Warning: attachments exceed 4 bytes in total.\nAgreed files not supplied: {drawing}."


def test_a_repeat_stays_a_repeat_and_a_resume_reads_the_artifacts_again(dispatch: DispatchBench) -> None:
    drawing = artifact(dispatch, "Drawing", page="first")
    roadmap(dispatch, task=[drawing], milestone=[], goal=[])
    dispatch.admit("first", task_key=KEY)
    assert dispatch.wait("first").returncode == 0
    project_packs(dispatch.repo).put_file(drawing, "page.html", path=None, text="second", home=dispatch.home, guardian="none", adding=False)
    assert dispatch.admit("first", task_key=KEY).skip
    brief = dispatch.temp / "second-brief.md"
    brief.write_text("Continue.", encoding="utf-8")
    dispatch.admit("second", brief=brief, resume="first")
    assert dispatch.wait("second").returncode == 0
    first, second = dispatch.member_records()
    assert first["inbox_files"] == {"agreed-1-page.html": [b"first".hex(), False]}
    assert second["inbox_files"] == {"agreed-1-page.html": [b"second".hex(), False]}
