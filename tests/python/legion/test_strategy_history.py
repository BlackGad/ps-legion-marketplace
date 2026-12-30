# The history file of a removed item: written by the real planner and file writer, read back with list and show.

import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Callable
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

import pytest
from app_fakes import make_link
from launch_fakes import fixture_caller
from legion.core._run import RunResult, run_command
from legion.services.repository._repository import reference
from legion.services.stores import Stores
from legion.services.strategy import (
    StrategyError,
    _planned_change,
    _publishing,
    backlog_list,
    backlog_show,
    goals_list,
    goals_show,
)
from legion.services.strategy._activity import StrategySession, repair
from legion.services.strategy._read import (
    MilestoneHistory,
    closed_list,
    history_outline,
)
from strategy_fixtures import (
    CLOSED_GOAL,
    GOAL,
    ITEM_ONE,
    ITEM_THREE,
    OTHER,
    REVIEW,
    SIDE,
    item,
    write_json,
)
from test_strategy_writes import (
    FORCE_MILESTONE,
    SMALL_INPUT,
    Mode,
    call,
    force_finish,
    force_write,
    git,
    inject_once,
    make_long_windows_repo,
    make_repo,
    mcp_write,
    move_item,
    open_refusal,
    owner_of,
    plain_repo,
    refuse,
    stored,
    subject,
    write,
)

RESULT = "All drafts are in the new shop.\nCompared the counts."


@pytest.fixture
def plain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return plain_repo(tmp_path, monkeypatch)


def history_files(repo: Path) -> list[Path]:
    return sorted(path for path in (repo / ".legion/state/history").glob("*.md") if not re.fullmatch(r"(goals|backlog)-\d{4}\.md", path.name))


def only_file(repo: Path) -> str:
    [path] = history_files(repo)
    return path.read_text(encoding="utf-8")


def add(repo: Path, kind: str, title: str, intent: str | None = None, **target: str) -> dict[str, Any]:
    arguments: dict[str, Any] = {"action": "add", "item": {"title": title, "description": f"Deliver {title}."}, "target": {"kind": kind, **target}}
    return write(repo, "goals_write", **arguments, **({"intent": intent} if intent else {}))["item"]


def move(repo: Path, current: dict[str, Any], status: str, why: str | None = None, **more: str) -> dict[str, Any]:
    payload = {name: value for name, value in current.items() if name in ("id", "revision", "goalId", "milestoneId")}
    return write(repo, "goals_write", action="move", item={**payload, "status": status, **more}, **({"why": why} if why else {}))


def test_history_file_tells_the_whole_story(plain: Path) -> None:
    goal = add(plain, "goal", "Old shop", "Take the old shop offline.")
    milestone = add(plain, "milestone", "Move the shop", "Move everything.\n\nKeep old orders.", goalId=goal["id"])
    target = {"goalId": goal["id"], "milestoneId": milestone["id"]}
    milestone = write(plain, "goals_write", action="set", item={**milestone, "external": {"provider": "github", "id": "142"}}, target={"kind": "milestone"})["item"]
    orders = add(plain, "task", "Copy the orders", "Keep every old order.", number="1", **target)
    drafts = add(plain, "task", "Copy the drafts", number="2", **target)
    move(plain, orders, "done", result=RESULT)
    move(plain, drafts, "dropped", why="The owner does not need the drafts.")
    move(plain, milestone, "done", result="The orders moved.")
    move(plain, goal, "dropped", why="The owner stopped the move.")

    [path] = history_files(plain)
    text = path.read_text(encoding="utf-8")
    for fragment in (
        'legion-history: 1\nkind: "goal"',
        'outcome: "dropped"',
        'reason: "The owner stopped the move."',
        "> Take the old shop offline.",
        "## Inside\n\n### Milestone: Move the shop",
        '- tracker: {"provider": "github", "id": "142"}',
        "> Move everything.\n>\n> Keep old orders.",
        "#### Task 1: Copy the orders",
        f"- result: {json.dumps(RESULT)}",
        "> Keep every old order.",
        "#### Task 2: Copy the drafts",
        '- reason: "The owner does not need the drafts."',
        "> not recorded",
    ):
        assert fragment in text
    assert len(re.findall(r'finished: "\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"', text)) == 4
    assert text.index("#### Task 1") < text.index("#### Task 2")
    [row] = [row for row in goals_list(plain, all_items=True).closed if row.id == goal["id"]]
    assert (row.kind, row.outcome, row.why, row.file) == ("goal", "dropped", "The owner stopped the move.", f"history/{path.name}")
    assert goals_show(plain, goal["id"], all_items=True).closed == row
    assert not (plain / ".legion/state/goals" / goal["id"]).exists()


