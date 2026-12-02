import io
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import anyio
import pytest
from cli_runner import run
from lease_fakes import write_lease
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent
from mcp_protocol_fake import Connection
from strategy_fixtures import (
    CLOSED_GOAL,
    DOCS,
    GOAL,
    ITEM_ONE,
    ITEM_TWO,
    REVIEW,
    history,
    item,
    seed,
    write_json,
    write_scaffold,
)

from legion.core._run import run_command
from legion.mcp.server import build

Mode = Literal["private", "shared"]


def git(folder: Path, *args: str) -> str:
    result = run_command("git", ["--literal-pathspecs", "-C", str(folder), *args])
    assert result.exit_code == 0, result.error
    return result.output.strip()


def init_repo(folder: Path) -> None:
    folder.mkdir()
    git(folder, "init", "--quiet")
    git(folder, "config", "user.name", "Fixture Owner")
    git(folder, "config", "user.email", "fixture@example.invalid")


def make_repo(root: Path, mode: Mode) -> Path:
    repo = root / "repo"
    init_repo(repo)
    owner = owner_of(repo, mode)
    if mode == "private":
        (repo / ".gitignore").write_text(".legion/\n", encoding="utf-8")
        git(repo, "add", ".gitignore")
        git(repo, "commit", "--quiet", "-m", "Fixture code repository")
        init_repo(owner)
    (owner / ".gitignore").write_text(".legion/temp/\n" if mode == "shared" else "temp/\n", encoding="utf-8")
    write_scaffold(repo)
    seed(repo)
    history(repo / ".legion/state")
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Fixture")
    return repo


@pytest.fixture(params=["private", "shared"])
def mode(request: pytest.FixtureRequest) -> Mode:
    return request.param


@pytest.fixture
def repo(tmp_path: Path, mode: Mode) -> Path:
    return make_repo(tmp_path, mode)


def owner_of(repo: Path, mode: Mode) -> Path:
    return repo if mode == "shared" else repo / ".legion"


def call(repo: Path, tool: str, arguments: dict[str, Any], *, use_cwd: bool = False, meta: dict[str, Any] | None = None) -> tuple[bool, Any]:
    result: dict[str, Any] = {}

    async def check() -> None:
        async with create_connected_server_and_client_session(build(repo.parent / "home")) as session:
            reply = await session.call_tool(tool, arguments if use_cwd else {**arguments, "repo": str(repo)}, meta=meta)
            if reply.isError:
                assert len(reply.content) == 1
                assert isinstance(reply.content[0], TextContent)
                result["value"] = (True, reply.content[0].text)
            else:
                result["value"] = (False, reply.structuredContent)

    anyio.run(check)
    return result["value"]


def write(repo: Path, tool: str, **arguments: Any) -> dict[str, Any]:
    failed, value = call(repo, tool, arguments)
    assert not failed, value
    return value


def refuse(repo: Path, tool: str, message: str, **arguments: Any) -> None:
    failed, value = call(repo, tool, arguments)
    assert failed
    assert message in value, value


def snapshot(repo: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in (repo / ".legion/state").rglob("*") if path.is_file()}


