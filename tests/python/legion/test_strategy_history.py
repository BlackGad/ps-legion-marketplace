# The history file of a removed item: written by the real planner and file writer, read back with list and show.

import json
import re
import shutil
from collections.abc import Callable
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

import pytest
from launch_fakes import fixture_caller
from legion.core._run import RunResult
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
from strategy_fixtures import (
    CLOSED_GOAL,
    GOAL,
    ITEM_ONE,
    ITEM_THREE,
    REVIEW,
    item,
    write_json,
)
from test_strategy_writes import (
    Mode,
    act,
    call,
    git,
    mcp_write,
    make_repo,
    owner_of,
    plain_repo,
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


def close(repo: Path, current: dict[str, Any], why: str, **target: str) -> dict[str, Any]:
    payload = {name: value for name, value in current.items() if name in ("id", "revision", "goalId", "milestoneId")}
    return write(repo, "goals_write", action="close", item=payload, why=why, **({"target": target} if target else {}))


def test_history_file_tells_the_whole_story(plain: Path) -> None:
    milestone = add(plain, "milestone", "Move the shop", "Move everything.\n\nKeep old orders.", goalId=GOAL)
    target = {"goalId": GOAL, "milestoneId": milestone["id"]}
    milestone = write(plain, "goals_write", action="set", item={**milestone, "external": {"provider": "github", "id": "142"}}, target={"kind": "milestone"})["item"]
    orders = add(plain, "task", "Copy the orders", "Keep every old order.", number="1", **target)
    drafts = add(plain, "task", "Copy the drafts", number="2", **target)
    add(plain, "task", "Tell the customers", "A short mail.", number="3", **target)
    move(plain, orders, "done", result=RESULT)
    move(plain, drafts, "dropped", why="The owner does not need the drafts.")

    move(plain, milestone, "dropped", why="The owner stopped the move.")

    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "TIME", only_file(plain))
    key = milestone["id"]
    assert (
        text
        == f'''---
legion-history: 1
kind: "milestone"
id: "{key}"
title: "Move the shop"
outcome: "dropped"
finished: "TIME"
description: "Deliver Move the shop."
reason: "The owner stopped the move."
tracker: {{"provider": "github", "id": "142"}}
closed: "TIME"
parent: "Build docs"
---

# Move the shop

## Owner's words

> Move everything.
>
> Keep old orders.

## Inside

#### Task 1: Copy the orders

- id: "{key}/1"
- outcome: "done"
- finished: "TIME"
- description: "Deliver Copy the orders."
- result: "All drafts are in the new shop.\\nCompared the counts."

> Keep every old order.

#### Task 2: Copy the drafts

- id: "{key}/2"
- outcome: "dropped"
- finished: "TIME"
- description: "Deliver Copy the drafts."
- reason: "The owner does not need the drafts."

> not recorded

#### Task 3: Tell the customers

- id: "{key}/3"
- status: "planned"
- description: "Deliver Tell the customers."

> A short mail.
'''
    )
    [path] = history_files(plain)
    [row] = [row for row in goals_list(plain, all_items=True).closed if row.id == key]
    assert (row.kind, row.outcome, row.why, row.parent, row.file) == ("milestone", "dropped", "The owner stopped the move.", "Build docs", f"history/{path.name}")
    assert goals_show(plain, key, all_items=True).closed == row
    assert not (plain / ".legion/state/goals" / GOAL / "milestones" / key).exists()


def test_a_goal_drop_tells_the_reason_and_close_links_the_note(plain: Path) -> None:
    dropped = add(plain, "goal", "Old shop", "Take the old shop offline.")
    move(plain, dropped, "dropped", why="Kept after all.")
    finished = add(plain, "goal", "New shop", "Open the new shop.")
    done = move(plain, finished, "done", result="It is open.")["item"]
    note = plain / ".legion/state/history/goals-2026/shop.md"
    note.parent.mkdir()
    note.write_text("evidence\n", encoding="utf-8")
    close(plain, done, "The owner saw it.", historyFile="goals-2026/shop.md")

    closed = {row.title: row for row in goals_list(plain, all_items=True).closed}
    assert (closed["Old shop"].outcome, closed["Old shop"].why) == ("dropped", "Kept after all.")
    assert (closed["New shop"].outcome, closed["New shop"].why) == ("done", "It is open.")
    text = (plain / ".legion/state" / str(closed["New shop"].file)).read_text(encoding="utf-8")
    assert "## Closing note\n\n> The owner saw it.\n\n## Evidence\n\n- [goals-2026/shop.md](<goals-2026/shop.md>)\n" in text
    assert "## Inside" not in text