@pytest.mark.parametrize("stored_result", [None, "It is open."])
def test_a_goal_finished_before_can_still_be_filed(plain: Path, stored_result: str | None) -> None:
    goal = add(plain, "goal", "New shop", "Open the new shop.")
    when = "2026-03-14T15:53:20Z"
    path = plain / ".legion/state/goals" / goal["id"] / "goal.json"
    previous = {"result": stored_result, "finishedAt": when} if stored_result else {}
    write_json(path, {**goal, "status": "done", **previous})
    if stored_result:
        refuse(plain, "goals_write", "result cannot be changed", action="move", item={**move_item(goal, "done"), "result": "Other."})
    supplied = {} if stored_result else {"result": "Verified later."}
    assert move(plain, goal, "done", **supplied) == {"id": goal["id"], "outcome": "done"}
    row = goals_show(plain, goal["id"], all_items=True).closed
    assert row
    assert row.why == (stored_result or "Verified later.")
    if stored_result:
        assert f'finished: "{when}"' in only_file(plain)


def test_history_values_survive_the_round_trip(plain: Path) -> None:
    words = '---\n# Not a heading\nkind: "goal"\n---'
    result = 'First "line"\u2028same | line\n---\nlast'
    goal = add(plain, "goal", 'A "quoted" | title', words)
    milestone = add(plain, "milestone", "Keep the companion", "Read the words.", goalId=goal["id"])
    by_hand = add(plain, "task", "By hand", number="1", goalId=goal["id"], milestoneId=milestone["id"])
    move(plain, by_hand, "done", result="Written.")
    folder = plain / ".legion/state/goals" / goal["id"] / "milestones" / milestone["id"]
    (folder / "tasks/1.md").write_bytes(b'---\r\n# Own\r\n\r\nkind: "goal"\r\n')
    move(plain, milestone, "done", result="Checked.")
    move(plain, goal, "done", result=result)

    text = only_file(plain)
    header = dict(line.split(": ", 1) for line in text.split("\n---\n", 1)[0].split("\n")[1:])
    assert json.loads(header["result"]) == result
    assert '## Owner\'s words\n\n> ---\n> # Not a heading\n> kind: "goal"\n> ---\n' in text
    assert '\n\n> ---\n> # Own\n>\n> kind: "goal"\n' in text
    [row] = [row for row in goals_list(plain, all_items=True).closed if row.id == goal["id"]]
    assert (row.title, row.why) == ('A "quoted" | title', 'First "line" same | line --- last')


