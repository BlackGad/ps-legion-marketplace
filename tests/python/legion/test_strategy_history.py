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
    call,
    git,
    mcp_write,
    make_repo,
    move_item,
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


def test_a_dropped_item_keeps_what_it_waited_on(plain: Path) -> None:
    goal = add(plain, "goal", "Waiting goal", "Wait for it.")
    goal = move(plain, move(plain, goal, "active")["item"], "waiting", waitingOn="CI of the goal")["item"]
    milestone = add(plain, "milestone", "Waiting milestone", "Wait for it.", goalId=GOAL)
    target = {"goalId": GOAL, "milestoneId": milestone["id"]}
    alone = add(plain, "task", "Closed alone", number="1", **target)
    inside = add(plain, "task", "Closed inside", number="2", **target)
    for task, reason in ((alone, "CI of task one"), (inside, "CI of task two")):
        waiting = move(plain, move(plain, task, "active")["item"], "waiting", waitingOn=reason)["item"]
        dropped = move(plain, waiting, "dropped", why="stop")["item"]
        assert dropped["waitingOn"] == reason
        if task is alone:
            close(plain, dropped, "not needed")
    milestone = move(plain, move(plain, milestone, "active")["item"], "waiting", waitingOn="CI of the milestone")["item"]
    move(plain, milestone, "dropped", why="stop")
    move(plain, goal, "dropped", why="stop")

    texts = {path.name.split("-", 2)[2]: path.read_text(encoding="utf-8") for path in history_files(plain)}
    for name, reason in (("task-closed-alone.md", "CI of task one"), ("milestone-waiting-milestone.md", "CI of the milestone"), ("goal-waiting-goal.md", "CI of the goal")):
        assert f'waitingOn: "{reason}"' in texts[name]
        assert 'reason: "stop"' in texts[name]
    assert '- waitingOn: "CI of task two"\n' in texts["milestone-waiting-milestone.md"]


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
def test_a_reused_task_number_shows_the_newest(plain: Path, monkeypatch: pytest.MonkeyPatch, titles: tuple[str, str]) -> None:
    seconds = [20]

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> "Clock":
            return cls(2026, 3, 14, 15, 53, seconds[0], tzinfo=tz)

    monkeypatch.setattr(_planned_change, "datetime", Clock)
    milestone = add(plain, "milestone", "Reuse", "Use it twice.", goalId=GOAL)
    target = {"goalId": GOAL, "milestoneId": milestone["id"]}
    key = f"{milestone['id']}/8"

    def finish(title: str) -> None:
        task = add(plain, "task", title, number="8", **target)
        close(plain, move(plain, task, "done", result=f"{title} came out.")["item"], "kept")

    finish(titles[0])
    seconds[0] = 21
    finish(titles[1])
    shown = goals_show(plain, key, all_items=True).closed
    assert shown is not None
    assert (shown.title, shown.why) == (titles[1], f"{titles[1]} came out.")

    finish("Third")  # The same second as the second one: the order cannot be known.
    names = [path.name for path in history_files(plain) if "third" in path.name or path.name.endswith(("alpha.md", "same-2.md"))]
    with pytest.raises(StrategyError) as refused:
        goals_show(plain, key, all_items=True)
    assert str(refused.value) == f"item {key} is in several history files of the same time: {', '.join(f'history/{name}' for name in sorted(names))}; read them"


@pytest.mark.parametrize("extension", ["md", "json"])
def test_a_new_task_does_not_adopt_a_file(plain: Path, extension: str) -> None:
    path = plain / ".legion/state/goals" / GOAL / "milestones" / REVIEW / "tasks" / f"8.{extension}"
    path.write_text("somebody else", encoding="utf-8")
    refuse(
        plain,
        "goals_write",
        "task 8 already exists" if extension == "json" else "tasks/8.md already exists",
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
    ],
    ids=["value", "kind", "name", "id", "no-end", "time-tail", "date-only"],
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
    committed = bool(git(state, "log", "--format=%H", f"--grep=^Legion-Tag: {tag[1]}$"))
    if not committed:
        known = git(state, "ls-tree", "-r", "--name-only", "HEAD", "--", *files).splitlines()
        aside.mkdir()
        for number, name in enumerate(files):
            if name not in known and (state / name).exists():
                shutil.move(state / name, aside / f"{number}-{Path(name).name}")
        git(state, "reset", "--quiet", "HEAD", "--", *files)
        git(state, "checkout", "--quiet", "HEAD", "--", *known)
    repair(repo, Stores(repo.parent), fixture_caller(repo.parent))
    return committed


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
    (folder / "milestone.md").write_text("> Review it all.\n", encoding="utf-8")
    (folder / "tasks/1.md").write_text("> Read every page.\n", encoding="utf-8")
    write_json(folder / "tasks/1.json", item("1", "Read it", "done", goalId=GOAL, milestoneId=REVIEW, result="Read twice."))
    (state / "backlog" / f"{ITEM_ONE}.md").write_text("> Parked words.\n", encoding="utf-8")
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Words")
    goals_list(repo)
    title = "Review" if action == "drop" else stored(repo, f"backlog/{ITEM_ONE}.json")["title"]
    expected = f'goals: drop "{title}"' if action == "drop" else f'backlog: pick up "{title}"'
    # An earlier write of the same subject must not pass for this one.
    git(owner, "commit", "--quiet", "--allow-empty", "-m", expected, "-m", "Legion-Tag: 0000000001")

    def send() -> tuple[str, dict[str, Any]]:
        if action == "drop":
            current = stored(repo, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")
            payload = {"id": current["id"], "revision": current["revision"], "status": "dropped"}
            return "goals_write", {"action": "move", "item": payload, "why": "gone", "target": {"kind": "milestone"}, "tags": goals_show(repo, GOAL).tags}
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
    [("close", {"why": "done"}), ("pick_up", {"target": {"kind": "goal", "description": "Deliver it."}})],
    ids=["close", "pick-up"],
)
def test_a_companion_that_is_not_text_stops_the_removal(plain: Path, action: str, more: dict[str, Any]) -> None:
    (plain / ".legion/state/backlog" / f"{ITEM_ONE}.md").write_bytes(b"\xff")
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    refuse(plain, "backlog_write", f"backlog/{ITEM_ONE}.md is not UTF-8 text", action=action, item=source, **more)


@pytest.mark.integration
@pytest.mark.parametrize("companion", ["never", "deleted", "staged"])
@pytest.mark.parametrize("removal", ["pick-up", "task-close", "backlog-close"])
def test_a_missing_companion_is_refused_only_when_git_has_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, removal: str, companion: str) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    state = repo / ".legion/state"
    if removal == "task-close":
        path = state / "goals" / GOAL / "milestones" / REVIEW / "tasks/1.md"
        record = path.with_suffix(".json")
        write_json(record, item("1", "Read it", "done", goalId=GOAL, milestoneId=REVIEW, result="Read."))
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
    tags = goals_show(repo, GOAL).tags | backlog_list(repo).tags | goals_list(repo).tags
    if removal == "pick-up":
        arguments = {"action": "pick_up", "item": current, "target": {"kind": "goal", "description": "Deliver it."}}
        tool = "backlog_write"
    elif removal == "task-close":
        payload = {name: current[name] for name in ("id", "revision", "goalId", "milestoneId")}
        arguments = {"action": "close", "item": payload, "why": "kept"}
        tool = "goals_write"
    else:
        arguments = {"action": "close", "item": current, "why": "not needed"}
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