@pytest.mark.parametrize("tool", ["goals_write", "backlog_write"])
def test_strategy_writes_follow_the_current_lease(repo: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    if tool == "goals_write":
        arguments = {"action": "add", "item": {"title": "Follow up"}, "target": {"kind": "goal"}, "intent": "Follow up on this"}
    else:
        arguments = {"action": "add", "item": {"title": "Follow up", "origin": "owner", "reason": "Later"}, "intent": "Follow up on this"}
    hold = write_lease(repo, tool="claude", account="claude-a", launchId="a" * 32)
    before = snapshot(repo), git(owner_of(repo, mode), "rev-parse", "HEAD")
    monkeypatch.setenv("LEGION_LAUNCH_ID", "b" * 32)
    refuse(repo, tool, "lease belongs to another session: claude claude-a. Stop overseer work.", **arguments)
    hold.write_bytes(b"invalid lease")
    refuse(repo, tool, "overseer lease is unreadable. Stop overseer work.", **arguments)
    assert (snapshot(repo), git(owner_of(repo, mode), "rev-parse", "HEAD")) == before

    hold.unlink()
    assert write(repo, tool, **arguments)["item"]["title"] == "Follow up"
    write_lease(repo, tool="claude", account="claude-a", launchId="a" * 32)
    monkeypatch.setenv("LEGION_LAUNCH_ID", "a" * 32)
    arguments["item"]["title"] = "Follow up again"
    assert write(repo, tool, **arguments)["item"]["title"] == "Follow up again"


def test_codex_mcp_uses_the_calling_thread(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_lease(repo, launchId="a" * 32, session="holder-thread")
    monkeypatch.setenv("LEGION_LAUNCH_ID", "a" * 32)
    arguments = {"action": "add", "item": {"title": "Follow up", "origin": "owner", "reason": "Later"}, "intent": "Follow up on this"}
    monkeypatch.setenv("CODEX_THREAD_ID", "holder-thread")
    refuse(repo, "backlog_write", "lease belongs to another session: codex owner. Stop overseer work.", **arguments)
    failed, value = call(repo, "backlog_write", arguments, meta={"threadId": "other-thread"})
    assert failed
    assert "lease belongs to another session: codex owner. Stop overseer work." in value

    failed, value = call(repo, "backlog_write", arguments, meta={"threadId": "holder-thread"})
    assert not failed, value
    assert value["item"]["title"] == "Follow up"


@pytest.mark.parametrize("group", ["goals", "backlog"])
def test_strategy_cli_write_uses_the_shell_thread(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], group: str) -> None:
    monkeypatch.chdir(repo)
    write_lease(repo, launchId="a" * 32, session="holder-thread")
    monkeypatch.setenv("LEGION_LAUNCH_ID", "a" * 32)
    item = {"title": "Follow up"}
    payload = {"action": "add", "item": item, "intent": "Follow up on this"}
    if group == "goals":
        payload["target"] = {"kind": "goal"}
    else:
        item.update(origin="owner", reason="Later")
    monkeypatch.setenv("CODEX_THREAD_ID", "other-thread")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert run([group, "write"]) == 1
    assert capsys.readouterr().err.strip() == "Error: lease belongs to another session: codex owner. Stop overseer work."

    monkeypatch.setenv("CODEX_THREAD_ID", "holder-thread")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert run([group, "write"]) == 0
    assert json.loads(capsys.readouterr().out)["item"]["title"] == "Follow up"


def listed(repo: Path, capsys: pytest.CaptureFixture[str], *words: str) -> Any:
    capsys.readouterr()
    cwd = Path.cwd()
    os.chdir(repo)
    try:
        assert run(["--home", str(repo.parent / "home"), *words, "--json"]) == 0
    finally:
        os.chdir(cwd)
    return json.loads(capsys.readouterr().out)


def subject(owner: Path) -> str:
    return git(owner, "log", "-1", "--format=%s")


def commits(owner: Path) -> int:
    return int(git(owner, "rev-list", "--count", "HEAD"))


def stored(repo: Path, relative: str) -> dict[str, Any]:
    return json.loads((repo / ".legion/state" / relative).read_text(encoding="utf-8"))


def test_write_refuses_a_repository_without_orchestration(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Fixture")
    head = git(repo, "rev-parse", "HEAD")

    failed, value = call(repo, "backlog_write", {"action": "add", "item": {"title": "Park it", "origin": "owner", "reason": "later"}})

    assert failed, value
    assert value == "Error executing tool backlog_write: this repository is not orchestrated"
    assert not (repo / ".legion").exists()
    assert git(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("use_cwd", [False, True])
def test_write_from_a_subfolder_uses_the_owning_repository(repo: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch, use_cwd: bool) -> None:
    owner = owner_of(repo, mode)
    before = commits(owner)
    sub = repo / "sub"
    sub.mkdir()
    if use_cwd:
        monkeypatch.chdir(sub)

    failed, value = call(sub, "backlog_write", {"action": "add", "item": {"title": "Park it", "origin": "owner", "reason": "later"}, "intent": "Park the request."}, use_cwd=use_cwd)

    assert not failed, value
    created = value["item"]
    assert stored(repo, f"backlog/{created['id']}.json") == created
    assert not (sub / ".legion").exists()
    assert commits(owner) == before + 1


# One state for each source status: the item is written straight to disk, then moved through MCP.
STATE_STATUSES = {
    "goal": ["planned", "active", "waiting", "paused", "done"],
    "milestone": ["planned", "active", "waiting", "paused", "done"],
    "task": ["planned", "active", "waiting", "done", "dropped"],
    "backlog": ["open", "planned"],
}
LEGAL = [
    ("goal", "planned", "active"),
    ("goal", "planned", "dropped"),
    ("goal", "active", "waiting"),
    ("goal", "active", "paused"),
    ("goal", "active", "done"),
    ("goal", "active", "dropped"),
    ("goal", "waiting", "active"),
    ("goal", "waiting", "dropped"),
    ("goal", "paused", "active"),
    ("goal", "paused", "dropped"),
    ("milestone", "planned", "active"),
    ("milestone", "planned", "dropped"),
    ("milestone", "active", "waiting"),
    ("milestone", "active", "paused"),
    ("milestone", "active", "done"),
    ("milestone", "active", "dropped"),
    ("milestone", "waiting", "active"),
    ("milestone", "waiting", "dropped"),
    ("milestone", "paused", "active"),
    ("milestone", "paused", "dropped"),
    ("task", "planned", "active"),
    ("task", "planned", "dropped"),
    ("task", "active", "waiting"),
    ("task", "active", "done"),
    ("task", "active", "dropped"),
    ("task", "waiting", "active"),
    ("task", "waiting", "dropped"),
    ("backlog", "open", "planned"),
    ("backlog", "planned", "open"),
]
ILLEGAL = [
    ("task", "done", "active"),
    ("milestone", "planned", "done"),
    ("goal", "done", "active"),
    ("task", "dropped", "active"),
    ("backlog", "open", "open"),
]
NEW_GOAL = "20261105-100000-e001"
NEW_MILESTONE = "20261105-100100-e002"


def prepare(repo: Path, owner: Path, kind: str, status: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    # Returns the tool, the item as stored and the target describing it.
    waiting = {"waitingOn": "CI"} if status == "waiting" else {}
    state = repo / ".legion/state"
    if kind == "goal":
        write_json(state / "goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", status, **waiting))
        stored_item = item(NEW_GOAL, "Moves", status, **waiting)
    elif kind == "milestone":
        write_json(state / "goals" / GOAL / "milestones" / NEW_MILESTONE / "milestone.json", item(NEW_MILESTONE, "Moves", status, goalId=GOAL, **waiting))
        stored_item = item(NEW_MILESTONE, "Moves", status, goalId=GOAL, **waiting)
    elif kind == "task":
        write_json(state / "goals" / GOAL / "milestones" / REVIEW / "tasks" / "9.json", item("9", "Moves", status, goalId=GOAL, milestoneId=REVIEW, **waiting))
        stored_item = item("9", "Moves", status, goalId=GOAL, milestoneId=REVIEW, **waiting)
    else:
        write_json(state / "backlog" / "20261105-100200-e003.json", item("20261105-100200-e003", "Moves", status, origin="owner", reason="asked"))
        stored_item = item("20261105-100200-e003", "Moves", status, origin="owner", reason="asked")
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Prepare")
    return ("backlog_write" if kind == "backlog" else "goals_write"), stored_item, ({} if kind == "backlog" else {"kind": kind})


@pytest.mark.parametrize(("kind", "source", "destination"), LEGAL)
def test_move_table(repo: Path, mode: Mode, kind: str, source: str, destination: str) -> None:
    owner = owner_of(repo, mode)
    tool, current, target = prepare(repo, owner, kind, source)
    desired = {**current, "status": destination, **({"waitingOn": "the owner"} if destination == "waiting" else {})}
    if destination != "waiting":
        desired.pop("waitingOn", None)
    before = commits(owner)
    arguments: dict[str, Any] = {"action": "move", "item": desired}
    if target:
        arguments["target"] = target
    if destination == "dropped":
        refuse(repo, tool, "a reason is required", **arguments)
        assert commits(owner) == before
        arguments["why"] = "not needed"
    result = write(repo, tool, **arguments)
    assert commits(owner) == before + 1
    assert subject(owner).startswith(("goals: ", "backlog: "))
    if destination == "dropped" and kind in ("goal", "milestone"):
        assert result == {"id": current["id"], "outcome": "dropped"}
        assert not (repo / ".legion/state/goals" / (NEW_GOAL if kind == "goal" else f"{GOAL}/milestones/{NEW_MILESTONE}")).exists()
        assert subject(owner) == 'goals: drop "Moves"'
    else:
        assert result["item"]["status"] == destination
        assert result["item"]["revision"] == 2
        assert ("waitingOn" in result["item"]) == (destination == "waiting")


@pytest.mark.parametrize(("kind", "source", "destination"), ILLEGAL)
def test_illegal_moves_change_nothing(repo: Path, mode: Mode, kind: str, source: str, destination: str) -> None:
    owner = owner_of(repo, mode)
    tool, current, target = prepare(repo, owner, kind, source)
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    arguments: dict[str, Any] = {"action": "move", "item": {**current, "status": destination}, "why": "because"}
    if target:
        arguments["target"] = target
    refuse(repo, tool, f"cannot move {kind} from {source} to {destination}", **arguments)
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head


def test_move_milestone_to_a_new_goal_with_its_tasks(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    source = f"goals/{GOAL}/milestones"
    relative = f"{source}/{DOCS}"
    folder = repo / ".legion/state" / relative
    milestone = stored(repo, f"{relative}/milestone.json")
    numbers = stored(repo, f"{relative}/tasks/order.json")
    tasks = {number: stored(repo, f"{relative}/tasks/{number}.json") for number in numbers}
    (folder / "milestone.md").write_text("Keep the plan.\n", encoding="utf-8")
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Save the plan")
    goal = write(repo, "goals_write", action="add", item={"title": "Extracted goal"}, target={"kind": "goal"}, intent="Extract the milestone.")["item"]
    sibling = write(repo, "goals_write", action="add", item={"title": "First"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Add the first milestone.")["item"]
    write(repo, "goals_write", action="reorder", target={"kind": "milestone", "goalId": goal["id"], "order": [sibling["id"]]})
    target = {"kind": "milestone", "goalId": goal["id"]}
    before = commits(owner)

    refuse(repo, "goals_write", "changed since you read it; read it again", action="move", item={**milestone, "revision": 7}, target=target)
    moved = write(repo, "goals_write", action="move", item=milestone, target=target)["item"]

    destination = f"goals/{goal['id']}/milestones"
    moved_path = f"{destination}/{DOCS}"
    assert moved == {**milestone, "goalId": goal["id"], "revision": milestone["revision"] + 1}
    assert stored(repo, f"{moved_path}/milestone.json") == moved
    assert not folder.exists()
    assert (repo / ".legion/state" / moved_path / "milestone.md").read_text(encoding="utf-8") == "Keep the plan.\n"
    assert stored(repo, f"{source}/order.json") == [REVIEW]
    assert stored(repo, f"{destination}/order.json") == [sibling["id"]]
    assert stored(repo, f"{moved_path}/tasks/order.json") == numbers
    for number, task in tasks.items():
        assert stored(repo, f"{moved_path}/tasks/{number}.json") == {**task, "goalId": goal["id"], "revision": task["revision"] + 1}
    assert write(repo, "goals", action="show", id=goal["id"])["problems"] == []
    refuse(repo, "goals_write", "changed since you read it; read it again", action="move", item=milestone, target=target)
    assert commits(owner) == before + 1
    assert git(owner, "status", "--porcelain") == ""


@pytest.mark.parametrize("destination", [NEW_GOAL, CLOSED_GOAL], ids=["missing", "closed"])
def test_move_milestone_refuses_a_goal_that_is_no_longer_open(repo: Path, mode: Mode, destination: str) -> None:
    owner = owner_of(repo, mode)
    milestone = stored(repo, f"goals/{GOAL}/milestones/{DOCS}/milestone.json")
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    target = {"kind": "milestone", "goalId": destination}

    failed, message = call(repo, "goals_write", {"action": "move", "item": milestone, "target": target})

    assert failed
    assert message == f"Error executing tool goals_write: item {destination} not found"
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head


def test_waiting_needs_a_reason_and_stale_revisions_are_refused(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    head = git(owner, "rev-parse", "HEAD")
    before = snapshot(repo)
    task = stored(repo, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")
    target = {"kind": "task"}
    refuse(repo, "goals_write", "waitingOn is required while waiting", action="move", item={**task, "status": "waiting"}, target=target)
    refuse(repo, "goals_write", "changed since you read it; read it again", action="move", item={**task, "revision": 7, "status": "done"}, target=target)
    refuse(repo, "goals_write", "title must be 1 to 60 characters", action="set", item={**task, "title": "x" * 61}, target=target)
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("action", ["add", "set"])
def test_task_write_refuses_external_tag(repo: Path, mode: Mode, action: str) -> None:
    owner = owner_of(repo, mode)
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    target = {"kind": "task"}
    if action == "add":
        target.update(goalId=GOAL, milestoneId=DOCS, number="4")
        task = {"title": "New task"}
    else:
        task = stored(repo, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")

    refuse(repo, "goals_write", "external", action=action, item={**task, "external": {"provider": "github", "id": "142"}}, target=target)
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head


@pytest.mark.parametrize(
    ("tool", "arguments", "companion"),
    [
        ("goals_write", {"item": {"title": "New goal"}, "target": {"kind": "goal"}}, "goals/{id}/goal.md"),
        (
            "goals_write",
            {"item": {"title": "New milestone"}, "target": {"kind": "milestone", "goalId": GOAL}},
            f"goals/{GOAL}/milestones/{{id}}/milestone.md",
        ),
        ("backlog_write", {"item": {"title": "Idea", "origin": "owner", "reason": "later"}}, "backlog/{id}.md"),
    ],
    ids=["goal", "milestone", "backlog"],
)
def test_add_saves_owner_intent(repo: Path, mode: Mode, tool: str, arguments: dict[str, Any], companion: str) -> None:
    owner = owner_of(repo, mode)
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    reason = "later" if tool == "backlog_write" else "It helps new users."
    for mcp_intent in ({}, {"intent": " \t\n "}):
        refuse(repo, tool, "pass the owner's shaped words in intent", action="add", **arguments, **mcp_intent)
        assert snapshot(repo) == before
        assert git(owner, "rev-parse", "HEAD") == head
        assert git(owner, "status", "--porcelain") == ""

    intent = "Give users an example.\nKeep it short."
    if tool == "goals_write":
        arguments = {**arguments, "why": reason}
    result = write(repo, tool, action="add", **arguments, intent=intent)
    assert git(owner, "rev-parse", "HEAD^") == head
    path = Path(result["markdown"])
    assert path == repo / ".legion/state" / companion.format(id=result["item"]["id"])
    json_path = path.with_suffix(".json")
    assert set(git(owner, "show", "--format=", "--name-only", "HEAD").splitlines()) == {
        path.relative_to(owner).as_posix(),
        json_path.relative_to(owner).as_posix(),
    }
    assert git(owner, "show", f"HEAD:{path.relative_to(owner).as_posix()}") == f"> Give users an example.\n> Keep it short.\n\n{reason}"
    assert json.loads(git(owner, "show", f"HEAD:{json_path.relative_to(owner).as_posix()}")) == result["item"]
    assert "intent" not in result["item"]


def test_existing_items_without_companions_still_read(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = repo / ".legion/state"
    assert not list(state.glob("goals/**/*.md"))
    assert not list(state.glob("backlog/*.md"))
    for tool, identifier in (("goals", GOAL), ("backlog", ITEM_ONE)):
        failed, result = call(repo, tool, {"action": "show", "id": identifier})
        assert not failed, result
        assert result == listed(repo, capsys, tool, "show", identifier)


def test_add_set_and_reorder_commit_one_change_each(repo: Path, mode: Mode, capsys: pytest.CaptureFixture[str]) -> None:
    owner = owner_of(repo, mode)
    goal = write(repo, "goals_write", action="add", item={"title": "New goal"}, target={"kind": "goal"}, intent="Start a new goal.")["item"]
    assert (goal["status"], goal["revision"]) == ("planned", 1)
    assert subject(owner) == 'goals: add "New goal"'
    assert (repo / ".legion/state/goals" / goal["id"] / "goal.md").read_bytes() == b"> Start a new goal.\n"
    assert goal["id"] not in stored(repo, "goals/order.json")
    milestone = write(repo, "goals_write", action="add", item={"title": "New milestone"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Start a new milestone.")["item"]
    assert milestone["goalId"] == goal["id"]
    base = {"kind": "task", "goalId": GOAL, "milestoneId": DOCS}
    task = write(repo, "goals_write", action="add", item={"title": "Inserted"}, target={**base, "number": "2.2"})
    assert "markdown" not in task
    assert stored(repo, f"goals/{GOAL}/milestones/{DOCS}/tasks/order.json") == ["1", "2", "2.1", "2.2", "3"]
    refuse(repo, "goals_write", "task 2.2 already exists", action="add", item={"title": "Again"}, target={**base, "number": "2.2"})
    refuse(repo, "goals_write", "target.goalId is required", action="add", item={"title": "Lost"}, target={"kind": "milestone"})
    refuse(repo, "goals_write", "target.order is not used by add", action="add", item={"title": "Odd"}, target={"kind": "goal", "order": []})
    refuse(repo, "goals_write", "item is not used by reorder", action="reorder", item={"title": "x"}, target={"kind": "goal", "order": []})
    entry = write(repo, "backlog_write", action="add", item={"title": "Idea", "origin": "owner", "reason": "later"}, intent="Park this idea.")["item"]
    assert (entry["status"], subject(owner)) == ("open", 'backlog: add "Idea"')
    changed = write(repo, "backlog_write", action="set", item={**entry, "reason": "sooner"})["item"]
    assert changed["revision"] == 2
    before = commits(owner)
    again = write(repo, "backlog_write", action="set", item={**changed})
    assert again["skip"] == "already done"
    assert commits(owner) == before
    refuse(repo, "backlog_write", "status cannot be changed", action="set", item={**changed, "status": "planned", "reason": "x"})
    ordered = write(repo, "backlog_write", action="reorder", target={"order": [entry["id"], ITEM_TWO]})
    assert ordered == {"order": [entry["id"], ITEM_TWO]}
    assert subject(owner) == 'backlog: reorder "Backlog"'
    refuse(repo, "backlog_write", "invalid order for backlog", action="reorder", target={"order": ["20261109-000000-ffff"]})
    refuse(repo, "goals_write", "invalid order for tasks", action="reorder", target={"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "order": ["1"]})
    write(repo, "goals_write", action="reorder", target={"kind": "goal", "order": [GOAL, goal["id"]]})
    assert subject(owner) == 'goals: reorder "Goals"'
    assert listed(repo, capsys, "goals", "list")["goalOrder"] == [GOAL, goal["id"]]


@pytest.mark.parametrize(
    ("target", "companion"),
    [
        ({"kind": "goal", "title": "Docs goal"}, "goals/{id}/goal.md"),
        ({"kind": "milestone", "goalId": GOAL}, f"goals/{GOAL}/milestones/{{id}}/milestone.md"),
        ({"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "5"}, None),
    ],
    ids=["goal", "milestone", "task"],
)
@pytest.mark.parametrize("source_note", [None, b"> Explain slugify.\n\nA follow-up link.\n"])
def test_pick_up_into_each_kind(repo: Path, mode: Mode, target: dict[str, Any], companion: str | None, source_note: bytes | None, capsys: pytest.CaptureFixture[str]) -> None:
    owner = owner_of(repo, mode)
    source_markdown = repo / ".legion/state/backlog" / f"{ITEM_ONE}.md"
    if source_note is not None:
        source_markdown.write_bytes(source_note)
        git(owner, "add", str(source_markdown))
        git(owner, "commit", "--quiet", "-m", "Fixture companion")
    source = stored(repo, f"backlog/{ITEM_ONE}.json")
    source = write(repo, "backlog_write", action="set", item={**source, "external": {"provider": "github", "id": "142"}})["item"]
    before = commits(owner)
    result = write(repo, "backlog_write", action="pick_up", item=source, target=target, why="the owner chose it")
    assert commits(owner) == before + 1
    created = result["item"]
    assert (created["status"], created["fromBacklog"], created["revision"]) == ("planned", ITEM_ONE, 1)
    assert created["title"] == target.get("title", source["title"])
    if companion is None:
        assert "markdown" not in result
    else:
        path = Path(result["markdown"])
        assert path == repo / ".legion/state" / companion.format(id=created["id"])
        assert path.read_bytes() == (source_note or b"")
    if target["kind"] == "task":
        assert "external" not in created
    else:
        assert created["external"] == source["external"]
    assert not (repo / ".legion/state/backlog" / f"{ITEM_ONE}.json").exists()
    assert not source_markdown.exists()
    assert subject(owner) == f'backlog: pick up "{source["title"]}"'
    # The same commit holds the new item, the removed source and the history row.
    files = git(owner, "show", "--name-only", "--format=", "HEAD")
    assert f"backlog/{ITEM_ONE}.json" in files
    assert "history/backlog-" in files
    closed = listed(repo, capsys, "backlog", "show", ITEM_ONE, "--all")["closed"]
    assert closed[0]["outcome"] == f"taken into {created['title']}"


def test_pick_up_with_a_bad_parent_or_number_changes_nothing(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    source = stored(repo, f"backlog/{ITEM_ONE}.json")
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    refuse(repo, "backlog_write", "not found", action="pick_up", item=source, target={"kind": "milestone", "goalId": "20261109-000000-ffff"})
    refuse(repo, "backlog_write", "task 1 already exists", action="pick_up", item=source, target={"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "number": "1"})
    refuse(repo, "backlog_write", "changed since you read it", action="pick_up", item={**source, "revision": 3}, target={"kind": "goal"})
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head


def test_close_removes_only_owned_paths(repo: Path, mode: Mode, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    owner = owner_of(repo, mode)
    state = repo / ".legion/state"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    milestone_folder = state / "goals" / GOAL / "milestones" / REVIEW
    try:
        (milestone_folder / "tasks" / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create symbolic links")
    note = state / "history" / "review-note.md"
    note.write_text("Shipped: review.\n", encoding="utf-8")
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Note")
    milestone = stored(repo, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")
    refuse(repo, "goals_write", "cannot move milestone from planned to closed", action="close", item=milestone, why="done", target={"kind": "milestone", "historyFile": "review-note.md"})
    done = write(repo, "goals_write", action="move", item={**milestone, "status": "active"}, target={"kind": "milestone"})["item"]
    done = write(repo, "goals_write", action="move", item={**done, "status": "done"}, target={"kind": "milestone"})["item"]
    refuse(repo, "goals_write", "a reason is required", action="close", item=done, target={"kind": "milestone", "historyFile": "review-note.md"})
    refuse(repo, "goals_write", "history file", action="close", item=done, why="shipped", target={"kind": "milestone", "historyFile": "missing.md"})
    refuse(repo, "goals_write", "history file", action="close", item=done, why="shipped", target={"kind": "milestone", "historyFile": "../outside.md"})
    receipt = write(repo, "goals_write", action="close", item=done, why="shipped", target={"kind": "milestone", "historyFile": "review-note.md"})
    assert receipt == {"id": REVIEW, "outcome": "done"}
    assert not milestone_folder.exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (state / "goals" / GOAL / "milestones" / DOCS / "milestone.json").is_file()
    assert (state / "goals" / GOAL / "milestones" / "order.json").read_text(encoding="utf-8").count(REVIEW) == 0
    assert subject(owner) == 'goals: close "Review"'
    closed = listed(repo, capsys, "goals", "list", "--all")["closed"]
    assert any(row["id"] == REVIEW and row["outcome"] == "done" and row["why"] == "shipped" for row in closed)
    # A goal with unclosed milestones cannot close or drop.
    goal = stored(repo, f"goals/{GOAL}/goal.json")
    refuse(repo, "goals_write", "unclosed milestones", action="move", item={**goal, "status": "dropped"}, why="gone", target={"kind": "goal"})
    # A backlog item closes with its reason; a title with a pipe survives the history row.
    entry = stored(repo, f"backlog/{ITEM_ONE}.json")
    refuse(repo, "backlog_write", "a reason is required", action="close", item=entry)
    write(repo, "backlog_write", action="close", item={**entry, "title": entry["title"]}, why="not | needed")
    assert not (state / "backlog" / f"{ITEM_ONE}.md").exists()
    shown = listed(repo, capsys, "backlog", "show", ITEM_ONE, "--all")["closed"][0]
    assert shown["why"] == "not | needed"
    assert shown["outcome"] == "removed"
    assert listed(repo, capsys, "backlog", "list")["problems"] == []


def finish(repo: Path, item: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    # Moves a new item planned -> active -> done through MCP and returns it as stored.
    item = write(repo, "goals_write", action="move", item={**item, "status": "active"}, target=target)["item"]
    return write(repo, "goals_write", action="move", item={**item, "status": "done"}, target=target)["item"]


@pytest.mark.parametrize(("number", "status"), [("1", "done"), ("2", "dropped")])
def test_close_task_archives_only_that_task(repo: Path, mode: Mode, number: str, status: str) -> None:
    owner = owner_of(repo, mode)
    state = repo / ".legion/state"
    tasks = f"goals/{GOAL}/milestones/{DOCS}/tasks"
    task = stored(repo, f"{tasks}/{number}.json")
    target = {"kind": "task"}
    if status == "dropped":
        task = write(repo, "goals_write", action="move", item={**task, "status": "dropped"}, why="out of scope", target=target)["item"]
    now = datetime.now(UTC)
    history_path = state / "history" / f"goals-{now.year}.md"
    before_rows = history_path.read_text(encoding="utf-8").splitlines() if history_path.is_file() else []
    order = stored(repo, f"{tasks}/order.json")
    before = commits(owner)

    receipt = write(repo, "goals_write", action="close", item=task, why="request settled", target=target)

    assert receipt == {"id": number, "outcome": status}
    assert commits(owner) == before + 1
    assert subject(owner) == f'goals: close "{task["title"]}"'
    assert not (state / tasks / f"{number}.json").exists()
    assert stored(repo, f"{tasks}/order.json") == [entry for entry in order if entry != number]
    assert (state / tasks / "2.1.json").is_file()
    rows = history_path.read_text(encoding="utf-8").splitlines()
    assert rows[:-1] == before_rows or (not before_rows and len(rows) == 3)
    date = now.date().isoformat()
    assert rows[-1] == f"| {number} | task | {task['title']} | Publish guide | {date} | {status} | request settled | - |"
    goals = write(repo, "goals", action="list", all=True)
    assert goals["problems"] == []
    assert {"id": number, "kind": "task", "title": task["title"], "date": date, "outcome": status, "why": "request settled"} in goals["closed"]


@pytest.mark.parametrize(("milestone", "number", "status"), [(REVIEW, "1", "planned"), (DOCS, "2", "active"), (DOCS, "3", "waiting")])
def test_close_unfinished_task_reports_one_plain_error(repo: Path, mode: Mode, milestone: str, number: str, status: str) -> None:
    owner = owner_of(repo, mode)
    task = stored(repo, f"goals/{GOAL}/milestones/{milestone}/tasks/{number}.json")
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")

    failed, message = call(repo, "goals_write", {"action": "close", "item": task, "why": "settled", "target": {"kind": "task"}})

    assert failed
    assert message == f"Error executing tool goals_write: cannot move task from {status} to closed"
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head


def test_close_milestone_removes_its_remaining_tasks(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    milestone = finish(repo, stored(repo, f"{path}/milestone.json"), {"kind": "milestone"})
    history_file = f"goals-{datetime.now(UTC).year}.md"
    target = {"kind": "milestone", "historyFile": history_file}
    before = commits(owner)
    assert (repo / ".legion/state" / path / "tasks/1.json").is_file()

    receipt = write(repo, "goals_write", action="close", item=milestone, why="shipped", target=target)

    assert receipt == {"id": REVIEW, "outcome": "done"}
    assert not (repo / ".legion/state" / path).exists()
    assert commits(owner) == before + 1


@pytest.mark.parametrize("kind", ["goal", "milestone"])
def test_close_dropped_goal_or_milestone_archives_its_reason(repo: Path, mode: Mode, kind: str) -> None:
    owner = owner_of(repo, mode)
    _, dropped, _ = prepare(repo, owner, kind, "dropped")
    history_file = f"goals-{datetime.now(UTC).year}.md"
    target = {"kind": kind, "historyFile": history_file}
    before = commits(owner)
    relative = dropped["id"] if kind == "goal" else f"{GOAL}/milestones/{dropped['id']}"

    receipt = write(repo, "goals_write", action="close", item=dropped, why="scope changed", target=target)

    assert receipt == {"id": dropped["id"], "outcome": "dropped"}
    rows = [row for row in write(repo, "goals", action="list", all=True)["closed"] if row["id"] == dropped["id"]]
    assert [(row["kind"], row["outcome"], row["why"]) for row in rows] == [(kind, "dropped", "scope changed")]
    assert not (repo / ".legion/state/goals" / relative).exists()
    assert commits(owner) == before + 1


def test_close_dropped_goal_with_a_milestone_changes_nothing(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    goal = {**stored(repo, f"goals/{GOAL}/goal.json"), "status": "dropped"}
    write_json(repo / ".legion/state/goals" / GOAL / "goal.json", goal)
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    target = {"kind": "goal", "historyFile": f"goals-{datetime.now(UTC).year}.md"}

    failed, message = call(repo, "goals_write", {"action": "close", "item": goal, "why": "scope changed", "target": target})

    assert failed
    assert message == "Error executing tool goals_write: goal Build docs has unclosed milestones; close or drop them first"
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_close_milestone_archives_each_remaining_dropped_task(repo: Path, mode: Mode, status: str) -> None:
    owner = owner_of(repo, mode)
    path = f"goals/{GOAL}/milestones/{DOCS}"
    milestone = stored(repo, f"{path}/milestone.json")
    task = stored(repo, f"{path}/tasks/2.json")
    dropped = write(repo, "goals_write", action="move", item={**task, "status": "dropped"}, why="covered elsewhere", target={"kind": "task"})["item"]
    write(repo, "goals_write", action="set", item={**dropped, "title": "Cut from the plan"}, target={"kind": "task"})
    without_reason = {**stored(repo, f"{path}/tasks/2.1.json"), "status": "dropped"}
    write_json(repo / ".legion/state" / path / "tasks/2.1.json", without_reason)
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Record a cut without a reason")
    if status == "done":
        goal = write(repo, "goals_write", action="add", item={"title": "Extracted goal"}, target={"kind": "goal"}, intent="Extract the milestone.")["item"]
        milestone = write(repo, "goals_write", action="move", item=milestone, target={"kind": "milestone", "goalId": goal["id"]})["item"]
        path = f"goals/{goal['id']}/milestones/{DOCS}"
        milestone = write(repo, "goals_write", action="move", item={**milestone, "status": "done"}, target={"kind": "milestone"})["item"]
    else:
        milestone["status"] = "dropped"
        write_json(repo / ".legion/state" / path / "milestone.json", milestone)
    history_file = f"goals-{datetime.now(UTC).year}.md"
    target = {"kind": "milestone", "historyFile": history_file}
    before = commits(owner)

    receipt = write(repo, "goals_write", action="close", item=milestone, why="milestone settled", target=target)
    refuse(repo, "goals_write", "changed since you read it; read it again", action="close", item=milestone, why="milestone settled", target=target)

    assert receipt == {"id": DOCS, "outcome": status}
    assert not (repo / ".legion/state" / path).exists()
    assert commits(owner) == before + 1
    closed = write(repo, "goals", action="list", all=True)["closed"]
    assert sorted((row["id"], row["title"], row["outcome"], row["why"]) for row in closed if row["kind"] == "task") == [
        ("2", "Cut from the plan", "dropped", "covered elsewhere"),
        ("2.1", "Fix links", "dropped", "milestone settled"),
    ]
    rows = (repo / ".legion/state/history" / history_file).read_text(encoding="utf-8").splitlines()
    assert all("| task |" in row for row in rows[-3:-1])
    assert f"| {DOCS} | milestone |" in rows[-1]


def test_goal_closes_once_its_milestones_are_closed(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    history_file = f"goals-{datetime.now(UTC).year}.md"
    goal = write(repo, "goals_write", action="add", item={"title": "Ship it"}, target={"kind": "goal"}, intent="Ship the goal.")["item"]
    milestone = write(repo, "goals_write", action="add", item={"title": "First"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Ship the first milestone.")["item"]
    write(repo, "goals_write", action="reorder", target={"kind": "milestone", "goalId": goal["id"], "order": [milestone["id"]]})
    milestone = finish(repo, milestone, {"kind": "milestone"})
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    refuse(repo, "goals_write", "has unclosed milestones", action="move", item={**goal, "status": "dropped"}, why="gone", target={"kind": "goal"})
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head
    goal = finish(repo, goal, {"kind": "goal"})
    before, head = snapshot(repo), git(owner, "rev-parse", "HEAD")
    refuse(repo, "goals_write", "has unclosed milestones", action="close", item=goal, why="shipped", target={"kind": "goal", "historyFile": history_file})
    assert snapshot(repo) == before
    assert git(owner, "rev-parse", "HEAD") == head
    write(repo, "goals_write", action="close", item=milestone, why="shipped", target={"kind": "milestone", "historyFile": history_file})
    closed = write(repo, "goals_write", action="close", item=goal, why="shipped", target={"kind": "goal", "historyFile": history_file})
    assert closed == {"id": goal["id"], "outcome": "done"}
    assert subject(owner) == 'goals: close "Ship it"'
    assert not (repo / ".legion/state/goals" / goal["id"]).exists()
    rows = (repo / ".legion/state/history" / history_file).read_text(encoding="utf-8")
    assert f"| {goal['id']} | goal | Ship it | - |" in rows
    assert f"| {milestone['id']} | milestone | First | Ship it |" in rows


def test_goal_with_an_open_sibling_milestone_cannot_close(repo: Path) -> None:
    goal = write(repo, "goals_write", action="add", item={"title": "Ship it"}, target={"kind": "goal"}, intent="Ship the goal.")["item"]
    first = write(repo, "goals_write", action="add", item={"title": "First"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Ship the first milestone.")["item"]
    second = write(repo, "goals_write", action="add", item={"title": "Second"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Ship the next milestone.")["item"]
    write(repo, "goals_write", action="reorder", target={"kind": "milestone", "goalId": goal["id"], "order": [first["id"], second["id"]]})
    first = finish(repo, first, {"kind": "milestone"})
    write(repo, "goals_write", action="close", item=first, why="shipped", target={"kind": "milestone", "historyFile": f"goals-{datetime.now(UTC).year}.md"})
    goal = finish(repo, goal, {"kind": "goal"})
    refuse(repo, "goals_write", "has unclosed milestones", action="close", item=goal, why="shipped", target={"kind": "goal", "historyFile": f"goals-{datetime.now(UTC).year}.md"})


def test_failed_commit_reports_one_plain_error(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    hook = Path(git(owner, "rev-parse", "--git-path", "hooks/pre-commit"))
    hook = hook if hook.is_absolute() else owner / hook
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    head = git(owner, "rev-parse", "HEAD")
    refuse(
        repo, "backlog_write", "strategy change could not be committed; retry after checking Git", action="add", item={"title": "Hooked", "origin": "owner", "reason": "r"}, intent="Park this request."
    )
    assert git(owner, "rev-parse", "HEAD") == head
    hook.unlink()
    write(repo, "backlog_write", action="add", item={"title": "Retried", "origin": "owner", "reason": "r"}, intent="Park the request again.")
    assert subject(owner) == 'backlog: add "Retried"'


def test_state_commit_preserves_staged_work(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    unrelated = owner / "notes.txt"
    unrelated.write_text("staged", encoding="utf-8")
    git(owner, "add", "notes.txt")
    other = repo / ".legion/state/history" / "scratch.md"
    other.write_text("modified but not staged", encoding="utf-8")
    write(repo, "backlog_write", action="add", item={"title": "Staged test", "origin": "owner", "reason": "r"}, intent="Park the test request.")
    assert git(owner, "diff", "--cached", "--name-only") == "notes.txt"
    assert "notes.txt" not in git(owner, "show", "--name-only", "--format=", "HEAD")
    assert other.read_text(encoding="utf-8") == "modified but not staged"
    assert "scratch.md" not in git(owner, "show", "--name-only", "--format=", "HEAD")


def test_concurrent_writers_get_one_winner(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "shared")
    home = tmp_path / "home"
    home.mkdir()
    source = stored(repo, f"backlog/{ITEM_ONE}.json")
    hosts = [Connection(home), Connection(home)]
    # Closing and picking up the same revision race; exactly one write may succeed.
    arguments = [
        ("backlog_write", {"action": "close", "item": source, "why": "gone", "repo": str(repo)}),
        ("backlog_write", {"action": "pick_up", "item": source, "target": {"kind": "goal"}, "repo": str(repo)}),
    ]
    try:
        for host in hosts:
            host.ready()
        for number, (host, (tool, call_arguments)) in enumerate(zip(hosts, arguments, strict=True), 10):
            host.send("tools/call", {"name": tool, "arguments": call_arguments}, number)
        results = [host.receive(number)["result"] for number, host in enumerate(hosts, 10)]
    finally:
        for host in hosts:
            host.close()
    assert sorted(bool(result["isError"]) for result in results) == [False, True]
    loser = next(result for result in results if result["isError"])
    assert "changed since you read it" in loser["content"][0]["text"]
    assert int(git(repo, "rev-list", "--count", "HEAD")) == 2
    assert git(repo, "status", "--porcelain", "--", ".legion/state") == ""


def test_each_write_leaves_history_unrewritten(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    path = repo / ".legion/state/history"
    existing = (path / "backlog-2026.md").read_text(encoding="utf-8")
    entry = stored(repo, f"backlog/{ITEM_TWO}.json")
    write(repo, "backlog_write", action="close", item=entry, why="done")
    assert (path / "backlog-2026.md").read_text(encoding="utf-8").startswith(existing)
    assert subject(owner) == 'backlog: close "Dark mode"'