def test_history_names_are_safe_and_unique(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> "Clock":
            return cls(2026, 3, 14, 15, 53, 20, tzinfo=tz)

    monkeypatch.setattr(_planned_change, "datetime", Clock)
    titles = ["Fix a/b\\c: ..!", "Fix a/b\\c: ..!", "Перевірка", "Compare the three hosts that keep backups"]
    for title in titles:
        entry = write(plain, "backlog_write", action="add", item={"title": title, "origin": "owner", "reason": "later"}, intent="Park it.")["item"]
        write(plain, "backlog_write", action="move", item=move_item(entry, "dropped"), why="not needed")

    assert [path.name for path in history_files(plain)] == [
        "20260314-1553-backlog-compare-the-three-hosts-that-k.md",
        "20260314-1553-backlog-fix-a-b-c-2.md",
        "20260314-1553-backlog-fix-a-b-c.md",
        "20260314-1553-backlog.md",
    ]
    assert sorted(row.title for row in backlog_list(plain, all_items=True).closed if row.file) == sorted(titles)


def test_old_rows_and_new_files_read_together(plain: Path) -> None:
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    write(plain, "backlog_write", action="move", item=move_item(source, "dropped"), why="not\nneeded")

    closed = backlog_list(plain, all_items=True).closed
    assert [(row.id, row.outcome, row.why) for row in closed] == [(ITEM_THREE, "removed", "not needed"), (ITEM_ONE, "dropped", "not needed")]
    assert closed[0].file is None
    assert backlog_show(plain, ITEM_ONE, all_items=True).closed == [closed[1]]
    old = goals_show(plain, CLOSED_GOAL, all_items=True).closed
    assert old is not None
    assert old.file == "history/goals-2026/d001.md"
    text = only_file(plain)
    assert 'origin: "Build docs"\nparkedBecause: "too big"' in text
    assert goals_list(plain).closed == []


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_history_keeps_waiting_reasons_after_finish(plain: Path, status: str) -> None:
    goal = add(plain, "goal", "Waiting goal", "Wait for it.")
    goal = move(plain, move(plain, goal, "active")["item"], "waiting", waitingOn="CI of the goal")["item"]
    milestone = add(plain, "milestone", "Waiting milestone", "Wait for it.", goalId=goal["id"])
    milestone = move(plain, move(plain, milestone, "active")["item"], "waiting", waitingOn="CI of the milestone")["item"]
    task = add(plain, "task", "Waiting task", number="1", goalId=goal["id"], milestoneId=milestone["id"])
    task = move(plain, move(plain, task, "active")["item"], "waiting", waitingOn="CI of the task")["item"]
    finish = {"result": "Checked."} if status == "done" else {"why": "No longer needed."}
    move(plain, task, status, **finish)
    move(plain, milestone, status, **finish)
    move(plain, goal, status, **finish)

    text = only_file(plain)
    assert 'waitingOn: "CI of the goal"' in text
    assert '- waitingOn: "CI of the milestone"' in text
    assert '- waitingOn: "CI of the task"' in text
    assert f'outcome: "{status}"' in text


@pytest.mark.parametrize(
    ("record", "extra", "message"),
    [
        ("tasks/1.json", {"result": "Half done."}, "result and finishedAt belong to finished work"),
        ("milestone.json", {"finishedAt": "2026-03-14T15:53:20Z"}, "result and finishedAt belong to finished work"),
        ("milestone.json", {"tasks": [item("7", "Hidden", "done", goalId=GOAL, milestoneId=REVIEW, result="Lost.")]}, "a stored record cannot hold tasks"),
        ("tasks/1.json", {"result": "Half done.", "status": "waiting", "waitingOn": "CI"}, "result and finishedAt belong to finished work"),
    ],
    ids=["result", "finished-at", "children", "waiting"],
)
def test_a_damaged_record_is_refused(plain: Path, record: str, extra: dict[str, Any], message: str) -> None:
    folder = f"goals/{GOAL}/milestones/{REVIEW}"
    write_json(plain / ".legion/state" / folder / record, {**stored(plain, f"{folder}/{record}"), **extra})
    current = item(REVIEW, "Review", "planned", goalId=GOAL)
    current["revision"] = stored(plain, f"{folder}/milestone.json")["revision"]
    refuse(plain, "goals_write", message, action="move", item=move_item(current, "dropped"), why="gone", target={"kind": "milestone"})


@pytest.mark.parametrize("titles", [("Zulu", "Alpha"), ("Same", "Same")], ids=["later-name-first", "same-name"])
def test_a_reused_task_number_shows_the_newest(plain: Path, titles: tuple[str, str]) -> None:
    # Task history from earlier releases may hold several filings for the same key.
    key = f"{REVIEW}/8"
    folder = plain / ".legion/state/history"
    for second, title in enumerate(titles, 20):
        name = f"20260314-1553-task-{title.lower()}{'-2' if second == 21 and titles[0] == title else ''}.md"
        text = marked("task", key, f'result: "{title} came out."\n').replace('"Kept"', json.dumps(title)).replace("15:53:20Z", f"15:53:{second}Z")
        (folder / name).write_text(text, encoding="utf-8")
    shown = goals_show(plain, key, all_items=True).closed
    assert shown is not None
    assert (shown.title, shown.why) == (titles[1], f"{titles[1]} came out.")

    (folder / "20260314-1553-task-third.md").write_text(marked("task", key).replace("15:53:20Z", "15:53:21Z"), encoding="utf-8")
    names = [path.name for path in history_files(plain) if "third" in path.name or path.name.endswith(("alpha.md", "same-2.md"))]
    with pytest.raises(StrategyError) as refused:
        goals_show(plain, key, all_items=True)
    assert str(refused.value) == f"item {key} is in several history files of the same time: {', '.join(f'history/{name}' for name in sorted(names))}; read them"


def test_a_new_task_does_not_adopt_a_file(plain: Path) -> None:
    path = plain / ".legion/state/goals" / GOAL / "milestones" / REVIEW / "tasks/8.md"
    path.write_text("somebody else", encoding="utf-8")
    refuse(
        plain,
        "goals_write",
        "tasks/8.md already exists",
        action="add",
        item={"title": "New", "description": "Deliver it."},
        target={"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "8"},
    )


def marked(kind: str = "goal", identifier: str = GOAL, extra: str = "") -> str:
    return f'---\nlegion-history: 1\nkind: "{kind}"\nid: "{identifier}"\ntitle: "Kept"\noutcome: "done"\nclosed: "2026-03-14T15:53:20Z"\n{extra}---\n'


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("20260314-1553-goal-a.md", marked(extra="result: broken\n")),
        ("20260314-1553-task-a.md", marked()),
        ("renamed.md", marked()),
        ("20260314-1553-goal-a.md", marked(identifier="7")),
        ("20260314-1553-goal-a.md", marked().removesuffix("---\n")),
        ("20260314-1553-goal-a.md", marked().replace('15:53:20Z"', '15:53:20ZTBAD"')),
        ("20260314-1553-goal-a.md", marked().replace('T15:53:20Z"', '"')),
        ("20260314-1553-goal-a.md", marked().replace("2026-03-14T", "2026-02-30T")),
        ("20260314-1553-goal-a.md", marked(extra='finished: "2026-02-30T12:00:00Z"\n')),
    ],
    ids=["value", "kind", "name", "id", "no-end", "time-tail", "date-only", "closed-day", "finished-day"],
)
def test_a_damaged_history_file_is_a_problem(plain: Path, name: str, text: str) -> None:
    (plain / ".legion/state/history" / name).write_text(text, encoding="utf-8")
    report = goals_list(plain, all_items=True)
    assert [row.id for row in report.closed] == [CLOSED_GOAL]
    assert [problem.partition(":")[0] for problem in report.problems] == [f"history/{name}"]


