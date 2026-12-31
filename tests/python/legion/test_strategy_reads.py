import json
import shutil
from pathlib import Path

import pytest
from app_fakes import make_link
from cli_runner import run
from strategy_fixtures import (
    SMALL_GOAL,
    SMALL_MILESTONE,
    seed_small_request,
    CLOSED_GOAL,
    DOCS,
    GOAL,
    ITEM_ONE,
    ITEM_THREE,
    ITEM_TWO,
    OTHER,
    POLISH,
    REVIEW,
    SIDE,
    history,
    item,
    seed,
    track_scaffold,
    write_json,
    write_tasks,
)

from legion.services import strategy
from legion.services.strategy import _read
from legion.services.strategy._read import StrategyError, goals_show
from legion.services.strategy._write_models import Place


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.chdir(folder)
    track_scaffold(folder)
    return folder


def command(capsys: pytest.CaptureFixture[str], *words: str) -> tuple[int, str, str]:
    code = run(["--home", str(Path.cwd().parent / "home"), *words])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def tree(root: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize(
    ("source", "keys", "more"),
    [
        ("parent", ["5", "4", "3", "2", "1"], 1),
        ("finish-parent", [DOCS], 0),
        ("only-waiting", [], 0),
        ("started", [SIDE, GOAL, DOCS, f"{SMALL_MILESTONE}/7", OTHER], 0),
        ("planned", [GOAL, SIDE, DOCS, f"{SMALL_MILESTONE}/7"], 0),
        ("backlog", [ITEM_TWO, ITEM_ONE], 0),
        ("none", [], 0),
    ],
)
def test_next_follows_the_owners_order(tmp_path: Path, source: str, keys: list[str], more: int) -> None:
    state = tmp_path / ".legion/state"
    parent = None
    if source in ("started", "planned"):
        seed_small_request(tmp_path, status="paused" if source == "started" else "planned")
        status = "paused" if source == "started" else "planned"
        write_json(state / f"goals/{SMALL_GOAL}/milestones/{DOCS}/milestone.json", item(DOCS, "Guide", status, goalId=SMALL_GOAL))
        for key in (SIDE, GOAL):
            write_json(state / f"goals/{key}/goal.json", item(key, "Shop", "planned"))
        write_json(state / "goals/order.json", [GOAL, SIDE])
        if source == "started":
            write_json(state / f"goals/{OTHER}/goal.json", item(OTHER, "Open the shop", "active"))
            for key, date in [(GOAL, "2026-11-02"), (SIDE, "2026-11-03")]:
                folder = state / f"goals/{key}/milestones/{REVIEW}"
                write_json(folder / "milestone.json", item(REVIEW, "Review", "planned", goalId=key))
                for number, day in [("1", date), ("2", "2026-11-01")]:
                    write_json(
                        folder / f"tasks/{number}.json",
                        item(number, "Check", "paused", goalId=key, milestoneId=REVIEW, pausedAt=f"{day}T10:00:00Z", pauseNote=f"Resume check {number}."),
                    )
    elif source in ("parent", "finish-parent", "only-waiting"):
        write_json(state / f"goals/{GOAL}/goal.json", item(GOAL, "Shop", "active"))
        folder = state / f"goals/{GOAL}/milestones/{DOCS}"
        write_json(folder / "milestone.json", item(DOCS, "Guide", "active", goalId=GOAL))
        siblings = [(str(n), "Check", "planned", None) for n in (5, 4, 3, 2, 1, 7)]
        waiting = [("8", "Review", "waiting", "The reviewer")]
        write_tasks(folder, GOAL, DOCS, [("6", "Draft", "done", None), *(siblings + waiting if source == "parent" else waiting if source == "only-waiting" else [])])
        parent = Place(state, "task", GOAL, DOCS, "6")
        if source != "finish-parent":
            keys = [f"{DOCS}/{key}" for key in keys]
    elif source == "backlog":
        for key in (ITEM_ONE, ITEM_TWO):
            write_json(state / f"backlog/{key}.json", item(key, "Idea", "open", origin="Owner", reason="Later"))
        write_json(state / "backlog/order.json", [ITEM_TWO, ITEM_ONE])
    result = _read.what_next(_read.goals_list(tmp_path), _read.backlog_list(tmp_path), parent)
    assert (result["from"], [item["key"] for item in result["items"]], result["more"]) == ("parent" if source == "only-waiting" else source, keys, more)
    if source in ("parent", "only-waiting"):
        assert result["waiting"] == [{"key": f"{DOCS}/8", "title": "Review", "waitingOn": "The reviewer"}]
    if source == "started":
        assert [item.get("pauseNote") for item in result["items"][:2]] == ["Resume check 1.", "Resume check 1."]


def test_waiting_work_and_its_children_are_not_proposed(tmp_path: Path) -> None:
    state = tmp_path / ".legion/state"
    folder = state / f"goals/{GOAL}"
    write_json(folder / "goal.json", item(GOAL, "Shop", "planned"))
    milestone = folder / f"milestones/{DOCS}"
    write_json(milestone / "milestone.json", item(DOCS, "Guide", "waiting", waitingOn="Approval", goalId=GOAL))
    write_tasks(milestone, GOAL, DOCS, [("1", "Draft", "active", None), ("2", "Review", "waiting", "Reviewer")])
    goals, backlog = _read.goals_list(tmp_path), _read.backlog_list(tmp_path)
    result = _read.what_next(goals, backlog)
    assert (result["from"], result["items"]) == ("none", [])
    assert [(item["key"], item["waitingOn"]) for item in result["waiting"]] == [(DOCS, "Approval"), (f"{DOCS}/2", "Reviewer")]
    assert _read.what_next(goals, backlog, Place(state, "task", GOAL, DOCS, "3"))["items"] == []
    write_json(folder / "goal.json", item(GOAL, "Shop", "waiting", waitingOn="Parts"))
    result = _read.what_next(_read.goals_list(tmp_path), backlog)
    assert (result["from"], result["items"]) == ("none", [])
    assert [item["key"] for item in result["waiting"]] == [GOAL, DOCS, f"{DOCS}/2"]


def test_show_loads_every_started_milestone(tmp_path: Path) -> None:
    seed(tmp_path)
    folder = tmp_path / f".legion/state/goals/{GOAL}/milestones/{REVIEW}"
    write_json(folder / "milestone.json", item(REVIEW, "Review", "waiting", waitingOn="Reviewer", goalId=GOAL))
    report, _ = goals_show(tmp_path, GOAL)
    assert report.goal
    assert [(m.id, m.queue, len(m.tasks or [])) for m in (report.goal.milestones or [])[:2]] == [(DOCS, "current", 4), (REVIEW, "current", 1)]


def test_next_skips_blocked_branches_and_keeps_the_newest_nested_pause(tmp_path: Path) -> None:
    state = tmp_path / ".legion/state"
    folder = state / f"goals/{GOAL}"
    write_json(folder / "goal.json", item(GOAL, "Shop", "active"))
    write_json(state / f"goals/{SIDE}/goal.json", item(SIDE, "Poland", "planned"))
    payment, orders = (folder / "milestones" / identifier for identifier in (DOCS, REVIEW))
    write_json(payment / "milestone.json", item(DOCS, "Payment", "active", goalId=GOAL))
    write_tasks(payment, GOAL, DOCS, [("1", "Refunds", "waiting", "Bank")])
    backlog = _read.backlog_list(tmp_path)
    result = _read.what_next(_read.goals_list(tmp_path), backlog)
    assert (result["from"], [row["key"] for row in result["items"]]) == ("planned", [SIDE])

    finished = Place(state, "milestone", GOAL, id=OTHER)
    write_json(orders / "milestone.json", item(REVIEW, "Orders", "paused", goalId=GOAL, pauseNote="An older line."))
    write_json(orders / "tasks/1.json", item("1", "Card", "paused", goalId=GOAL, milestoneId=REVIEW, pauseNote="Check refunds.", pausedAt="2026-11-05T10:00:00Z"))
    goals = _read.goals_list(tmp_path)
    result = _read.what_next(goals, backlog, finished)
    assert (result["from"], [(row["key"], row.get("pauseNote")) for row in result["items"]]) == ("parent", [(REVIEW, "Check refunds.")])


def test_next_limits_waiting_and_counts_the_rest(tmp_path: Path) -> None:
    for number in range(7):
        identifier = f"20261105-100000-{number:04x}"
        write_json(tmp_path / f".legion/state/goals/{identifier}/goal.json", item(identifier, f"Shop {number}", "waiting", waitingOn="Bank"))
    result = _read.what_next(_read.goals_list(tmp_path), _read.backlog_list(tmp_path))
    assert [row["title"] for row in result["waiting"]] == [f"Shop {number}" for number in range(5)]
    assert result["waitingMore"] == 2


def test_show_includes_a_goal_and_milestone_pause_line(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = repo / f".legion/state/goals/{GOAL}"
    write_json(folder / "goal.json", item(GOAL, "Shop", "paused", pauseNote="Return to rollout."))
    write_json(folder / f"milestones/{DOCS}/milestone.json", item(DOCS, "Payment", "paused", goalId=GOAL, pauseNote="Check refunds."))
    code, out, err = command(capsys, "goals", "show", GOAL)
    assert (code, err) == (0, "")
    assert "Return to rollout." in out
    assert "Check refunds." in out


@pytest.mark.parametrize("tool", ["goals", "backlog"])
@pytest.mark.parametrize("partial", [False, True])
def test_strategy_commands_give_one_setup_line_without_usable_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, partial: bool) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    if partial:
        (folder / ".legion").mkdir()
    code, out, err = command(capsys, tool, "list")
    assert code == 1
    assert out == ""
    assert (folder / ".legion").exists() is partial
    assert err.splitlines() == ["Error: This folder has no usable .legion setup. In a Git repository, legion repository setup creates it."]


def test_strategy_json_answers_preserve_each_payload(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(repo)
    cases = [
        (["goals", "list"], strategy.goals_list(repo)),
        (["goals", "show", GOAL], strategy.goals_show(repo, GOAL)),
        (["backlog", "list"], strategy.backlog_list(repo)),
        (["backlog", "show", ITEM_ONE], strategy.backlog_show(repo, ITEM_ONE)),
    ]
    for words, report in cases:
        code, out, err = command(capsys, *words, "--json")
        assert (code, err) == (0, "")
        assert json.loads(out) == {"ok": True, "data": report.model_dump(mode="json", by_alias=True), "warnings": [], "error": None}


def test_list_shows_work_without_a_parent(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed_small_request(repo)
    milestones = state / "goals" / SMALL_GOAL / "milestones"
    write_json(milestones / DOCS / "milestone.json", item(DOCS, "Publish the guide", "active", goalId=SMALL_GOAL, stage="Rethink"))
    write_json(state / "goals/order.json", [SMALL_GOAL])
    data = json.loads(command(capsys, "goals", "list", "--json")[1])["data"]
    assert (data["goals"], data["goalOrder"]) == ([], [])
    assert data["counts"] == {"goal": 0, "milestone": 1, "task": 1}
    assert [milestone["id"] for milestone in data["milestones"]] == [DOCS]
    assert [task["id"] for task in data["tasks"]] == ["7"]
    text = command(capsys, "goals", "list")[1]
    assert "Without a goal" in text
    assert "Small request 7 · Fix the links" in text
    assert "Publish the guide" in text
    assert "Rethink (current)" in text
    assert "Close-out (ahead)" in text


def test_goals_preserve_multiline_waiting_and_wrap_long_titles(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    milestone = state / "goals" / GOAL / "milestones" / DOCS / "milestone.json"
    write_json(milestone, item(DOCS, "Publish the complete setup guide", "waiting", goalId=GOAL, waitingOn="the owner\nand CI"))

    code, out, err = command(capsys, "goals", "list", "--width", "30", "--no-color")
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert all(len(line) <= 30 for line in lines)
    start = next(index for index, line in enumerate(lines) if line.startswith("  ⏸ Publish the complete"))
    assert lines[start + 1].startswith("  ")
    assert "Publish the complete setup guide (waiting: the owner and CI)" in " ".join(out.split())
    assert "waiting: the owner and CI" in command(capsys, "goals", "show", GOAL)[1]


def test_list_and_show_keep_ids_order_and_depth(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    write_json(state / "goals" / GOAL / "milestones" / DOCS / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL, stage="Tasks"))
    before = tree(state)
    code, out, _ = command(capsys, "goals", "list", "--json")
    assert code == 0
    listed = json.loads(out)["data"]
    assert listed["goalOrder"] == [GOAL]
    assert [goal["id"] for goal in listed["goals"]] == [GOAL, SIDE]
    docs = listed["goals"][0]
    assert docs["milestoneOrder"] == [DOCS, REVIEW]
    assert [milestone["id"] for milestone in docs["milestones"]] == [DOCS, REVIEW, POLISH]
    # Identical task numbers live under distinct milestones; every task id is listed with its parents.
    first, second = docs["milestones"][0], docs["milestones"][1]
    assert first["stage"] == "Tasks"
    assert [t["id"] for t in first["tasks"]] == ["1", "2", "2.1", "3"]
    assert [t["id"] for t in second["tasks"]] == ["1"]
    assert {(t["goalId"], t["milestoneId"]) for t in first["tasks"]} == {(GOAL, DOCS)}
    assert first["taskOrder"] == ["1", "2", "2.1", "3"]
    assert listed["goals"][1]["milestones"][0]["tasks"] == []
    assert listed["goals"][1]["external"] == {"provider": "github", "id": "142", "url": None}
    assert listed["counts"] == {"goal": 2, "milestone": 4, "task": 5}
    assert listed["problems"] == []

    code, out, _ = command(capsys, "goals", "list")
    assert [line.split(" ─", 1)[0] for line in out.splitlines()] == [
        "Goals",
        "■ Build docs",
        "  ■ Publish guide",
        "    ✓ task 1 Write intro",
        "    ■ task 2 Edit",
        "    ■ task 2.1 Fix links",
        "    ⏸ task 3 Ship (waiting: CI)",
        "    Stage: Tasks",
        "    Rethink (ahead)",
        "    Simplify (ahead)",
        "    Judge (ahead)",
        "    Reflect (ahead)",
        "    Close-out (ahead)",
        "  Review (planned)",
        "    task 1 Read it (planned)",
        "  Polish (planned)",
        "",
        "Not ordered",
        "Side work [github#142] (planned)",
        "  Chores (planned)",
    ]
    assert command(capsys, "goals", "list") == (0, out, "")

    code, out, _ = command(capsys, "goals", "show", "build", "--json")
    shown = json.loads(out)["data"]
    assert shown["goal"]["id"] == GOAL
    assert shown["goal"]["milestones"][0]["stage"] == "Tasks"
    queues = {m["title"]: m["queue"] for m in shown["goal"]["milestones"]}
    assert queues == {"Publish guide": "current", "Review": "1", "Polish": "-"}
    tasks = {m["title"]: m["tasks"] for m in shown["goal"]["milestones"]}
    assert tasks["Review"] is None
    assert len(tasks["Publish guide"]) == 4
    assert shown["counts"] == {"milestone": 3, "task": 4}

    code, out, _ = command(capsys, "goals", "show", GOAL)
    assert [line.split(" ─", 1)[0] for line in out.splitlines()] == [
        "Build docs (active)",
        "Milestone      Queue     Status",
        "Publish guide  current   active",
        "Review         1        planned",
        "Polish         -        planned",
        "",
        "Tasks of Publish guide",
        "✓ task 1 Write intro",
        "■ task 2 Edit",
        "■ task 2.1 Fix links",
        "⏸ task 3 Ship (waiting: CI)",
    ]

    code, out, _ = command(capsys, "backlog", "list", "--json")
    backlog = json.loads(out)["data"]
    assert backlog["order"] == [ITEM_TWO]
    assert [entry["id"] for entry in backlog["items"]] == [ITEM_TWO, ITEM_ONE]
    assert backlog["counts"] == {"backlog": 2}
    code, out, _ = command(capsys, "backlog", "list")
    assert [line.split(" ─", 1)[0] for line in out.splitlines()] == [
        "Backlog",
        "Item       Date        Origin",
        "Dark mode  2026-11-02  owner",
        "",
        "Not ordered",
        "Item              Date        Origin",
        "Slugify registry  2026-11-02  Build docs",
    ]
    code, out, _ = command(capsys, "backlog", "show", ITEM_ONE, "--json")
    assert [entry["id"] for entry in json.loads(out)["data"]["items"]] == [ITEM_ONE]
    assert tree(state) == before


def test_list_shows_each_current_milestone(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    write_json(state / f"goals/{SIDE}/goal.json", item(SIDE, "Side work", "active"))
    write_json(state / f"goals/{SIDE}/milestones/{OTHER}/milestone.json", item(OTHER, "Chores", "active", goalId=SIDE, stage="Close-out"))
    write_json(state / f"goals/{GOAL}/milestones/{REVIEW}/milestone.json", item(REVIEW, "Review", "waiting", goalId=GOAL, waitingOn="Feedback", stage="Rethink"))
    write_json(state / f"goals/{GOAL}/milestones/{POLISH}/milestone.json", item(POLISH, "Polish", "paused", goalId=GOAL, stage="Judge"))

    code, out, err = command(capsys, "goals", "list")
    assert (code, err) == (0, "")
    assert [line.split(" ─", 1)[0] for line in out.splitlines()] == [
        "Goals",
        "■ Build docs",
        "  ■ Publish guide",
        "    ✓ task 1 Write intro",
        "    ■ task 2 Edit",
        "    ■ task 2.1 Fix links",
        "    ⏸ task 3 Ship (waiting: CI)",
        "    Stage not recorded",
        "  ⏸ Review (waiting: Feedback)",
        "    task 1 Read it (planned)",
        "    Stage: Rethink",
        "    Rethink (current)",
        "    Simplify (ahead)",
        "    Judge (ahead)",
        "    Reflect (ahead)",
        "    Close-out (ahead)",
        "  Polish (paused)",
        "    Stage: Judge",
        "",
        "Not ordered",
        "■ Side work",
        "  ■ Chores",
        "    No tasks recorded. Ask the overseer to add one.",
        "    Stage: Close-out",
        "    Rethink (done)",
        "    Simplify (done)",
        "    Judge (done)",
        "    Reflect (done)",
        "    Close-out (current)",
    ]


def test_list_marks_the_next_planned_task_of_the_active_milestone(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    docs = state / f"goals/{GOAL}/milestones/{DOCS}"
    write_tasks(docs, GOAL, DOCS, [("3", "Launch", "done", None), ("4", "Trial", "planned", None), ("5", "Later", "planned", None)])
    write_json(docs / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL, stage="Tasks"))

    code, out, err = command(capsys, "goals", "list")
    assert code == 0
    assert "the order does not list 1, 2, 2.1" in err
    lines = out.splitlines()
    assert lines[3:6] == ["    ✓ task 3 Launch", "    task 4 Trial (next)", "    task 5 Later (planned)"]
    assert "    task 1 Read it (planned)" in lines
    assert not any("(next)" in line for line in lines if "Read it" in line)


def test_list_closing_progress_follows_the_current_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    milestone = repo / f".legion/state/goals/{GOAL}/milestones/{DOCS}/milestone.json"
    write_json(repo / f".legion/state/goals/{GOAL}/goal.json", item(GOAL, "Build docs", "active"))
    write_json(repo / ".legion/state/goals/order.json", [GOAL])
    for stage, (rethink, simplify, judge, reflect, close_out) in [
        ("Simplify", ("done", "current", "ahead", "ahead", "ahead")),
        ("Judge", ("done", "done", "current", "ahead", "ahead")),
        ("Reflect", ("done", "done", "done", "current", "ahead")),
        ("Rethink", ("current", "ahead", "ahead", "ahead", "ahead")),
    ]:
        write_json(milestone, item(DOCS, "Publish guide", "active", goalId=GOAL, stage=stage))
        code, out, err = command(capsys, "goals", "list")
        assert (code, err) == (0, "")
        assert [line.split(" ─", 1)[0] for line in out.splitlines()] == [
            "Goals",
            "■ Build docs",
            "  ■ Publish guide",
            "    No tasks recorded. Ask the overseer to add one.",
            f"    Stage: {stage}",
            f"    Rethink ({rethink})",
            f"    Simplify ({simplify})",
            f"    Judge ({judge})",
            f"    Reflect ({reflect})",
            f"    Close-out ({close_out})",
        ]


@pytest.mark.parametrize("words", [("list",), ("show", GOAL)])
def test_dropped_task_keeps_its_number_and_plan_order_in_text(repo: Path, capsys: pytest.CaptureFixture[str], words: tuple[str, ...]) -> None:
    state = seed(repo)
    write_json(state / f"goals/{GOAL}/milestones/{DOCS}/tasks/1.json", item("1", "Write intro", "dropped", goalId=GOAL, milestoneId=DOCS))

    code, out, _ = command(capsys, "goals", *words)

    assert code == 0
    tasks = [line.strip() for line in out.splitlines() if "task " in line]
    assert tasks[:2] == ["task 1 Write intro (dropped)", "■ task 2 Edit"]


def test_list_reports_a_damaged_task_without_claiming_emptiness(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    milestone = state / f"goals/{GOAL}/milestones/{REVIEW}"
    write_json(milestone / "milestone.json", item(REVIEW, "Review", "active", goalId=GOAL))
    (milestone / "tasks/1.json").write_text("{bad", encoding="utf-8")

    code, out, err = command(capsys, "goals", "list")

    assert code == 0
    assert f"problems: goals/{GOAL}/milestones/{REVIEW}/tasks/1.json: Invalid JSON" in err
    assert "No tasks recorded" not in out


def test_empty_and_damaged_state_reports_problems(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    legacy = repo / ".legion/state/roadmap/old.md"
    legacy.parent.mkdir()
    legacy.write_text("# old\n", encoding="utf-8")
    state = repo / ".legion/state"
    before = tree(state)
    for words, key in ((["goals", "list"], "goals"), (["backlog", "list"], "items")):
        code, out, _ = command(capsys, *words, "--json")
        assert code == 0
        assert json.loads(out)["data"][key] == []
        assert json.loads(out)["data"]["problems"] == []
    assert command(capsys, "goals", "list")[1] == "No open goals. Ask the overseer to add one.\n"
    assert tree(state) == before
    assert not (repo / ".legion/state/goals").exists()

    state = seed(repo)
    (state / "goals" / DOCS).mkdir()
    (state / "goals" / GOAL / "milestones" / POLISH / "milestone.json").write_text("{not json", encoding="utf-8")
    write_json(state / "goals" / GOAL / "milestones" / REVIEW / "milestone.json", item(REVIEW, "x" * 61, "planned", goalId=GOAL))
    write_json(state / "goals" / GOAL / "milestones" / "order.json", [DOCS, "20261101-000000-ffff", REVIEW])
    write_json(state / "backlog" / f"{ITEM_ONE}.json", item(ITEM_ONE, "Waits", "open", origin="o", reason="r", extra=1))
    code, out, _ = command(capsys, "goals", "list", "--json")
    assert code == 0
    listed = json.loads(out)["data"]
    assert [m["id"] for m in listed["goals"][0]["milestones"]] == [DOCS]
    assert len(listed["problems"]) >= 3
    assert any(POLISH in problem for problem in listed["problems"])
    assert any("20261101-000000-ffff" in problem for problem in listed["problems"])
    code, out, err = command(capsys, "goals", "list")
    assert err.startswith("problems: ")
    assert "■ Build docs" in out
    code, out, _ = command(capsys, "backlog", "list", "--json")
    assert [entry["id"] for entry in json.loads(out)["data"]["items"]] == [ITEM_TWO]
    assert any(ITEM_ONE in problem for problem in json.loads(out)["data"]["problems"])


@pytest.mark.parametrize("flags", [(), ("--all",)])
def test_show_opens_one_milestone(repo: Path, capsys: pytest.CaptureFixture[str], flags: tuple[str, ...]) -> None:
    seed(repo)
    code, out, err = command(capsys, "goals", "show", DOCS, "--json", *flags)
    assert (code, err) == (0, "")
    goal = json.loads(out)["data"]["goal"]
    assert goal["id"] == GOAL
    [milestone] = goal["milestones"]
    assert milestone["id"] == DOCS
    assert [task["id"] for task in milestone["tasks"]] == ["1", "2", "2.1", "3"]


def test_a_milestone_behind_a_link_is_not_read(repo: Path) -> None:
    seed(repo)
    milestones = next((repo / ".legion/state/goals").glob(f"*/milestones/{DOCS}")).parent
    shutil.move(milestones, repo.parent / "elsewhere")
    make_link(milestones, repo.parent / "elsewhere")
    with pytest.raises(StrategyError, match="not found"):
        goals_show(repo, DOCS)


def test_closed_show_and_ambiguous_title(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    history(state)
    code, out, err = command(capsys, "backlog", "show", ITEM_THREE)
    assert (code, err.strip()) == (1, f"Error: item {ITEM_THREE} not found; try --all")
    code, out, _ = command(capsys, "backlog", "show", ITEM_THREE, "--all", "--json")
    shown = json.loads(out)["data"]
    assert shown["items"] == []
    assert shown["closed"] == [{"id": ITEM_THREE, "kind": "backlog", "title": "Old | idea", "date": "2026-11-04", "outcome": "removed", "why": "not needed", "parent": ""}]
    code, out, _ = command(capsys, "backlog", "list", "--all", "--json")
    listed = json.loads(out)["data"]
    assert [entry["id"] for entry in listed["items"]] == [ITEM_TWO, ITEM_ONE]
    assert [entry["id"] for entry in listed["closed"]] == [ITEM_THREE]
    assert any("backlog-2026.md" in problem for problem in listed["problems"])
    code, out, _ = command(capsys, "goals", "list", "--all")
    assert "Closed" in out
    assert "Shipped goal" in out
    code, out, _ = command(capsys, "goals", "show", CLOSED_GOAL, "--all", "--json")
    shown = json.loads(out)["data"]
    assert shown["goal"] is None
    assert shown["closed"]["title"] == "Shipped goal"
    code, _, err = command(capsys, "goals", "show", CLOSED_GOAL)
    assert (code, err.strip()) == (1, f"Error: item {CLOSED_GOAL} not found; try --all")
    code, _, err = command(capsys, "goals", "show", "nothing", "--all")
    assert (code, err.strip()) == (1, "Error: item nothing not found")
    # "Side work" and "Build docs" both contain "d"; a title part must be unique.
    code, _, err = command(capsys, "goals", "show", "d")
    assert (code, err.strip()) == (1, "Error: title matches several goals; use an id")
    code, out, _ = command(capsys, "goals", "show", "SIDE", "--json")
    assert json.loads(out)["data"]["goal"]["id"] == SIDE
    assert json.loads(out)["data"]["goal"]["milestones"][0]["id"] == OTHER