def test_history_values_survive_the_round_trip(plain: Path) -> None:
    words = '---\n# Not a heading\nkind: "goal"\n---'
    result = 'First "line"\u2028same | line\n---\nlast'
    milestone = add(plain, "milestone", 'A "quoted" | title', words, goalId=GOAL)
    # A companion somebody wrote by hand is quoted line by line.
    by_hand = add(plain, "task", "By hand", number="1", goalId=GOAL, milestoneId=milestone["id"])
    move(plain, by_hand, "done", result="Written.")
    folder = plain / ".legion/state/goals" / GOAL / "milestones" / milestone["id"]
    (folder / "tasks/1.md").write_bytes(b'---\r\n# Own\r\n\r\nkind: "goal"\r\n')
    done = move(plain, milestone, "done", result=result)["item"]
    assert done["result"] == result

    close(plain, done, result, historyFile="goals-2026.md")

    text = only_file(plain)
    header = dict(line.split(": ", 1) for line in text.split("\n---\n", 1)[0].split("\n")[1:])
    assert json.loads(header["result"]) == result
    assert '## Owner\'s words\n\n> ---\n> # Not a heading\n> kind: "goal"\n> ---\n' in text
    assert "## Closing note" not in text
    assert '\n\n> ---\n> # Own\n>\n> kind: "goal"\n' in text
    [row] = [row for row in goals_list(plain, all_items=True).closed if row.id == done["id"]]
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
        write(plain, "backlog_write", action="close", item=entry, why="not needed")

    assert [path.name for path in history_files(plain)] == [
        "20260314-1553-backlog-compare-the-three-hosts-that-k.md",
        "20260314-1553-backlog-fix-a-b-c-2.md",
        "20260314-1553-backlog-fix-a-b-c.md",
        "20260314-1553-backlog.md",
    ]
    assert sorted(row.title for row in backlog_list(plain, all_items=True).closed if row.file) == sorted(titles)


def test_old_rows_and_new_files_read_together(plain: Path) -> None:
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    write(plain, "backlog_write", action="close", item=source, why="not\nneeded")

    closed = backlog_list(plain, all_items=True).closed
    assert [(row.id, row.outcome, row.why) for row in closed] == [(ITEM_THREE, "removed", "not needed"), (ITEM_ONE, "removed", "not needed")]
    assert closed[0].file is None
    assert backlog_show(plain, ITEM_ONE, all_items=True).closed == [closed[1]]
    old = goals_show(plain, CLOSED_GOAL, all_items=True).closed
    assert old is not None
    assert old.file == "history/goals-2026/d001.md"
    text = only_file(plain)
    assert 'origin: "Build docs"\nparkedBecause: "too big"' in text
    assert goals_list(plain).closed == []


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
    ],
    ids=["value", "kind", "name", "id", "no-end"],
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
    (folder / "20260314-1553-goal-crlf.md").write_bytes(marked(extra='extra: "ignored"\n').replace("\n", "\r\n").encode())

    report = goals_list(plain, all_items=True)

    assert report.problems == []
    assert [row.id for row in report.closed] == [CLOSED_GOAL, GOAL]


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
        if self.is_relative_to(state / "goals"):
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


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["private", "shared"])
@pytest.mark.parametrize(
    "stop",
    [fail_replace, fail_unlink, fail_commit, fail_record],
    ids=["after-the-history-file", "during-the-removal", "failed-commit", "after-the-commit"],
)
def test_a_stopped_removal_loses_nothing(mode: Mode, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: Callable[[pytest.MonkeyPatch, Path], None]) -> None:
    repo = make_repo(tmp_path, mode, monkeypatch)
    state, owner = repo / ".legion/state", owner_of(repo, mode)
    folder = state / "goals" / GOAL / "milestones" / REVIEW
    (folder / "milestone.md").write_text("> Review it all.\n", encoding="utf-8")
    (folder / "tasks/1.md").write_text("> Read every page.\n", encoding="utf-8")
    write_json(folder / "tasks/1.json", item("1", "Read it", "done", goalId=GOAL, milestoneId=REVIEW, result="Read twice."))
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Words")
    goals_list(repo)

    def drop() -> dict[str, Any]:
        current = stored(repo, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")
        payload = {"id": current["id"], "revision": current["revision"], "status": "dropped"}
        return {"action": "move", "item": payload, "why": "gone", "target": {"kind": "milestone"}, "tags": goals_show(repo, GOAL).tags}

    with monkeypatch.context() as patch:
        stop(patch, state)
        failed, message = call(repo, "goals_write", drop())
        assert failed, message

    # The documented way. Committed: it is done. Otherwise: set the new file aside, bring the listed files back.
    committed = subject(owner).startswith("goals: drop ")
    if not committed:
        if stop is fail_unlink:
            assert not (folder / "milestone.json").exists()
        for number, path in enumerate(history_files(repo)):
            shutil.move(path, tmp_path / f"aside-{number}.md")
        git(state, "reset", "--quiet", "HEAD", "--", ".")
        git(state, "checkout", "--quiet", "HEAD", "--", ".")
    repair(repo, Stores(repo.parent), fixture_caller(repo.parent))
    if not committed:
        mcp_write(repo, "goals_write", **drop())

    text = only_file(repo)
    for part in ("> Review it all.", "> Read every page.", 'result: "Read twice."', 'reason: "gone"'):
        assert part in text
    assert not folder.exists()
    assert git(state, "status", "--porcelain", "--untracked-files=all", "--", ".") == ""


def test_a_companion_that_is_not_text_stops_the_removal(plain: Path) -> None:
    (plain / ".legion/state/backlog" / f"{ITEM_ONE}.md").write_bytes(b"\xff")
    with pytest.raises(StrategyError, match=rf"backlog/{ITEM_ONE}\.md is not UTF-8 text"):
        act(plain, "backlog_write", action="close", item=stored(plain, f"backlog/{ITEM_ONE}.json"), why="done")
    assert history_files(plain) == []