def test_evidence_notes_are_not_history_items(plain: Path) -> None:
    folder = plain / ".legion/state/history"
    (folder / "goals-2026").mkdir()
    (folder / "goals-2026/20260314-1553-goal-a.md").write_text(marked(), encoding="utf-8")
    (folder / "20260314-1553-goal-own.md").write_text('---\nkind: "goal"\n---\nmy note\n', encoding="utf-8")
    (folder / "20260314-1553-goal-plain.md").write_bytes(b"\xff not text")
    # A checkout that turns line ends into CRLF still reads.
    # Only the header is read as text.
    (folder / "20260314-1553-goal-crlf.md").write_bytes(marked(extra='extra: "ignored"\n').replace("\n", "\r\n").encode() + b"\xff")

    report = goals_list(plain, all_items=True)

    assert report.problems == []
    assert [row.id for row in report.closed] == [CLOSED_GOAL, GOAL]


TABLE_HEAD = "| id | kind | title | parent | date | outcome | why | link |\n"


def row(identifier: str, kind: str, title: str, parent: str = "-", date: str = "2026-01-01", link: str = "-") -> str:
    return f"| {identifier} | {kind} | {title} | {parent} | {date} | done | private | {link} |\n"


def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []
    for method in ("read_bytes", "read_text"):
        real = getattr(Path, method)

        def read(self: Path, *args: Any, _real: Any = real, **options: Any) -> Any:
            if self.parent.name == "history":
                names.append(self.name)
            return _real(self, *args, **options)

        monkeypatch.setattr(Path, method, read)
    return names


def test_the_closed_list_holds_rows_and_files_newest_first(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = plain / ".legion/state/history"
    inside = "\n## Inside\n\n### Milestone: One\n\n> #### Task 9: quoted\n\n#### Task 1: a\n\n#### Task 2: b\n\n## Notes\n#### Task 4: unrelated\n"
    (folder / "20260314-1553-goal-a.md").write_text(marked() + inside, encoding="utf-8")
    (folder / "20260314-1553-milestone-b.md").write_text(marked("milestone").replace("15:53", "15:52") + "\n#### Task 1: a\n", encoding="utf-8")
    (folder / "20260314-1553-goal-damaged.md").write_text(marked(extra="result: broken\n"), encoding="utf-8")
    (folder / "odd.md").write_text(marked(), encoding="utf-8")
    (folder / "20260314-1553-goal-own.md").write_text("my note\n", encoding="utf-8")
    (folder / "goals-2025.md").write_text(row("first", "goal", "Same day") + row("second", "goal", "Same day") + row("legacy", "goal", "Same day as file", date="2026-03-14"), encoding="utf-8")
    names = opened(monkeypatch)

    closed = closed_list(plain, goals_list(plain), name="20260314-1553-goal-a.md")

    assert closed.opened is not None
    assert closed.opened.text is not None
    assert closed.milestones[GOAL].problems
    assert [(entry.id, entry.kind, entry.date, entry.inside) for entry in closed.items] == [
        (ITEM_THREE, "backlog", "2026-11-04", ""),
        (CLOSED_GOAL, "goal", "2026-11-01", ""),
        (GOAL, "goal", "2026-03-14", "1 milestone · 2 tasks"),
        (GOAL, "milestone", "2026-03-14", ""),
        ("legacy", "goal", "2026-03-14", ""),
        ("second", "goal", "2026-01-01", ""),
        ("first", "goal", "2026-01-01", ""),
    ]
    assert sorted(problem.partition(":")[0] for problem in closed.problems) == ["history/20260314-1553-goal-damaged.md", "history/backlog-2026.md", "history/odd.md"]
    assert sorted(names) == sorted(path.name for path in folder.glob("*.md"))
    assert "inside" not in closed.items[2].model_dump()


def test_the_outline_skips_closed_files_without_legacy_parents(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = plain / ".legion/state/history"
    (folder / "20260314-1553-goal-a.md").write_text(marked(), encoding="utf-8")
    (folder / "20260314-1553-task-damaged.md").write_bytes(b"---\nlegion-history: 9\n")
    (folder / "own.md").write_text("my note\n", encoding="utf-8")
    names = opened(monkeypatch)

    outline = history_outline(plain, goals_list(plain))

    assert outline[GOAL] == MilestoneHistory([], [])
    assert names == ["goals-2026.md"]


@pytest.mark.parametrize("closed_twin", [None, "row", "file", "unknown name"])
def test_the_outline_tells_equal_titles_apart(plain: Path, monkeypatch: pytest.MonkeyPatch, closed_twin: str | None) -> None:
    folder = plain / ".legion/state/history"
    title = stored(plain, f"goals/{GOAL}/goal.json")["title"]
    rows = row("a", "milestone", "Catalogue", title) + row("b", "milestone", "Catalogue", title) + row("c", "milestone", "Elsewhere", "Other")
    if closed_twin == "row":
        rows += row("d", "goal", title)
    (folder / "goals-2025.md").write_text(TABLE_HEAD + rows, encoding="utf-8")
    name = "20260314-1553-goal-a.md"
    (folder / name).write_text(marked().replace('"Kept"', json.dumps(title if closed_twin == "file" else "Kept")), encoding="utf-8")
    (folder / "20260314-1553-task-a.md").write_text(marked("task", f"{GOAL}/1"), encoding="utf-8")
    if closed_twin == "unknown name":
        (folder / "odd.md").write_text(marked().replace('"Kept"', json.dumps(title)), encoding="utf-8")
    names = opened(monkeypatch)

    history = history_outline(plain, goals_list(plain))[GOAL]

    expected = [] if closed_twin in ("row", "file") else ["Catalogue", "Catalogue"]
    assert history.done == expected
    assert bool(history.problems) == bool(closed_twin)
    # Check goal files and names without a known kind when a legacy parent is relevant.
    assert sorted(names) == [name, "backlog-2026.md", "goals-2025.md", "goals-2026.md", *(["odd.md"] if closed_twin == "unknown name" else [])]


def test_closed_list_opens_only_what_a_closed_item_names(plain: Path, tmp_path: Path) -> None:
    folder = plain / ".legion/state/history"
    (folder / "20260314-1553-goal-a.md").write_text(marked(), encoding="utf-8")
    (folder / "goals-2026").mkdir()
    note = b"an old note\r\n\r\n> ### Literal\r\n"
    (folder / "goals-2026/d001.md").write_bytes(note)
    (folder / "goals-2026/other.md").write_text("not listed\n", encoding="utf-8")
    (plain / "secret.md").write_text("secret", encoding="utf-8")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside/d002.md").write_text("secret", encoding="utf-8")
    make_link(folder / "linked", tmp_path / "outside")
    (folder / "goals-2026/bad.md").write_bytes(b"\xff")
    (folder / "other").mkdir()
    (folder / "other/d001.md").write_text("another note", encoding="utf-8")
    make_link(folder / "alias.md", folder / "goals-2026/d001.md")
    unsafe = ["goals-2026//d001.md", "goals-2026/./d001.md", "/goals-2026/d001.md", "C:/d001.md", "d001.md:other", r"goals-2026\d001.md", "../../../secret.md"]
    links = ["other/d001.md", "alias.md", "goals-2026/bad.md", "linked/d002.md", "gone.md", *unsafe]
    (folder / "goals-2025.md").write_text("".join(row(f"r{number}", "goal", "Old", link=link) for number, link in enumerate(links)), encoding="utf-8")
    for name, text in [
        ("20260314-1553-goal-a.md", marked().replace("\n", os.linesep)),
        ("goals-2026/d001.md", note.decode()),
        ("other/d001.md", "another note"),
    ]:
        opened_file = closed_list(plain, name=name).opened
        assert opened_file is not None
        assert opened_file.text == text
        assert opened_file.problem is None
    for name, reason in [
        ("goals-2026/other.md", "This file is no longer in the history."),
        ("goals-2025.md", "This file is no longer in the history."),
        ("", "This file is no longer in the history."),
        ("linked/d002.md", "links are not followed"),
        ("alias.md", "links are not followed"),
        *((name, "This old note cannot be opened here.") for name in unsafe),
        ("gone.md", "the file is missing"),
        ("goals-2026/bad.md", "can't decode"),
    ]:
        opened_file = closed_list(plain, name=name).opened
        assert opened_file is not None
        assert opened_file.text is None
        assert opened_file.problem is not None
        assert reason in opened_file.problem


def test_a_linked_history_folder_is_not_read(plain: Path, tmp_path: Path) -> None:
    folder = plain / ".legion/state/history"
    shutil.move(folder, tmp_path / "moved")
    make_link(folder, tmp_path / "moved")

    closed = closed_list(plain)

    assert closed.items == []
    assert closed.problems == ["history: links are not followed"]
    assert history_outline(plain, goals_list(plain))[GOAL] == MilestoneHistory([], ["history: links are not followed"])


def fail_replace(monkeypatch: pytest.MonkeyPatch, state: Path) -> None:
    # The history file is written; the next state file is not.
    real = Path.replace
    written: list[Path] = []

    def replace(self: Path, target: Any) -> Path:
        if Path(target).is_relative_to(state):
            if written:
                raise OSError("disk full")
            written.append(Path(target))
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)


def fail_unlink(monkeypatch: pytest.MonkeyPatch, state: Path) -> None:
    real = Path.unlink
    removed: list[Path] = []

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.is_relative_to(state) and self.suffix in (".json", ".md"):
            if removed:
                raise OSError("file in use")
            removed.append(self)
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


def fail_commit(monkeypatch: pytest.MonkeyPatch, _state: Path) -> None:
    real = _publishing.run_command

    def refuse_commit(command: str, arguments: list[str], **options: Any) -> Any:
        if "commit" in arguments:
            return RunResult(exit_code=1, output="", error="refused", timed_out=False)
        return real(command, arguments, **options)

    monkeypatch.setattr(_publishing, "run_command", refuse_commit)


def fail_record(monkeypatch: pytest.MonkeyPatch, _state: Path) -> None:
    def record(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(StrategySession, "record_write", record)


# The stopped-write rule of the read-tools reference, and nothing more than it says.
def follow_stopped_write(repo: Path, aside: Path) -> bool:
    state = repo / ".legion/state"
    message = goals_list(repo).interrupted
    assert message is not None
    tag = re.match(r"an earlier write was interrupted: (\w+)", message)
    assert tag is not None
    files = message.split("\nfiles: ")[1].split("\n")[0].split(", ")
    recipe = reference("read-tools.md").split("### Stopped write\n", 1)[1].split("\n### ", 1)[0]
    log, status, ls_tree, reset, checkout = re.findall(r"`(git [^`]+)`", recipe)

    def run(command: str) -> str:
        program, *arguments = shlex.split(command)
        result = run_command(program, arguments, cwd=repo)
        assert result.exit_code == 0, result.error
        return result.output

    committed = bool(run(log.replace("<tag>", tag[1])))
    if not committed:
        run(status)
        listed = shlex.join(files)
        known = run(ls_tree.replace("<listed files>", listed)).splitlines()
        aside.mkdir()
        for number, name in enumerate(files):
            if name not in known and (state / name).exists():
                shutil.move(state / name, aside / f"{number}-{Path(name).name}")
        run(reset.replace("<listed files>", listed))
        if known:
            run(checkout.replace("<files ls-tree printed>", shlex.join(known)))
    repair(repo, Stores(repo.parent), fixture_caller(repo.parent))
    return committed


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows Git path limit")
def test_a_stopped_finish_recovers_under_a_long_windows_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, task_file = make_long_windows_repo(tmp_path, monkeypatch)
    task = mcp_write(repo, "goals_write", **SMALL_INPUT, tags=goals_list(repo).tags)["item"]
    before = task_file.read_bytes()
    head = git(repo, "rev-parse", "HEAD")
    request = {"action": "move", "item": move_item(task, "done")}
    with monkeypatch.context() as patch:
        fail_commit(patch, repo / ".legion/state")
        failed, message = call(repo, "goals_write", {**request, "tags": goals_list(repo).tags})
    assert failed
    assert "could not be committed" in message
    assert git(repo, "rev-parse", "HEAD") == head
    staged = git(repo, "diff", "--cached", "--name-only", "--", ".legion/state").splitlines()
    assert task_file.relative_to(repo).as_posix() in staged
    assert not task_file.exists()

    assert not follow_stopped_write(repo, tmp_path / "aside")
    assert task_file.read_bytes() == before
    assert mcp_write(repo, "goals_write", **request, tags=goals_list(repo).tags)["outcome"] == "done"
    assert not task_file.exists()
    assert git(repo, "status", "--porcelain", "--untracked-files=all", "--", ".legion/state") == ""
    assert "core.longpaths" not in git(repo, "config", "--get-regexp", "^core[.]")


@pytest.mark.integration
def test_a_stopped_confirmed_finish_preserves_a_foreign_edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    state = repo / ".legion/state"
    request = force_finish(repo, "milestone")
    first = open_refusal(repo, request)
    first_call = {**request, "tags": first["tags"], "force": True, "why": "Optional."}
    head = git(repo, "rev-parse", "HEAD")
    edited = f"{FORCE_MILESTONE}/tasks/2.1.json"
    foreign = {**stored(repo, edited), "status": "done", "revision": 2, "result": "Checked by the other Guardian."}
    with monkeypatch.context() as edit:
        inject_once(edit, lambda: write_json(state / edited, foreign))
        with pytest.raises(StrategyError, match="nothing was committed"):
            force_write(repo, first_call)
    assert git(repo, "rev-parse", "HEAD") == head
    assert stored(repo, f"{FORCE_MILESTONE}/tasks/2.json")["status"] == "dropped"
    assert stored(repo, edited) == foreign

    saved = tmp_path / "foreign.json"
    shutil.copyfile(state / edited, saved)
    assert not follow_stopped_write(repo, tmp_path / "stopped")
    shutil.copyfile(saved, state / edited)
    assert stored(repo, f"{FORCE_MILESTONE}/tasks/2.json")["status"] == "active"
    refreshed = force_finish(repo, "milestone")
    second = open_refusal(repo, refreshed)
    assert [entry["key"] for entry in second["open"]] == [entry["key"] for entry in first["open"] if not entry["key"].endswith("/2.1")]

    # The Guardian takes the new refusal to the owner before sending this separate confirmation.
    answer = force_write(repo, {**refreshed, "tags": second["tags"], "force": True, "why": first_call["why"]})
    assert answer["dropped"] == [entry["key"] for entry in second["open"]]
    assert stored(repo, edited) == foreign


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["private", "shared"])
@pytest.mark.parametrize("action", ["drop", "pick-up"])
@pytest.mark.parametrize(
    ("stop", "failure"),
    [(fail_replace, "disk full"), (fail_unlink, "file in use"), (fail_commit, "could not be committed; check Git, then follow Stopped write"), (fail_record, "disk full")],
    ids=["after-the-first-file", "during-the-removal", "failed-commit", "after-the-commit"],
)
def test_a_stopped_removal_loses_nothing(mode: Mode, action: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: Callable[[pytest.MonkeyPatch, Path], None], failure: str) -> None:
    repo = make_repo(tmp_path, mode, monkeypatch)
    state, owner = repo / ".legion/state", owner_of(repo, mode)
    folder = state / "goals" / GOAL / "milestones" / REVIEW
    if action == "drop":
        write_json(state / "goals/order.json", [GOAL, SIDE])
        write_json(state / "goals" / SIDE / "milestones" / OTHER / "milestone.json", item(OTHER, "Chores", "done", goalId=SIDE))
        folder = state / "goals" / SIDE / "milestones" / REVIEW
        write_json(folder / "milestone.json", item(REVIEW, "Review", "done", goalId=SIDE))
        write_json(folder / "tasks/1.json", item("1", "Read it", "done", goalId=SIDE, milestoneId=REVIEW, result="Read twice."))
    else:
        write_json(folder / "tasks/1.json", item("1", "Read it", "done", goalId=GOAL, milestoneId=REVIEW, result="Read twice."))
    (folder / "milestone.md").write_text("> Review it all.\n", encoding="utf-8")
    (folder / "tasks/1.md").write_text("> Read every page.\n", encoding="utf-8")
    (state / "backlog" / f"{ITEM_ONE}.md").write_text("> Parked words.\n", encoding="utf-8")
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Words")
    goals_list(repo)
    title = stored(repo, f"goals/{SIDE}/goal.json" if action == "drop" else f"backlog/{ITEM_ONE}.json")["title"]
    expected = f'goals: drop "{title}"' if action == "drop" else f'backlog: pick up "{title}"'
    # An earlier write of the same subject must not pass for this one.
    git(owner, "commit", "--quiet", "--allow-empty", "-m", expected, "-m", "Legion-Tag: 0000000001")

    def send() -> tuple[str, dict[str, Any]]:
        if action == "drop":
            current = stored(repo, f"goals/{SIDE}/goal.json")
            payload = {"id": current["id"], "revision": current["revision"], "status": "dropped"}
            return "goals_write", {"action": "move", "item": payload, "why": "gone", "target": {"kind": "goal"}, "tags": goals_show(repo, SIDE).tags | goals_list(repo).tags}
        target = {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "5", "description": "Deliver it."}
        tags = goals_show(repo, GOAL).tags | backlog_list(repo).tags | backlog_show(repo, ITEM_ONE).tags
        return "backlog_write", {"action": "pick_up", "item": stored(repo, f"backlog/{ITEM_ONE}.json"), "target": target, "tags": tags}

    tool, arguments = send()
    with monkeypatch.context() as patch:
        stop(patch, state)
        failed, message = call(repo, tool, arguments)
    assert failed
    assert failure in message

    committed = follow_stopped_write(repo, tmp_path / "aside")
    assert committed == (stop is fail_record)
    if not committed:
        tool, arguments = send()
        mcp_write(repo, tool, **arguments)

    assert subject(owner) == expected
    if action == "drop":
        text = only_file(repo)
        for part in ("> Review it all.", "> Read every page.", 'result: "Read twice."', 'reason: "gone"'):
            assert part in text
        assert not folder.exists()
    else:
        assert (folder / "tasks/5.md").read_text(encoding="utf-8").startswith("> Parked words.\n\nPicked up from the backlog")
        assert not (state / "backlog" / f"{ITEM_ONE}.json").exists()
        assert not (state / "backlog" / f"{ITEM_ONE}.md").exists()
    assert git(state, "status", "--porcelain", "--untracked-files=all", "--", ".") == ""


@pytest.mark.parametrize(
    ("action", "more"),
    [("move", {"why": "done"}), ("pick_up", {"target": {"kind": "goal", "description": "Deliver it."}})],
    ids=["drop", "pick-up"],
)
def test_a_companion_that_is_not_text_stops_the_removal(plain: Path, action: str, more: dict[str, Any]) -> None:
    (plain / ".legion/state/backlog" / f"{ITEM_ONE}.md").write_bytes(b"\xff")
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    refuse(plain, "backlog_write", f"backlog/{ITEM_ONE}.md is not UTF-8 text", action=action, item=move_item(source, "dropped") if action == "move" else source, **more)


@pytest.mark.integration
@pytest.mark.parametrize("companion", ["never", "deleted", "staged"])
@pytest.mark.parametrize("removal", ["pick-up", "goal-drop", "backlog-drop"])
def test_a_missing_companion_is_refused_only_when_git_has_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, removal: str, companion: str) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    state = repo / ".legion/state"
    if removal == "goal-drop":
        write_json(state / "goals" / SIDE / "milestones" / OTHER / "milestone.json", item(OTHER, "Chores", "done", goalId=SIDE))
        path = state / "goals" / SIDE / "milestones" / REVIEW / "tasks/1.md"
        record = state / "goals" / SIDE / "goal.json"
        write_json(path.parents[1] / "milestone.json", item(REVIEW, "Review", "done", goalId=SIDE))
        write_json(path.with_suffix(".json"), item("1", "Read it", "done", goalId=SIDE, milestoneId=REVIEW, result="Read."))
    else:
        path = state / "backlog" / f"{ITEM_ONE}.md"
        record = path.with_suffix(".json")
    if companion == "deleted":
        path.write_text("> ORIGINAL\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Words")
    goals_list(repo)
    if companion == "staged":
        path.write_text("> ORIGINAL\n", encoding="utf-8")
        git(repo, "add", "-A")
    path.unlink(missing_ok=True)
    current = stored(repo, record.relative_to(state).as_posix())
    tags = goals_show(repo, SIDE).tags | backlog_list(repo).tags | goals_list(repo).tags
    if removal == "pick-up":
        arguments = {"action": "pick_up", "item": current, "target": {"kind": "goal", "description": "Deliver it."}}
        tool = "backlog_write"
    elif removal == "goal-drop":
        arguments = {"action": "move", "item": move_item(current, "dropped"), "why": "kept"}
        tool = "goals_write"
    else:
        arguments = {"action": "move", "item": move_item(current, "dropped"), "why": "not needed"}
        tool = "backlog_write"
    before = git(repo, "rev-parse", "HEAD")

    failed, message = call(repo, tool, {**arguments, "tags": tags})

    if companion == "never":
        assert not failed, message
        assert not record.exists()
        return
    assert failed
    name = path.relative_to(state).as_posix()
    assert message.endswith(f"commit or {'restore' if companion == 'deleted' else 'unstage'} {name} first")
    assert record.exists()
    assert git(repo, "rev-parse", "HEAD") == before
