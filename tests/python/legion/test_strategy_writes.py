import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, cast

import anyio
import pytest
from click.testing import CliRunner
from app_fakes import make_link
from jsonschema import Draft202012Validator
from launch_fakes import authorize, fixture_caller, register_launch
from legion.cli import main
from legion.core._launch_record import launch_path
from legion.core._run import RunResult, run_command
from legion.core._strategy_models import TITLE_LIMIT
from legion.mcp.server import build
from legion.services.repository import _repository
from legion.services.stores import Stores
from legion.services.strategy import (
    StrategyError,
    _publishing,
    _read,
    _safe_files,
    backlog_list,
    backlog_show,
    goals_list,
    goals_show,
)
from legion.services.strategy import (
    activity as read_activity,
)
from legion.services.strategy._activity import repair, session
from legion.services.strategy._places import Places
from legion.services.strategy._planned_change import ChangePlanner
from legion.services.strategy._safe_files import SafeFiles
from legion.services.strategy._write import write_request
from legion.services.strategy._write_inputs import Target, validate_write
from legion.services.strategy._write_models import (
    Change,
    Files,
    Outcome,
)
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent
from mcp_protocol_fake import Connection
from strategy_fixtures import (
    CLOSED_GOAL,
    DOCS,
    GOAL,
    ITEM_ONE,
    ITEM_TWO,
    POLISH,
    REVIEW,
    SIDE,
    SMALL_COUNTER,
    SMALL_FOLDER,
    SMALL_GOAL,
    SMALL_MILESTONE,
    SMALL_ORDER,
    history,
    item,
    seed,
    write_json,
    write_scaffold,
    write_strategy,
)
from waiting import eventually

Mode = Literal["private", "shared"]

# Decision tests plan each change with `ChangePlanner` on a plain folder and apply it with `SafeFiles`: no Git.
# Tests marked `integration` go through the MCP server and real Git: ownership, publishing, rollback and writers.


def git(folder: Path, *args: str) -> str:
    result = run_command("git", ["--literal-pathspecs", "-C", str(folder), *args])
    assert result.exit_code == 0, result.error
    return result.output.strip()


def init_repo(folder: Path) -> None:
    folder.mkdir()
    git(folder, "init", "--quiet")
    git(folder, "config", "user.name", "Fixture Owner")
    git(folder, "config", "user.email", "fixture@example.invalid")


def plain_repo(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = root / "repo"
    repo.mkdir()
    write_scaffold(repo)
    seed(repo)
    history(repo / ".legion/state")
    authorize(repo, monkeypatch)
    return repo


def make_repo(root: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch) -> Path:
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
    authorize(repo, monkeypatch)
    return repo


@pytest.fixture
def plain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return plain_repo(tmp_path, monkeypatch)


@pytest.fixture(params=["private", "shared"])
def mode(request: pytest.FixtureRequest) -> Mode:
    return request.param


@pytest.fixture
def repo(tmp_path: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch) -> Path:
    return make_repo(tmp_path, mode, monkeypatch)


@pytest.fixture
def shared_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return make_repo(tmp_path, "shared", monkeypatch)


def owner_of(repo: Path, mode: Mode) -> Path:
    return repo if mode == "shared" else repo / ".legion"


def initialize_activity(repo: Path) -> None:
    with session(repo, operation="read"):
        pass


def call(repo: Path, tool: str, arguments: dict[str, Any], *, use_cwd: bool = False, meta: dict[str, Any] | None = None, home: Path | None = None) -> tuple[bool, Any]:
    result: dict[str, Any] = {}

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home or repo.parent)) as session:
            reply = await session.call_tool(tool, arguments if use_cwd else {**arguments, "repo": str(repo)}, meta=meta)
            if reply.isError:
                assert len(reply.content) == 1
                assert isinstance(reply.content[0], TextContent)
                result["value"] = (True, reply.content[0].text)
            else:
                result["value"] = (False, reply.structuredContent)

    anyio.run(check)
    return result["value"]


def mcp_write(repo: Path, tool: str, **arguments: Any) -> dict[str, Any]:
    failed, value = call(repo, tool, arguments)
    assert not failed, value
    return value


def mcp_refuse(repo: Path, tool: str, message: str, **arguments: Any) -> None:
    failed, value = call(repo, tool, arguments)
    assert failed
    assert message in value, value


def snapshot(repo: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in (repo / ".legion/state").rglob("*") if path.is_file()}


def plan(repo: Path, tool: str, **arguments: Any) -> Outcome:
    # Plans one change exactly as the MCP tool hands it to the service.
    group: Literal["goals", "backlog"] = "goals" if tool == "goals_write" else "backlog"
    sent = {"tags": {}, **{name: value for name, value in arguments.items() if value is not None}}
    item = validate_write(group, sent)
    planner = ChangePlanner(Places(repo / ".legion/state"), lambda _names: {}, {})
    return planner.plan(group, sent["action"], item, sent.get("why"), sent.get("intent"))


def data(outcome: Outcome) -> dict[str, Any]:
    return cast(dict[str, Any], outcome.result)


def act(repo: Path, tool: str, **arguments: Any) -> Outcome:
    outcome = plan(repo, tool, **arguments)
    files = SafeFiles(repo / ".legion/state", outcome.change)
    files.apply(files.take_snapshot())
    return outcome


def write(repo: Path, tool: str, **arguments: Any) -> dict[str, Any]:
    return data(act(repo, tool, **arguments))


def refuse(repo: Path, tool: str, message: str, **arguments: Any) -> None:
    before = snapshot(repo)
    with pytest.raises(StrategyError, match=re.escape(message)):
        plan(repo, tool, **arguments)
    assert snapshot(repo) == before


def changed_files(repo: Path, outcome: Outcome) -> set[str]:
    return {path.relative_to(repo / ".legion/state").as_posix() for path in outcome.change.paths}


def subject(owner: Path) -> str:
    return git(owner, "log", "-1", "--format=%s")


def commits(owner: Path) -> int:
    return int(git(owner, "rev-list", "--count", "HEAD"))


def stored(repo: Path, relative: str) -> dict[str, Any]:
    return json.loads((repo / ".legion/state" / relative).read_text(encoding="utf-8"))


def move_item(current: dict[str, Any], status: str) -> dict[str, Any]:
    result = {"result": "Checked."} if status == "done" else {}
    return {"id": current["id"], "revision": current["revision"], "status": status, **result}


@pytest.mark.parametrize("status", ["done", "dropped"])
@pytest.mark.parametrize("source", ["planned", "active", "waiting", "paused"])
def test_refusal_names_open_work_at_every_depth(plain: Path, status: str, source: str) -> None:
    where = f"goals/{GOAL}/goal.json"
    current = {**stored(plain, where), "status": source}
    if source == "waiting":
        current["waitingOn"] = "Review"
    write_json(plain / ".legion/state" / where, current)
    before = snapshot(plain)
    with pytest.raises(StrategyError) as error:
        plan(plain, "goals_write", action="move", item=move_item(current, status), why="No longer needed." if status == "dropped" else None)
    refusal = json.loads(str(error.value))
    assert any(entry["kind"] == "milestone" for entry in refusal["open"])
    assert any(entry["kind"] == "task" for entry in refusal["open"])
    assert "owner" in refusal["ask"]
    assert snapshot(plain) == before


FORCE_GOAL = f"goals/{GOAL}"
FORCE_MILESTONE = f"{FORCE_GOAL}/milestones/{DOCS}"


def force_finish(repo: Path, kind: str) -> dict[str, Any]:
    if kind == "goal":
        current = stored(repo, f"{FORCE_GOAL}/goal.json")
        scope = {}
    else:
        current = stored(repo, f"{FORCE_MILESTONE}/milestone.json")
        scope = {"goalId": GOAL}
    return {"action": "move", "item": {**move_item(current, "done"), **scope}, "tags": goals_show(repo, current["id"]).tags}


def open_refusal(repo: Path, request: dict[str, Any]) -> dict[str, Any]:
    before = snapshot(repo)
    with pytest.raises(StrategyError) as error:
        force_write(repo, request)
    assert snapshot(repo) == before
    return json.loads(str(error.value))


def force_write(repo: Path, request: dict[str, Any]) -> dict[str, Any]:
    return write_request("goals", {**request, "repo": str(repo)}, Stores(repo.parent), fixture_caller(repo.parent))


@pytest.mark.integration
@pytest.mark.parametrize(("kind", "already_done"), [("goal", False), ("milestone", False), ("goal", True)], ids=["goal", "milestone", "done-goal"])
def test_force_drops_only_what_was_open(shared_repo: Path, kind: str, already_done: bool) -> None:
    repo = shared_repo
    if already_done:
        path = f"{FORCE_GOAL}/goal.json"
        write_json(repo / ".legion/state" / path, {**stored(repo, path), "status": "done", "result": "Checked earlier.", "finishedAt": "2026-11-02T09:00:00Z"})
        git(repo, "add", f".legion/state/{path}")
        git(repo, "commit", "--quiet", "-m", "Save an older done goal")
    request = force_finish(repo, kind)
    if already_done:
        del request["item"]["result"]
    refusal = open_refusal(repo, request)
    owner = repo
    assert "Settle running members" in refusal["ask"]
    assert refusal["revision"] == request["item"]["revision"]
    if kind == "goal":
        assert refusal["tags"]["goals/order.json"] == request["tags"]["goals/order.json"]
    count = commits(owner)
    done_before = stored(repo, f"{FORCE_MILESTONE}/tasks/1.json")
    answer = mcp_write(repo, "goals_write", **{**request, "tags": refusal["tags"], "force": True, "why": "The remaining work is optional."})
    assert commits(owner) == count + 1
    assert answer["id"] == request["item"]["id"]
    assert answer["outcome"] == "done"
    assert answer["dropped"] == [entry["key"] for entry in refusal["open"]]
    assert answer["tags"]
    if kind == "goal":
        record = (repo / ".legion/state" / answer["history"]).read_text(encoding="utf-8")
        assert 'outcome: "dropped"' in record
        assert 'reason: "The remaining work is optional."' in record
        assert 'waitingOn: "CI"' in record
        assert 'outcome: "done"' in record
        if already_done:
            assert 'result: "Checked earlier."' in record
            assert 'finished: "2026-11-02T09:00:00Z"' in record
    else:
        dropped = stored(repo, f"{FORCE_MILESTONE}/tasks/3.json")
        assert dropped["status"] == "dropped"
        assert dropped["waitingOn"] == "CI"
        assert dropped["result"] == "The remaining work is optional."
        assert dropped["finishedAt"] == answer["item"]["finishedAt"]
        assert stored(repo, f"{FORCE_MILESTONE}/tasks/1.json") == done_before
        assert git(owner, "diff", "--diff-filter=D", "--name-only", "HEAD^", "HEAD") == ""


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"force": True}, "reason is required"),
        ({"force": True, "why": " "}, "reason is required"),
        ({"force": "true", "why": "Optional."}, "send a boolean"),
        ({"force": False, "why": "Optional."}, "not used with done"),
        ({"force": True, "why": "x" * 1001}, "1000"),
    ],
)
def test_force_needs_a_reason(plain: Path, extra: dict[str, Any], message: str) -> None:
    refuse(plain, "goals_write", message, action="move", item={"id": GOAL, "revision": 1, "status": "done", "result": "Checked."}, **extra)


@pytest.mark.parametrize("kind", ["goal", "milestone"])
@pytest.mark.parametrize("change", ["edit", "add", "remove", "finish", "order", "note", "revision", "incomplete tags"])
def test_force_refuses_a_changed_list(tagged_repo: Path, kind: str, change: str) -> None:
    state = tagged_repo / ".legion/state"
    request = force_finish(tagged_repo, kind)
    refusal = open_refusal(tagged_repo, request)
    task = f"{FORCE_MILESTONE}/tasks/2.json"
    before_task = stored(tagged_repo, task)
    if change in ("edit", "finish"):
        updates = {"title": "Edited"} if change == "edit" else {"status": "done"}
        write_json(state / task, {**before_task, **updates})
    elif change == "remove":
        (state / task).unlink()
    elif change == "add":
        write_json(state / FORCE_MILESTONE / "tasks/4.json", {**before_task, "id": "4"})
    elif change == "order":
        order = state / FORCE_MILESTONE / "tasks/order.json"
        order.unlink()
        refusal = open_refusal(tagged_repo, force_finish(tagged_repo, kind))
        write_json(order, [])
    elif change == "note":
        (state / FORCE_MILESTONE / "tasks/2.md").write_text("Keep these words.", encoding="utf-8")
    elif change == "revision":
        root = FORCE_GOAL if kind == "goal" else FORCE_MILESTONE
        path = f"{root}/{kind}.json"
        write_json(state / path, {**stored(tagged_repo, path), "revision": 2})
    tags = {} if change == "incomplete tags" else refusal["tags"]
    retry = {**request, "tags": tags, "force": True, "why": "Optional."}
    fresh = open_refusal(tagged_repo, retry)
    assert fresh == open_refusal(tagged_repo, force_finish(tagged_repo, kind))
    assert (fresh["tags"] == refusal["tags"]) == (change == "incomplete tags")


@pytest.mark.parametrize("status", ["done", "dropped"])
@pytest.mark.parametrize("kind", ["goal", "milestone"])
def test_force_without_open_children_uses_normal_finish_rules(tagged_repo: Path, kind: str, status: str) -> None:
    state = tagged_repo / ".legion/state"
    for number in ("2.1", "3"):
        (state / FORCE_MILESTONE / f"tasks/{number}.json").unlink()
    if kind == "goal":
        for milestone in (DOCS, REVIEW, POLISH):
            path = f"{FORCE_GOAL}/milestones/{milestone}/milestone.json"
            write_json(state / path, {**stored(tagged_repo, path), "status": "done"})
        (state / FORCE_GOAL / f"milestones/{REVIEW}/tasks/1.json").unlink()
    request = force_finish(tagged_repo, kind)
    refusal = open_refusal(tagged_repo, request)
    (state / FORCE_MILESTONE / "tasks/2.json").unlink()
    payload = {**request["item"], "status": status}
    if status == "dropped":
        del payload["result"]
    before = snapshot(tagged_repo)
    hint = " and why" if status == "done" else " and keep why"
    with pytest.raises(StrategyError, match=f"nothing inside is open; retry without force{hint}"):
        force_write(tagged_repo, {**request, "item": payload, "tags": refusal["tags"], "force": True, "why": "Optional."})
    assert snapshot(tagged_repo) == before


def test_force_ignores_changes_elsewhere(tagged_repo: Path) -> None:
    request = force_finish(tagged_repo, "milestone")
    request["tags"] = open_refusal(tagged_repo, request)["tags"]
    file = f"goals/{SIDE}/goal.json"
    request["tags"].update(goals_show(tagged_repo, SIDE).tags)
    request["tags"][f"{FORCE_MILESTONE}/tasks/99.md"] = "none"
    write_json(tagged_repo / ".legion/state" / file, {**stored(tagged_repo, file), "title": "Other work"})
    answer = force_write(tagged_repo, {**request, "force": True, "why": "Optional."})
    assert answer["dropped"] == [f"{DOCS}/{number}" for number in ("2", "2.1", "3")]


@pytest.mark.integration
def test_force_keeps_the_unsaved_file_check(shared_repo: Path) -> None:
    initialize_activity(shared_repo)
    note = shared_repo / ".legion/state" / FORCE_MILESTONE / "tasks/2.md"
    note.write_text("Unsaved owner words.", encoding="utf-8")
    request = force_finish(shared_repo, "goal")
    before = snapshot(shared_repo)
    mcp_refuse(shared_repo, "goals_write", "commit or restore", **request, force=True, why="Optional.")
    assert snapshot(shared_repo) == before


def test_a_large_refusal_points_to_show(tagged_repo: Path) -> None:
    state = tagged_repo / ".legion/state"
    tasks = state / FORCE_MILESTONE / "tasks"
    for path in tasks.glob("*.json"):
        path.unlink()
    for number in range(1, 201):
        key = str(number)
        write_json(tasks / f"{key}.json", item(key, "Check the published guide", "planned", goalId=GOAL, milestoneId=DOCS))
        (tasks / f"{key}.md").write_text("Owner words.", encoding="utf-8")
    initialize_activity(tagged_repo)
    current = stored(tagged_repo, f"{FORCE_MILESTONE}/milestone.json")
    request: dict[str, Any] = {"action": "move", "item": {**move_item(current, "done"), "goalId": GOAL}, "tags": {}}
    refusal = open_refusal(tagged_repo, request)
    assert len(refusal["open"]) == 200
    assert "tags" not in refusal
    assert f"goals show {DOCS}" in refusal["ask"]
    assert len(json.dumps(refusal, indent=2)) <= 40_000
    parent = {"action": "move", "item": move_item(stored(tagged_repo, f"{FORCE_GOAL}/goal.json"), "done"), "tags": {}}
    assert "Read hidden tasks by exact milestone ID" in open_refusal(tagged_repo, parent)["ask"]

    # The first refusal cannot authorize a retry: it contains no tags.
    write_json(tasks / "201.json", item("201", "Added after the refusal", "planned", goalId=GOAL, milestoneId=DOCS))
    write_json(state / FORCE_MILESTONE / "milestone.json", {**current, "revision": 2})
    ask = refusal["ask"]
    assert ask.index(f"Read goals show {DOCS} first") < ask.index("Show the owner") < ask.index("After the yes")
    assert "revision and tags of that same read" in ask
    report = goals_show(tagged_repo, DOCS)
    assert report.goal is not None
    [milestone] = report.goal.milestones or []
    approved = [f"{DOCS}/{task.id}" for task in milestone.tasks or [] if task.status not in ("done", "dropped")]
    assert approved[-1] == f"{DOCS}/201"
    assert len(approved) == 201
    assert milestone.revision != refusal["revision"]
    confirmed = {
        **request,
        "item": {**request["item"], "revision": milestone.revision},
        "tags": report.tags,
        "force": True,
        "why": "The owner approved this list.",
    }
    answer = force_write(tagged_repo, confirmed)
    assert answer["dropped"] == approved


def test_force_cannot_change_a_milestones_parent(plain: Path) -> None:
    refuse(
        plain,
        "goals_write",
        "force: not accepted",
        action="move",
        item={"id": DOCS, "goalId": GOAL, "revision": 1, "status": "done", "result": "Checked."},
        target={"goalId": SIDE},
        force=True,
        why="Optional.",
    )


def test_force_on_an_already_finished_item_skips(tagged_repo: Path) -> None:
    path = f"{FORCE_MILESTONE}/milestone.json"
    write_json(tagged_repo / ".legion/state" / path, {**stored(tagged_repo, path), "status": "done"})
    request = force_finish(tagged_repo, "milestone")
    before = snapshot(tagged_repo)
    assert force_write(tagged_repo, {**request, "force": True, "why": "Optional."})["skip"] == "already done"
    assert snapshot(tagged_repo) == before


def test_a_built_backlog_item_keeps_its_result(plain: Path) -> None:
    write(plain, "backlog_write", action="move", item=move_item(stored(plain, f"backlog/{ITEM_ONE}.json"), "done"))
    [closed] = backlog_show(plain, ITEM_ONE, True).closed
    assert (closed.outcome, closed.why) == ("done", "Checked.")


ADDS_BY_TOOL = {
    "goals_write": {"action": "add", "item": {"title": "Park it", "description": "Track the request."}, "target": {"kind": "goal"}, "intent": "Park the request."},
    "backlog_write": {"action": "add", "item": {"title": "Park it", "origin": "owner", "reason": "later"}, "intent": "Park the request."},
}


def test_roadmap_add_reports_input_problems_together(tmp_path: Path) -> None:
    failed, message = call(
        tmp_path,
        "backlog_write",
        {"action": "add", "item": {"title": "x" * (TITLE_LIMIT + 1), "status": "open"}, "why": "later"},
    )
    assert failed
    for field in ("tags", "intent", "item.title", "item.origin", "item.reason", "why"):
        assert field in message, message
    assert "item.status: not accepted; omit this field" in message

    failed, message = call(tmp_path, "backlog_write", {"action": "set", "item": {"id": ITEM_ONE}, "intent": "Extra", "why": "Extra", "tags": {}})
    assert failed
    assert message.splitlines() == [
        "Input validation error:",
        "item.revision: required; send this field",
        "intent: not accepted; omit this field",
        "why: not accepted; omit this field",
    ]


@pytest.mark.integration
def test_roadmap_reuses_a_read_task_and_its_parent(shared_repo: Path) -> None:
    shown = goals_show(shared_repo, GOAL)
    assert shown.goal is not None
    assert shown.goal.milestones is not None
    milestone = next(item for item in shown.goal.milestones if item.id == DOCS)
    assert milestone.tasks is not None
    task = next(item for item in milestone.tasks if item.id == "2")
    payload = task.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert "description" not in task.model_dump(mode="json", by_alias=True)
    mcp_refuse(shared_repo, "goals_write", "target.goalId", action="set", item=payload, target={"kind": "task", "goalId": SIDE}, tags=shown.tags)
    result = mcp_write(shared_repo, "goals_write", action="set", item={**payload, "title": "New task title"}, target={"goalId": GOAL}, tags=shown.tags)
    assert result["item"]["title"] == "New task title"
    desired = {**result["item"], "status": "done", "result": "Checked."}
    before = snapshot(shared_repo), commits(shared_repo)
    mcp_refuse(shared_repo, "goals_write", "target.goalId: not accepted", action="move", item=desired, target={"goalId": GOAL}, tags=result["tags"])
    assert (snapshot(shared_repo), commits(shared_repo)) == before
    moved = mcp_write(shared_repo, "goals_write", action="move", item=desired, tags=result["tags"])
    assert moved["item"]["status"] == "done"
    assert "description" not in moved["item"]
    shown = goals_show(shared_repo, DOCS)
    assert shown.goal
    assert shown.goal.milestones
    assert any(entry.id == task.id and entry.status == "done" for entry in shown.goal.milestones[0].tasks or [])


@pytest.mark.integration
def test_roadmap_calls_follow_the_published_action_guide(shared_repo: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(shared_repo.parent)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            exercised: set[tuple[str, str]] = set()

            async def send(tool: str, entry: str, tags: dict[str, str], **values: Any) -> Any:
                action = entry.split(maxsplit=1)[0]
                schema = tools[tool].inputSchema
                description = schema["properties"]["action"]["description"]
                guide = dict(line.split(": ", 1) for line in description.splitlines()[1:])
                args: dict[str, Any] = {"action": action, "repo": str(shared_repo), "tags": tags}
                for field in guide[entry].split():
                    name, _, keys = field.partition("(")
                    if name.endswith("?") and values.get(name[:-1]) is None:
                        continue
                    value = values[name.rstrip("?")]
                    if keys:
                        allowed = keys.removesuffix(")").split(",")
                        assert all(key.endswith("?") or key in value for key in allowed)
                        value = {key: value[key] for key in value if key in {key.rstrip("?") for key in allowed}}
                    args[name.rstrip("?")] = value
                Draft202012Validator(schema).validate(args)
                result = await session.call_tool(tool, args)
                assert not result.isError, result.content
                exercised.add((tool, action))
                return result.structuredContent

            goals = "goals_write"
            task = await send(
                goals,
                "add task",
                goals_list(shared_repo).tags,
                item={"title": "Guide task", "description": "Check the published action guide."},
                target={"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "number": "4"},
            )
            task = await send(goals, "set", task["tags"], item={**task["item"], "title": "Edited task"})
            task = await send(goals, "move", task["tags"], item={**task["item"], "status": "done", "result": "Checked."}, why=None)
            await send(goals, "reorder goal", goals_list(shared_repo).tags, target={"kind": "goal", "order": [SIDE, GOAL]})
            milestone = stored(shared_repo, f"goals/{GOAL}/milestones/{DOCS}/milestone.json")
            moved = await send(goals, "move reparent", goals_show(shared_repo, GOAL).tags, item={"id": DOCS, "revision": milestone["revision"]}, target={"goalId": SIDE}, why=None)
            assert moved["item"]["goalId"] == SIDE

            backlog = "backlog_write"
            parked = await send(backlog, "add", {}, item={"title": "Guide request", "origin": "owner", "reason": "later"}, intent="Track the work.")
            parked = await send(backlog, "set", parked["tags"], item={**parked["item"], "reason": "soon"})
            parked = await send(backlog, "move", parked["tags"], item={**parked["item"], "status": "planned"}, why=None)
            parked_id = parked["item"]["id"]
            await send(backlog, "reorder", backlog_list(shared_repo).tags, target={"order": [parked_id, ITEM_TWO]})
            await send(
                backlog,
                "pick_up goal",
                backlog_list(shared_repo).tags | backlog_show(shared_repo, parked_id).tags,
                item=parked["item"],
                target={"kind": "goal", "description": "Deliver the parked request."},
                why=None,
            )
            await send(
                backlog, "move", backlog_list(shared_repo).tags | backlog_show(shared_repo, ITEM_TWO).tags, item=move_item(stored(shared_repo, f"backlog/{ITEM_TWO}.json"), "dropped"), why="Settled"
            )
            assert exercised == {(name, action) for name in (goals, backlog) for action in tools[name].inputSchema["properties"]["action"]["enum"]}

    anyio.run(check)


@pytest.mark.integration
def test_refusal_is_json_in_both_transports(shared_repo: Path) -> None:
    shown = goals_show(shared_repo, GOAL)
    request = {"action": "move", "item": move_item(stored(shared_repo, f"goals/{GOAL}/goal.json"), "done"), "tags": shown.tags, "repo": str(shared_repo)}
    failed, message = call(shared_repo, "goals_write", request)
    assert failed
    assert "owner" in json.loads(message)["ask"]
    path = shared_repo.parent / "finish.json"
    write_json(path, request)
    result = CliRunner().invoke(main, ["--home", str(shared_repo.parent), "mcp", "goals_write", "--input", str(path)])
    assert result.exit_code == 1
    assert json.loads(result.output)["error"]["message"] == message


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["goals_write", "backlog_write"])
def test_write_without_tags_is_refused_through_mcp(shared_repo: Path, tool: str) -> None:
    before = snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")
    failed, value = call(shared_repo, tool, ADDS_BY_TOOL[tool])
    assert failed
    assert "tags: required" in value
    assert (snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")) == before
    # The same request is valid once it carries the empty map.
    assert not call(shared_repo, tool, {**ADDS_BY_TOOL[tool], "tags": {}})[0]


@pytest.mark.integration
def test_write_refuses_a_repository_without_orchestration(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Fixture")
    head = git(repo, "rev-parse", "HEAD")

    failed, value = call(repo, "backlog_write", {**ADDS_BY_TOOL["backlog_write"], "tags": {}})

    assert failed, value
    assert value == "Error executing tool backlog_write: This folder has no usable .legion setup. In a Git repository, legion repository setup creates it."
    assert not (repo / ".legion").exists()
    assert git(repo, "rev-parse", "HEAD") == head


@pytest.mark.integration
@pytest.mark.parametrize("use_cwd", [False, True])
def test_write_from_a_subfolder_uses_the_owning_repository(repo: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch, use_cwd: bool) -> None:
    owner = owner_of(repo, mode)
    before = commits(owner)
    sub = repo / "sub"
    sub.mkdir()
    if use_cwd:
        monkeypatch.chdir(sub)

    arguments = {"action": "add", "item": {"title": "Park it", "origin": "owner", "reason": "later"}, "intent": "Park the request.", "tags": {}}
    failed, value = call(sub, "backlog_write", arguments, use_cwd=use_cwd, home=repo.parent)

    assert not failed, value
    created = value["item"]
    assert stored(repo, f"backlog/{created['id']}.json") == created
    assert not (sub / ".legion").exists()
    assert commits(owner) == before + 1


@pytest.mark.integration
def test_each_action_publishes_one_commit(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)

    def changed(name: str) -> str:
        return git(owner, "show", "--format=", "--name-only", name)

    before = commits(owner)
    goal = mcp_write(repo, "goals_write", action="add", item={"title": "New goal", "description": "Track the next release."}, target={"kind": "goal"}, intent="Start a new goal.", tags={})
    assert commits(owner) == before + 1
    assert subject(owner) == 'goals: add "New goal"'
    path = Path(goal["markdown"])
    assert path == repo / ".legion/state/goals" / goal["item"]["id"] / "goal.md"
    assert set(changed("HEAD").splitlines()) == {path.relative_to(owner).as_posix(), path.with_suffix(".json").relative_to(owner).as_posix()}
    assert git(owner, "show", f"HEAD:{path.relative_to(owner).as_posix()}") == "> Start a new goal."
    assert json.loads(git(owner, "show", f"HEAD:{path.with_suffix('.json').relative_to(owner).as_posix()}")) == goal["item"]

    entry = mcp_write(repo, "backlog_write", action="add", item={"title": "Idea", "origin": "owner", "reason": "later"}, intent="Park this idea.", tags={})["item"]
    assert subject(owner) == 'backlog: add "Idea"'
    entry = mcp_write(repo, "backlog_write", action="set", item={**entry, "reason": "sooner"}, tags=backlog_show(repo, entry["id"]).tags)["item"]
    before = commits(owner)
    assert mcp_write(repo, "backlog_write", action="set", item={**entry}, tags=backlog_show(repo, entry["id"]).tags)["skip"] == "already done"
    assert commits(owner) == before
    entry = mcp_write(repo, "backlog_write", action="move", item={**entry, "status": "planned"}, tags=backlog_show(repo, entry["id"]).tags)["item"]
    mcp_write(repo, "backlog_write", action="reorder", target={"order": [entry["id"], ITEM_TWO]}, tags=backlog_list(repo).tags)
    assert subject(owner) == 'backlog: reorder "Backlog"'

    source = stored(repo, f"backlog/{ITEM_ONE}.json")
    before = commits(owner)
    mcp_write(
        repo,
        "backlog_write",
        action="pick_up",
        item=source,
        target={"kind": "goal", "description": "Deliver the parked request."},
        why="the owner chose it",
        tags=backlog_show(repo, ITEM_ONE).tags | backlog_list(repo).tags,
    )
    assert commits(owner) == before + 1
    files = changed("HEAD")
    assert f"backlog/{ITEM_ONE}.json" in files
    assert "history/" not in files

    mcp_write(repo, "backlog_write", action="move", item=move_item(entry, "dropped"), why="done", tags=backlog_show(repo, entry["id"]).tags | backlog_list(repo).tags)
    assert subject(owner) == 'backlog: drop "Idea"'
    assert re.search(r"history/\d{8}-\d{4}-backlog-idea\.md", changed("HEAD"))
    assert git(owner, "status", "--porcelain") == ""


# One state for each source status: the item is written straight to disk, then moved.
LEGAL = [
    ("goal", "planned", "active"),
    ("goal", "planned", "done"),
    ("goal", "planned", "dropped"),
    ("goal", "active", "waiting"),
    ("goal", "active", "paused"),
    ("goal", "active", "done"),
    ("goal", "active", "dropped"),
    ("goal", "waiting", "active"),
    ("goal", "waiting", "done"),
    ("goal", "waiting", "dropped"),
    ("goal", "paused", "active"),
    ("goal", "paused", "done"),
    ("goal", "paused", "dropped"),
    ("milestone", "planned", "active"),
    ("milestone", "planned", "done"),
    ("milestone", "planned", "dropped"),
    ("milestone", "active", "waiting"),
    ("milestone", "active", "paused"),
    ("milestone", "active", "done"),
    ("milestone", "active", "dropped"),
    ("milestone", "waiting", "active"),
    ("milestone", "waiting", "done"),
    ("milestone", "waiting", "dropped"),
    ("milestone", "paused", "active"),
    ("milestone", "paused", "done"),
    ("milestone", "paused", "dropped"),
    ("task", "planned", "active"),
    ("task", "planned", "done"),
    ("task", "planned", "dropped"),
    ("task", "active", "waiting"),
    ("task", "active", "paused"),
    ("task", "active", "done"),
    ("task", "active", "dropped"),
    ("task", "waiting", "active"),
    ("task", "waiting", "done"),
    ("task", "waiting", "dropped"),
    ("task", "paused", "active"),
    ("task", "paused", "done"),
    ("task", "paused", "dropped"),
    ("backlog", "open", "planned"),
    ("backlog", "planned", "open"),
    ("backlog", "planned", "done"),
    ("backlog", "open", "dropped"),
]
ILLEGAL = [
    ("task", "done", "active"),
    ("goal", "done", "active"),
    ("task", "dropped", "active"),
    ("backlog", "open", "open"),
]
NEW_GOAL = "20261105-100000-e001"
NEW_MILESTONE = "20261105-100100-e002"


def prepare(repo: Path, kind: str, status: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    # Returns the tool, the item as stored and the target describing it.
    notes = {"waitingOn": "CI"} if status == "waiting" else {}
    if status == "paused":
        notes = {"pauseNote": "Take up the draft.", "pausedAt": "2026-11-04T10:10:00Z"}
    state = repo / ".legion/state"
    if kind == "goal":
        stored_item = item(NEW_GOAL, "Moves", status, **notes)
        write_json(state / "goals" / NEW_GOAL / "goal.json", stored_item)
    elif kind == "milestone":
        stored_item = item(NEW_MILESTONE, "Moves", status, goalId=GOAL, **notes)
        write_json(state / "goals" / GOAL / "milestones" / NEW_MILESTONE / "milestone.json", stored_item)
    elif kind == "task":
        stored_item = item("9", "Moves", status, goalId=GOAL, milestoneId=REVIEW, **notes)
        write_json(state / "goals" / GOAL / "milestones" / REVIEW / "tasks" / "9.json", stored_item)
    else:
        write_json(state / "backlog" / "20261105-100200-e003.json", item("20261105-100200-e003", "Moves", status, origin="owner", reason="asked"))
        stored_item = item("20261105-100200-e003", "Moves", status, origin="owner", reason="asked")
    return ("backlog_write" if kind == "backlog" else "goals_write"), stored_item, ({} if kind == "backlog" else {"kind": kind})


@pytest.mark.parametrize("stage", ["Plan dry-run", "Milestone gate", "Gate fixes", "Performance check"])
def test_milestone_stage_set_and_read(plain: Path, stage: str) -> None:
    report = goals_show(plain, GOAL)
    assert report.problems == []
    assert report.goal
    assert report.goal.milestones
    milestone = report.goal.milestones[0]
    assert milestone.id == DOCS
    assert milestone.stage is None

    updated = write(plain, "goals_write", action="set", item={**milestone.model_dump(by_alias=True), "stage": stage}, target={"kind": "milestone"})["item"]
    assert updated["stage"] == stage
    assert updated["revision"] == milestone.revision + 1
    milestones = goals_list(plain).goals[0].milestones
    assert milestones
    assert milestones[0].stage == stage


@pytest.mark.parametrize(("status", "stage", "error"), [("active", "Reviewing reports", "stage: Input should be"), ("planned", "Research", "stage is only allowed")])
def test_milestone_stage_refuses_invalid_set(plain: Path, status: str, stage: str, error: str) -> None:
    tool, current, target = prepare(plain, "milestone", status)
    refuse(plain, tool, error, action="set", item={**current, "stage": stage}, target=target)


@pytest.mark.parametrize("status", ["waiting", "paused", "done", "dropped"])
def test_milestone_stage_on_move(plain: Path, status: str) -> None:
    tool, current, target = prepare(plain, "milestone", "active")
    staged = write(plain, tool, action="set", item={**current, "stage": "Spec"}, target=target)["item"]
    moving = move_item(staged, status)
    if status == "waiting":
        moving["waitingOn"] = "Owner approval"
    if status == "paused":
        moving["pauseNote"] = "Continue the spec review."
    receipt = write(plain, tool, action="move", item=moving, why="Scope settled" if status == "dropped" else None, target=target)
    report = goals_list(plain, all_items=True)
    assert report.problems == []
    resident = next((m for m in report.goals[0].milestones or [] if m.id == current["id"]), None)
    if status in ("done", "dropped"):
        assert resident
        assert resident.stage is None
        assert "stage" not in receipt["item"]
    else:
        assert resident
        assert resident.stage == "Spec"


@pytest.mark.parametrize(("kind", "source", "destination"), LEGAL)
def test_move_table(plain: Path, kind: str, source: str, destination: str) -> None:
    tool, current, target = prepare(plain, kind, source)
    desired = move_item(current, destination)
    if destination == "waiting":
        desired["waitingOn"] = "the owner"
    if destination == "paused":
        desired["pauseNote"] = "Continue the review."
    arguments: dict[str, Any] = {"action": "move", "item": desired}
    if target:
        arguments["target"] = target
    if destination == "done":
        refuse(plain, tool, "why: not used with done; put it into item.result", **arguments, why="Extra context.")
    if destination == "dropped":
        refuse(plain, tool, "a reason is required", **arguments)
        arguments["why"] = "not needed"
    outcome = act(plain, tool, **arguments)
    result = data(outcome)
    assert outcome.subject.startswith(("goals: ", "backlog: "))
    if destination in ("done", "dropped") and kind in ("goal", "backlog"):
        assert result == {"id": current["id"], "outcome": destination, "history": result["history"]}
        assert (plain / ".legion/state" / result["history"]).is_file()
        folder = plain / ".legion/state" / ("goals" if kind == "goal" else "backlog")
        assert not (folder / (NEW_GOAL if kind == "goal" else f"{current['id']}.json")).exists()
    else:
        expected = {**current, "status": destination, "revision": 2}
        if source == "paused":
            expected.pop("pauseNote")
            expected.pop("pausedAt")
        if destination not in ("done", "dropped"):
            expected.pop("waitingOn", None)
        if destination == "waiting":
            expected["waitingOn"] = "the owner"
        if destination == "paused":
            expected.update(pauseNote=desired["pauseNote"], pausedAt=result["item"]["pausedAt"])
        if destination in ("done", "dropped"):
            expected["result"] = "Checked." if destination == "done" else "not needed"
            expected["finishedAt"] = result["item"]["finishedAt"]
        assert result["item"] == expected


@pytest.mark.parametrize("kind", ["goal", "milestone", "task"])
def test_pause_needs_a_line_and_resume_clears_it(plain: Path, kind: str) -> None:
    tool, current, target = prepare(plain, kind, "active")
    pause = move_item(current, "paused")
    for extra in ({}, {"pauseNote": " "}, {"pauseNote": "First\u2028Second"}, {"pauseNote": "x" * 201}):
        refuse(plain, tool, "item.pauseNote", action="move", item={**pause, **extra}, target=target)
    paused = write(plain, tool, action="move", item={**pause, "pauseNote": "Draft ready for review."}, target=target)["item"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", paused["pausedAt"])
    refuse(plain, tool, "item.pauseNote cannot be changed by set", action="set", item={**paused, "pauseNote": "Change."}, target=target)
    resumed = write(plain, tool, action="move", item={**paused, "status": "active"}, target=target)["item"]
    assert not {"pauseNote", "pausedAt"} & resumed.keys()


@pytest.mark.integration
@pytest.mark.parametrize("failure", [None, "backlog", "selector"])
def test_finish_proposal_does_not_change_the_finish(shared_repo: Path, monkeypatch: pytest.MonkeyPatch, failure: str | None) -> None:
    folder = shared_repo / f".legion/state/goals/{GOAL}/milestones/{DOCS}"
    task = stored(shared_repo, f"goals/{GOAL}/milestones/{DOCS}/tasks/3.json")
    if failure == "backlog":
        (shared_repo / f".legion/state/backlog/{ITEM_ONE}.json").write_text("{", encoding="utf-8")
        git(shared_repo, "add", ".legion/state/backlog")
        git(shared_repo, "commit", "-m", "Fixture with damaged backlog")
    if failure == "selector":

        def broken(*_args: object) -> None:
            raise RuntimeError("selector failed")

        monkeypatch.setattr(_read, "what_next", broken)
    seen = goals_show(shared_repo, GOAL)
    failed, answer = call(shared_repo, "goals_write", {"action": "move", "item": {**move_item(task, "done"), "goalId": GOAL, "milestoneId": DOCS}, "tags": seen.tags})
    assert not failed, answer
    assert answer["item"]["waitingOn"] == "CI"
    assert json.loads((folder / "tasks/3.json").read_text(encoding="utf-8"))["status"] == "done"
    if failure:
        assert answer["next"] is None
        assert answer["nextProblem"]
    else:
        assert answer["next"]["from"] == "parent"
        assert [item["key"] for item in answer["next"]["items"]] == [f"{DOCS}/2", f"{DOCS}/2.1"]


@pytest.mark.parametrize(("kind", "source", "destination"), ILLEGAL)
def test_illegal_moves_change_nothing(plain: Path, kind: str, source: str, destination: str) -> None:
    tool, current, target = prepare(plain, kind, source)
    desired = move_item(current, destination)
    arguments: dict[str, Any] = {"action": "move", "item": desired, "why": "because"}
    if target:
        arguments["target"] = target
    refuse(plain, tool, f"cannot move {kind} from {source} to {destination}", **arguments)


@pytest.mark.parametrize("kind", ["goal", "milestone", "task"])
@pytest.mark.parametrize("result", [None, " \n ", "x" * 1001], ids=["missing", "blank", "long"])
def test_done_needs_a_result(plain: Path, kind: str, result: str | None) -> None:
    tool, current, target = prepare(plain, kind, "planned")
    sent = {"id": current["id"], "revision": current["revision"], "status": "done", **({"result": result} if result is not None else {})}
    message = "item.result: String should have at most" if result and result.strip() else "item.result" if result else "a result is required"
    refuse(plain, tool, message, action="move", item=sent, target=target)


@pytest.mark.parametrize("kind", ["milestone", "task"])
def test_finished_items_keep_result_and_time(plain: Path, kind: str) -> None:
    tool, current, target = prepare(plain, kind, "active")
    done = write(plain, tool, action="move", item={**move_item(current, "done"), "result": "It works.\nTried twice."}, target=target)["item"]
    assert done["result"] == "It works.\nTried twice."
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", done["finishedAt"])

    # An echo is accepted; a change is not.
    assert write(plain, tool, action="set", item=done, target=target)["skip"] == "already done"
    for field, value in (("result", "Other."), ("finishedAt", "2020-01-01T00:00:00Z")):
        refuse(plain, tool, f"item.{field} cannot be changed by set", action="set", item={**done, field: value}, target=target)


def test_only_a_finish_sets_a_result(plain: Path) -> None:
    tool, current, target = prepare(plain, "task", "planned")
    refuse(plain, tool, "item.result cannot be changed by move", action="move", item={**move_item(current, "active"), "result": "Early."}, target=target)
    refuse(plain, tool, "why: String should have at most 1000", action="move", item=move_item(current, "dropped"), why="x" * 1001, target=target)


def test_a_task_keeps_the_owners_words(plain: Path) -> None:
    where = {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW}
    words = plain / ".legion/state/goals" / GOAL / "milestones" / REVIEW / "tasks/4.md"
    write(plain, "goals_write", action="add", item={"title": "Told", "description": "Keep the words."}, target={**where, "number": "4"}, intent="Do it\ntoday.")
    assert words.read_bytes() == b"> Do it\n> today.\n"
    silent = act(plain, "goals_write", action="add", item={"title": "Silent", "description": "No words."}, target={**where, "number": "5"})
    assert not silent.change.companions


@pytest.mark.parametrize("name", ["notes.md", "goal.md", "tasks/goal.md", "tasks/9.md", "tasks/old/1.json"])
def test_an_unexpected_file_stops_a_removal(plain: Path, name: str) -> None:
    relative = f"goals/{GOAL}/milestones/{REVIEW}"
    state = plain / ".legion/state"
    mark_goal_children_finished(plain)
    stray = state / relative / name
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text("owner notes\n", encoding="utf-8")
    current = stored(plain, f"goals/{GOAL}/goal.json")
    refuse(plain, "goals_write", f"unexpected file {relative}/{name}", action="move", item=move_item(current, "dropped"), why="gone")


def test_move_resolves_duplicate_task_numbers_by_source_parents(plain: Path) -> None:
    relative = f"goals/{GOAL}/milestones/{REVIEW}/tasks/1.json"
    current = {**stored(plain, relative), "revision": 3}
    write_json(plain / ".legion/state" / relative, current)
    target = {"kind": "task"}
    desired = move_item(current, "active")
    refuse(plain, "goals_write", "ambiguous", action="move", item=desired, target=target)
    refuse(plain, "goals_write", "milestoneId", action="move", item={**desired, "goalId": GOAL}, target=target)
    refuse(plain, "goals_write", "item 1 not found", action="move", item={**desired, "goalId": SIDE, "milestoneId": REVIEW}, target=target)
    sibling = f"goals/{GOAL}/milestones/{DOCS}/tasks/1.json"
    before = stored(plain, sibling)
    moved = write(plain, "goals_write", action="move", item={**desired, "goalId": GOAL, "milestoneId": REVIEW}, target=target)
    assert moved["item"] == {**current, "status": "active", "revision": 4}
    assert stored(plain, sibling) == before


def test_move_resolves_duplicate_milestone_ids_by_source_goal(plain: Path) -> None:
    relative = f"goals/{SIDE}/milestones/{REVIEW}/milestone.json"
    current = item(REVIEW, "Side review", "planned", goalId=SIDE)
    write_json(plain / ".legion/state" / relative, current)
    desired = move_item(current, "active")
    target = {"kind": "milestone"}
    refuse(plain, "goals_write", "ambiguous", action="move", item=desired, target=target)
    moved = write(plain, "goals_write", action="move", item={**desired, "goalId": SIDE}, target=target)
    assert moved["item"] == {**current, "status": "active", "revision": 2}
    assert stored(plain, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")["status"] == "planned"


def test_move_refuses_a_nested_lookup_through_a_linked_milestone(plain: Path, tmp_path: Path) -> None:
    folder = plain / ".legion/state/goals" / GOAL / "milestones" / REVIEW
    outside = folder.rename(tmp_path / "linked-milestone")
    try:
        folder.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create symbolic links")
    path = outside / "tasks/1.json"
    before = path.read_bytes()
    refuse(plain, "goals_write", "links are not followed", action="move", item={"id": "1", "revision": 1, "status": "active"}, target={"kind": "task"})
    assert path.read_bytes() == before


@pytest.mark.parametrize("revision", [None, True, "1", 1.0, 0])
def test_move_requires_a_strict_revision(plain: Path, revision: object) -> None:
    refuse(plain, "goals_write", "revision", action="move", item={"id": "2", "revision": revision, "status": "done"}, target={"kind": "task"})


@pytest.mark.parametrize(("extra", "error"), [({"title": "Changed"}, "title"), ({"order": []}, "order"), ({"waitingOn": "CI"}, "waitingOn")])
def test_move_refuses_fields_outside_its_payload(plain: Path, extra: dict[str, str], error: str) -> None:
    desired = {"id": "2", "revision": 1, "status": "done"}
    refuse(plain, "goals_write", error, action="move", item={**desired, **extra}, target={"kind": "task"})


@pytest.mark.parametrize("parents", [{"goalId": GOAL}, {"milestoneId": REVIEW}, {"goalId": GOAL, "milestoneId": REVIEW}])
def test_task_move_refuses_source_parents_in_target(plain: Path, parents: dict[str, str]) -> None:
    # Task 2 is unique, while choosing REVIEW when moving task 1 can select the wrong task.
    number = "1" if "milestoneId" in parents else "2"
    refuse(
        plain,
        "goals_write",
        f"target.{next(iter(parents))}: not accepted",
        action="move",
        item={"id": number, "revision": 1, "status": "active" if number == "1" else "done"},
        target={"kind": "task", **parents},
    )


@pytest.mark.parametrize("status", [{}, {"status": "active"}])
def test_move_reparents_without_target_kind(plain: Path, status: dict[str, str]) -> None:
    result = write(
        plain,
        "goals_write",
        action="move",
        item={"id": DOCS, "revision": 1, **status},
        target={"goalId": SIDE},
    )
    assert result["item"]["goalId"] == SIDE
    assert not (plain / ".legion/state" / f"goals/{GOAL}/milestones/{DOCS}").exists()
    assert stored(plain, f"goals/{SIDE}/milestones/{DOCS}/milestone.json") == result["item"]


def test_move_milestone_to_a_new_goal_with_its_tasks(plain: Path) -> None:
    source = f"goals/{GOAL}/milestones"
    relative = f"{source}/{DOCS}"
    folder = plain / ".legion/state" / relative
    milestone = stored(plain, f"{relative}/milestone.json")
    numbers = stored(plain, f"{relative}/tasks/order.json")
    tasks = {number: stored(plain, f"{relative}/tasks/{number}.json") for number in numbers}
    (folder / "milestone.md").write_text("Keep the plan.\n", encoding="utf-8")
    (folder / "tasks/2.md").write_text("> Edit it.\n", encoding="utf-8")
    goal = write(
        plain, "goals_write", action="add", item={"title": "Extracted goal", "description": "Track the extracted milestone."}, target={"kind": "goal"}, intent="Extract the milestone.", tags={}
    )["item"]
    sibling = write(
        plain, "goals_write", action="add", item={"title": "First", "description": "Ship the first milestone."}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Add the first milestone."
    )["item"]
    write(plain, "goals_write", action="reorder", target={"kind": "milestone", "goalId": goal["id"], "order": [sibling["id"]]})
    target = {"kind": "milestone", "goalId": goal["id"]}

    desired = move_item(milestone, milestone["status"])
    refuse(plain, "goals_write", "changed since you read it; read it again", action="move", item={**desired, "revision": 7}, target=target)
    moved = write(plain, "goals_write", action="move", item=desired, target=target)["item"]

    destination = f"goals/{goal['id']}/milestones"
    moved_path = f"{destination}/{DOCS}"
    assert moved == {**milestone, "goalId": goal["id"], "revision": milestone["revision"] + 1}
    assert stored(plain, f"{moved_path}/milestone.json") == moved
    assert not folder.exists()
    assert (plain / ".legion/state" / moved_path / "milestone.md").read_text(encoding="utf-8") == "Keep the plan.\n"
    assert (plain / ".legion/state" / moved_path / "tasks/2.md").read_text(encoding="utf-8") == "> Edit it.\n"
    assert stored(plain, f"{source}/order.json") == [REVIEW]
    assert stored(plain, f"{destination}/order.json") == [sibling["id"]]
    assert stored(plain, f"{moved_path}/tasks/order.json") == numbers
    for number, task in tasks.items():
        assert stored(plain, f"{moved_path}/tasks/{number}.json") == {**task, "goalId": goal["id"], "revision": task["revision"] + 1}
    assert goals_show(plain, goal["id"]).problems == []
    refuse(plain, "goals_write", f"item {DOCS} not found", action="move", item={**desired, "goalId": GOAL}, target=target)


@pytest.mark.parametrize("destination", [NEW_GOAL, CLOSED_GOAL], ids=["missing", "closed"])
def test_move_milestone_refuses_a_goal_that_is_no_longer_open(plain: Path, destination: str) -> None:
    milestone = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/milestone.json")
    desired = move_item(milestone, milestone["status"])
    refuse(plain, "goals_write", f"item {destination} not found", action="move", item=desired, target={"kind": "milestone", "goalId": destination})


def test_move_reparents_a_waiting_milestone_by_id_and_updates_its_reason(plain: Path) -> None:
    relative = f"goals/{GOAL}/milestones/{DOCS}/milestone.json"
    state = plain / ".legion/state"
    current = {**stored(plain, relative), "status": "waiting", "waitingOn": "CI", "stage": "Spec"}
    write_json(state / relative, current)
    desired = {**move_item(current, "waiting"), "waitingOn": "Owner approval"}
    result = write(plain, "goals_write", action="move", item=desired, target={"kind": "milestone", "goalId": SIDE})
    expected = {**current, "goalId": SIDE, "revision": 2, "waitingOn": "Owner approval"}
    assert result["item"] == expected
    assert stored(plain, f"goals/{SIDE}/milestones/{DOCS}/milestone.json") == expected
    assert not (state / relative).exists()


def test_a_title_and_description_at_the_limit_are_accepted(plain: Path) -> None:
    task = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")
    assert "description" not in task
    item = {**task, "title": "x" * TITLE_LIMIT, "description": "x" * 200}
    updated = write(plain, "goals_write", action="set", item=item, target={"kind": "task"})["item"]
    assert updated == {**item, "revision": task["revision"] + 1}
    assert stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json") == updated


@pytest.mark.parametrize("description", ["x" * 201, "First line\nSecond line", "First line\u2028Second line", " \t", None])
def test_set_refuses_an_invalid_description(plain: Path, description: str | None) -> None:
    task = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")
    refuse(plain, "goals_write", "item.description:", action="set", item={**task, "description": description})


def test_waiting_needs_a_reason_and_stale_revisions_are_refused(plain: Path) -> None:
    task = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")
    target = {"kind": "task"}
    refuse(plain, "goals_write", "waitingOn is required while waiting", action="move", item=move_item(task, "waiting"), target=target)
    refuse(plain, "goals_write", "changed since you read it; read it again", action="move", item={**move_item(task, "planned"), "revision": 7}, target=target)
    refuse(plain, "goals_write", f"item.title: String should have at most {TITLE_LIMIT} characters", action="set", item={**task, "title": "x" * (TITLE_LIMIT + 1)}, target=target)


def test_move_updates_a_waiting_reason_in_place(plain: Path) -> None:
    relative = f"goals/{GOAL}/milestones/{DOCS}/tasks/3.json"
    current = stored(plain, relative)
    target = {"kind": "task"}
    desired = {**move_item(current, "waiting"), "waitingOn": "Owner approval"}
    moved = write(plain, "goals_write", action="move", item=desired, target=target)
    assert moved["item"] == {**current, "revision": 2, "waitingOn": "Owner approval"}
    assert stored(plain, relative) == moved["item"]
    repeated = {**desired, "revision": 2}
    assert write(plain, "goals_write", action="move", item=repeated, target=target) == {"skip": "already done", "item": moved["item"]}


@pytest.mark.parametrize("action", ["add", "set"])
def test_task_write_refuses_external_tag(plain: Path, action: str) -> None:
    target = {"kind": "task"}
    if action == "add":
        target.update(goalId=GOAL, milestoneId=DOCS, number="4")
        task = {"title": "New task", "description": "Add the next step."}
    else:
        task = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")

    refuse(plain, "goals_write", "external", action=action, item={**task, "external": {"provider": "github", "id": "142"}}, target=target)


@pytest.mark.parametrize(
    ("tool", "arguments", "companion"),
    [
        ("goals_write", {"item": {"title": "New goal", "description": "Track the next release."}, "target": {"kind": "goal"}}, "goals/{id}/goal.md"),
        (
            "goals_write",
            {"item": {"title": "New milestone", "description": "Deliver the first part."}, "target": {"kind": "milestone", "goalId": GOAL}},
            f"goals/{GOAL}/milestones/{{id}}/milestone.md",
        ),
        ("backlog_write", {"item": {"title": "Idea", "origin": "owner", "reason": "later"}}, "backlog/{id}.md"),
    ],
    ids=["goal", "milestone", "backlog"],
)
def test_add_saves_owner_intent(plain: Path, tool: str, arguments: dict[str, Any], companion: str) -> None:
    reason = "later" if tool == "backlog_write" else "It helps new users."
    for mcp_intent in ({}, {"intent": " \t\n "}):
        refuse(plain, tool, "intent:", action="add", **arguments, **mcp_intent)

    intent = "Give users an example.\nKeep it short."
    if tool == "goals_write":
        arguments = {**arguments, "why": reason}
    outcome = plan(plain, tool, action="add", **arguments, intent=intent)
    result = data(outcome)
    path = plain / ".legion/state" / companion.format(id=result["item"]["id"])
    json_path = path.with_suffix(".json")
    assert set(outcome.change.paths) == {path, json_path}
    assert outcome.change.companions == {path: f"> Give users an example.\n> Keep it short.\n\n{reason}\n".encode()}
    assert json.loads(outcome.change.writes[json_path]) == result["item"]
    assert "intent" not in result["item"]


def test_existing_items_without_companions_still_read(plain: Path) -> None:
    state = plain / ".legion/state"
    assert not list(state.glob("goals/**/*.md"))
    assert not list(state.glob("backlog/*.md"))
    assert goals_show(plain, GOAL).goal is not None
    assert backlog_show(plain, ITEM_ONE).items[0].id == ITEM_ONE


@pytest.mark.parametrize(
    ("target", "extra"),
    [
        ({"kind": "goal"}, {"intent": "Track the work."}),
        ({"kind": "milestone", "goalId": GOAL}, {"intent": "Track the work."}),
        ({"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "number": "4"}, {}),
    ],
    ids=["goal", "milestone", "task"],
)
def test_add_requires_a_description(plain: Path, target: dict[str, str], extra: dict[str, str]) -> None:
    refuse(plain, "goals_write", "item.description: required; send this field", action="add", item={"title": "New work"}, target=target, **extra)
    description = "Explain how to use the tool."
    result = write(plain, "goals_write", action="add", item={"title": "New work", "description": description}, target=target, **extra)
    goal = goals_show(plain, result["item"].get("goalId", result["item"]["id"])).goal
    assert goal is not None
    if target["kind"] == "goal":
        assert goal.description == description
    else:
        milestone_id = result["item"].get("milestoneId", result["item"]["id"])
        milestone = next(item for item in goal.milestones or [] if item.id == milestone_id)
        if target["kind"] == "milestone":
            assert milestone.description == description
        else:
            task = next(item for item in milestone.tasks or [] if item.id == target["number"])
            assert task.description == description


def test_add_set_and_reorder_decide_one_change_each(plain: Path) -> None:
    created = act(plain, "goals_write", action="add", item={"title": "New goal", "description": "Track the next release."}, target={"kind": "goal"}, intent="Start a new goal.")
    goal = data(created)["item"]
    assert (goal["status"], goal["revision"]) == ("planned", 1)
    assert created.subject == 'goals: add "New goal"'
    assert (plain / ".legion/state/goals" / goal["id"] / "goal.md").read_bytes() == b"> Start a new goal.\n"
    assert goal["id"] not in stored(plain, "goals/order.json")
    milestone = write(
        plain,
        "goals_write",
        action="add",
        item={"title": "New milestone", "description": "Deliver the first part."},
        target={"kind": "milestone", "goalId": goal["id"]},
        intent="Start a new milestone.",
    )["item"]
    assert milestone["goalId"] == goal["id"]
    base = {"kind": "task", "goalId": GOAL, "milestoneId": DOCS}
    task = act(plain, "goals_write", action="add", item={"title": "Inserted", "description": "Add the missing task."}, target={**base, "number": "2.2"})
    assert not task.change.companions
    assert stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/order.json") == ["1", "2", "2.1", "2.2", "3"]
    refuse(plain, "goals_write", "task 2.2 already exists", action="add", item={"title": "Again", "description": "Check duplicate numbers."}, target={**base, "number": "2.2"})
    refuse(plain, "goals_write", "target.order: not accepted", action="add", item={"title": "Odd", "description": "Check unsupported fields."}, target={"kind": "goal", "order": []})
    refuse(plain, "goals_write", "item: not accepted", action="reorder", item={"title": "x"}, target={"kind": "goal", "order": []})
    added = act(plain, "backlog_write", action="add", item={"title": "Idea", "origin": "owner", "reason": "later"}, intent="Park this idea.")
    entry = data(added)["item"]
    assert (entry["status"], added.subject) == ("open", 'backlog: add "Idea"')
    changed = write(plain, "backlog_write", action="set", item={**entry, "reason": "sooner"})["item"]
    assert changed["revision"] == 2
    again = act(plain, "backlog_write", action="set", item={**changed})
    assert data(again)["skip"] == "already done"
    assert again.subject == ""
    refuse(plain, "backlog_write", "status cannot be changed", action="set", item={**changed, "status": "planned", "reason": "x"})
    ordered = act(plain, "backlog_write", action="reorder", target={"order": [entry["id"], ITEM_TWO]})
    assert data(ordered) == {"order": [entry["id"], ITEM_TWO]}
    assert ordered.subject == 'backlog: reorder "Backlog"'
    refuse(plain, "backlog_write", "invalid order for backlog", action="reorder", target={"order": ["20261109-000000-ffff"]})
    refuse(plain, "goals_write", "invalid order for tasks", action="reorder", target={"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "order": ["1"]})
    reordered = act(plain, "goals_write", action="reorder", target={"kind": "goal", "order": [GOAL, goal["id"]]})
    assert reordered.subject == 'goals: reorder "Goals"'
    assert goals_list(plain).goal_order == [GOAL, goal["id"]]


@pytest.mark.parametrize(
    ("target", "companion"),
    [
        ({"kind": "goal", "title": "Docs goal"}, "goals/{id}/goal.md"),
        ({"kind": "milestone", "goalId": GOAL}, f"goals/{GOAL}/milestones/{{id}}/milestone.md"),
        ({"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "5", "title": "Slugs"}, None),
    ],
    ids=["goal", "milestone", "task"],
)
@pytest.mark.parametrize("source_note", [None, b"> Explain slugify.\n\nA follow-up link.\n"])
def test_pick_up_into_each_kind(plain: Path, target: dict[str, Any], companion: str | None, source_note: bytes | None) -> None:
    state = plain / ".legion/state"
    source_markdown = state / "backlog" / f"{ITEM_ONE}.md"
    if source_note is not None:
        source_markdown.write_bytes(source_note)
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    source = write(plain, "backlog_write", action="set", item={**source, "external": {"provider": "github", "id": "142"}})["item"]
    refuse(plain, "backlog_write", "target.description: required; send this field", action="pick_up", item=source, target=target)
    description = "Show how to format a title."
    outcome = act(plain, "backlog_write", action="pick_up", item=source, target={**target, "description": description}, why="the owner chose it")
    created = data(outcome)["item"]
    assert (created["status"], created["fromBacklog"], created["revision"]) == ("planned", ITEM_ONE, 1)
    assert created["title"] == target.get("title", source["title"])
    assert created["description"] == description
    path = state / (companion.format(id=created["id"]) if companion else f"goals/{GOAL}/milestones/{REVIEW}/tasks/5.md")
    assert list(outcome.change.companions) == [path]
    kept = path.read_bytes()
    assert kept.startswith((source_note or b"").rstrip(b"\n"))
    for part in ("Slugify registry", "Origin: Build docs", "Parked because: too big", 'Tracker: {"provider": "github", "id": "142"}', "Why: the owner chose it"):
        assert part in kept.decode("utf-8")
    if target["kind"] == "task":
        assert "external" not in created
    else:
        assert created["external"] == source["external"]
    assert not (state / "backlog" / f"{ITEM_ONE}.json").exists()
    assert not source_markdown.exists()
    assert outcome.subject == f'backlog: pick up "{source["title"]}"'
    # One change holds the new item and the removed source; the work tells the story, so there is no history file.
    files = changed_files(plain, outcome)
    assert f"backlog/{ITEM_ONE}.json" in files
    assert not any(name.startswith("history/") for name in files)


def test_pick_up_with_a_bad_parent_or_number_changes_nothing(plain: Path) -> None:
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    refuse(plain, "backlog_write", "not found", action="pick_up", item=source, target={"kind": "milestone", "goalId": "20261109-000000-ffff", "description": "Document the workflow."})
    refuse(
        plain,
        "backlog_write",
        "task 1 already exists",
        action="pick_up",
        item=source,
        target={"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "number": "1", "description": "Document the workflow."},
    )
    refuse(plain, "backlog_write", "changed since you read it", action="pick_up", item={**source, "revision": 3}, target={"kind": "goal", "description": "Document the workflow."})


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_an_item_with_a_parent_stays_marked(plain: Path, status: str) -> None:
    folder = f"goals/{GOAL}/milestones/{REVIEW}"
    state = plain / ".legion/state"
    (state / f"{folder}/tasks/1.md").write_text("> Owner's words.\n", encoding="utf-8")
    (state / f"{folder}/notes.md").write_text("Additional evidence.\n", encoding="utf-8")
    order = (state / f"{folder}/tasks/order.json").read_bytes()
    task = stored(plain, f"{folder}/tasks/1.json")
    finished = write(plain, "goals_write", action="move", item={**move_item(task, status), "goalId": GOAL, "milestoneId": REVIEW}, why="Settled." if status == "dropped" else None)["item"]
    assert finished["status"] == status
    assert (state / f"{folder}/tasks/order.json").read_bytes() == order
    assert (state / f"{folder}/tasks/1.md").read_text(encoding="utf-8") == "> Owner's words.\n"
    milestone = stored(plain, f"{folder}/milestone.json")
    updated = write(plain, "goals_write", action="move", item=move_item(milestone, status), why="Settled." if status == "dropped" else None)["item"]
    assert updated["status"] == status
    assert stored(plain, f"goals/{GOAL}/milestones/order.json") == [DOCS, REVIEW]
    assert (state / f"{folder}/notes.md").is_file()
    future = "dropped" if status == "done" else "done"
    refuse(plain, "goals_write", "the outcome of finished work cannot change", action="move", item=move_item(updated, future), why="Changed mind." if future == "dropped" else None)


@pytest.mark.integration
@pytest.mark.parametrize("status", ["done", "dropped"])
def test_a_goal_goes_to_the_history_in_one_commit(repo: Path, mode: Mode, status: str) -> None:
    state = repo / ".legion/state"
    mark_goal_children_finished(repo, saved=True)
    goal_path = f"goals/{GOAL}/goal.json"
    write_json(state / goal_path, {**stored(repo, goal_path), "status": "waiting", "waitingOn": "Sign-off"})
    note = state / f"goals/{GOAL}/milestones/{REVIEW}/tasks/1.md"
    note.write_text("> Check all pages.\n", encoding="utf-8")
    git(state, "add", "-A")
    git(state, "commit", "--quiet", "-m", "Save task words")
    before = commits(owner_of(repo, mode))
    old_history = (state / "history/goals-2026.md").read_bytes()
    current = stored(repo, f"goals/{GOAL}/goal.json")
    tags = goals_show(repo, GOAL).tags | goals_list(repo).tags
    reason = {"why": "Settled."} if status == "dropped" else {}
    receipt = mcp_write(repo, "goals_write", action="move", item=move_item(current, status), tags=tags, **reason)
    assert receipt["outcome"] == status
    assert commits(owner_of(repo, mode)) == before + 1
    assert not (state / "goals" / GOAL).exists()
    assert GOAL not in stored(repo, "goals/order.json")
    assert (state / "history/goals-2026.md").read_bytes() == old_history
    [path] = [state / name for name in receipt["tags"] if name.startswith("history/")]
    text = path.read_text(encoding="utf-8")
    assert "> Check all pages." in text
    assert f'outcome: "{status}"' in text
    assert 'waitingOn: "Sign-off"' in text
    assert f'- id: "{REVIEW}/1"' in text


@pytest.mark.parametrize("kind", ["milestone", "task", "reparent"])
def test_a_finished_parent_takes_no_new_work(plain: Path, kind: str) -> None:
    state = plain / ".legion/state"
    destination = SIDE if kind == "reparent" else GOAL
    path = state / f"goals/{destination}/goal.json"
    if kind == "task":
        path = path.parent / f"milestones/{REVIEW}/milestone.json"
    old = stored(plain, path.relative_to(state).as_posix())
    write_json(path, {**old, "status": "done"})
    if kind == "reparent":
        arguments = review_move(plain, "planned", goalId=SIDE)
    else:
        arguments = (
            NEW_TASK
            if kind == "task"
            else {
                "action": "add",
                "item": {"title": "Extra", "description": "Deliver it."},
                "target": {"kind": "milestone", "goalId": GOAL},
                "intent": "Deliver it.",
            }
        )
    refuse(plain, "goals_write", f"{old['title']} is finished; choose an open one", **arguments)


@pytest.mark.integration
def test_failed_commit_leaves_pending_and_refuses_next_write(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    hook = Path(git(owner, "rev-parse", "--git-path", "hooks/pre-commit"))
    hook = hook if hook.is_absolute() else owner / hook
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    head = git(owner, "rev-parse", "HEAD")
    mcp_refuse(
        repo,
        "backlog_write",
        "strategy change could not be committed; check Git, then follow Stopped write in the legion-overseer read-tools reference before any retry",
        action="add",
        item={"title": "Hooked", "origin": "owner", "reason": "r"},
        intent="Park this request.",
        tags={},
    )
    assert git(owner, "rev-parse", "HEAD") == head
    hook.unlink()
    mcp_refuse(repo, "backlog_write", "an earlier write was interrupted:", action="add", item={"title": "Retried", "origin": "owner", "reason": "r"}, intent="Park the request again.", tags={})
    with pytest.raises(StrategyError, match=r"commit or restore .* first"):
        repair(repo, Stores(repo.parent), fixture_caller(repo.parent))
    mcp_refuse(repo, "backlog_write", "an earlier write was interrupted:", action="add", item={"title": "Retried", "origin": "owner", "reason": "r"}, intent="Park the request again.", tags={})
    git(owner, "commit", "--quiet", "-m", "Reconcile the interrupted write")
    assert repair(repo, Stores(repo.parent), fixture_caller(repo.parent)).startswith("repaired:")
    mcp_write(repo, "backlog_write", action="add", item={"title": "Retried", "origin": "owner", "reason": "r"}, intent="Park the request again.", tags={})
    assert subject(owner) == 'backlog: add "Retried"'


@pytest.mark.integration
def test_state_commit_preserves_staged_work(repo: Path, mode: Mode) -> None:
    initialize_activity(repo)
    owner = owner_of(repo, mode)
    unrelated = owner / "notes.txt"
    unrelated.write_text("staged", encoding="utf-8")
    git(owner, "add", "notes.txt")
    other = repo / ".legion/state/history" / "scratch.md"
    other.write_text("modified but not staged", encoding="utf-8")
    mcp_write(repo, "backlog_write", action="add", item={"title": "Staged test", "origin": "owner", "reason": "r"}, intent="Park the test request.", tags={})
    assert git(owner, "diff", "--cached", "--name-only") == "notes.txt"
    assert "notes.txt" not in git(owner, "show", "--name-only", "--format=", "HEAD")
    assert other.read_text(encoding="utf-8") == "modified but not staged"
    assert "scratch.md" not in git(owner, "show", "--name-only", "--format=", "HEAD")


@pytest.mark.integration
@pytest.mark.parametrize("small", [False, True], ids=["backlog", "first-small-request"])
def test_concurrent_writers_get_one_winner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, small: bool) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    source = stored(repo, f"backlog/{ITEM_ONE}.json")
    hosts = [Connection(tmp_path), Connection(tmp_path)]
    # Dropping and picking up the same revision race; exactly one write may succeed.
    tags = backlog_show(repo, ITEM_ONE).tags | backlog_list(repo).tags
    arguments = [
        ("backlog_write", {"action": "move", "item": move_item(source, "dropped"), "why": "gone", "tags": tags, "repo": str(repo)}),
        ("backlog_write", {"action": "pick_up", "item": source, "target": {"kind": "goal", "description": "Deliver the parked request."}, "tags": tags, "repo": str(repo)}),
    ]
    if small:
        tags = goals_list(repo).tags
        arguments = [("goals_write", {**SMALL_INPUT, "tags": tags, "repo": str(repo)})] * 2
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
    if small:
        assert any(hint in loser["content"][0]["text"] for hint in ("changed since you read it", "strategy is busy"))
        assert [task.id for task in goals_list(repo).tasks] == ["1"]
    else:
        path = f"backlog/{ITEM_ONE}.json"
        assert f"changed since you read it:\n{path} (you saw {tags[path]})\nread the log from {tags[path]}" in loser["content"][0]["text"]
    assert int(git(repo, "rev-list", "--count", "HEAD")) == 2
    assert git(repo, "status", "--porcelain", "--", ".legion/state") == ""


def test_planned_milestone_finishes_only_without_unfinished_tasks(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    milestone = stored(plain, f"{path}/milestone.json")
    assert milestone["status"] == "planned"
    arguments: dict[str, Any] = {"action": "move", "item": move_item(milestone, "done"), "target": {"kind": "milestone"}}
    refuse(plain, "goals_write", "still has", **arguments)

    task_path = plain / ".legion/state" / path / "tasks/1.json"
    write_json(task_path, {**stored(plain, f"{path}/tasks/1.json"), "status": "dropped"})
    outcome = act(plain, "goals_write", **arguments)

    assert data(outcome)["item"]["status"] == "done"
    assert data(outcome)["item"]["revision"] == milestone["revision"] + 1
    assert (plain / ".legion/state" / path / "milestone.json").is_file()


def planned_goal_with_milestone(plain: Path) -> dict[str, Any]:
    state = plain / ".legion/state/goals" / NEW_GOAL
    write_json(state / "goal.json", item(NEW_GOAL, "Moves", "planned"))
    write_json(state / "milestones" / NEW_MILESTONE / "milestone.json", item(NEW_MILESTONE, "Open", "done", goalId=NEW_GOAL))
    return {"action": "move", "item": move_item(item(NEW_GOAL, "Moves", "planned"), "done"), "target": {"kind": "goal"}}


def test_planned_milestone_does_not_finish_while_changing_goal(plain: Path) -> None:
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", "active"))
    path = f"goals/{GOAL}/milestones/{DOCS}"
    write_json(plain / ".legion/state" / path / "milestone.json", {**stored(plain, f"{path}/milestone.json"), "status": "planned"})
    current = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "in the same write", action="move", item=move_item(current, "done"), target={"kind": "milestone", "goalId": NEW_GOAL})


def test_planned_goal_checks_tasks_under_finished_milestones(plain: Path) -> None:
    arguments = planned_goal_with_milestone(plain)
    tasks = plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "tasks"
    write_json(tasks / "1.json", item("1", "Open", "planned", goalId=NEW_GOAL, milestoneId=NEW_MILESTONE))
    refuse(plain, "goals_write", "still has", **arguments)


def test_planned_goal_refuses_a_milestone_folder_without_its_record(plain: Path) -> None:
    arguments = planned_goal_with_milestone(plain)
    (plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "milestone.json").unlink()
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "tasks/1.json", item("1", "Open", "planned", goalId=NEW_GOAL, milestoneId=NEW_MILESTONE))
    refuse(plain, "goals_write", "has no milestone.json", **arguments)


def test_planned_milestone_refuses_a_task_that_names_another_parent(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    write_json(plain / ".legion/state" / path / "tasks/1.json", item("1", "Other", "done", goalId=GOAL, milestoneId=DOCS))
    milestone = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "does not belong in milestone", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_milestone_refuses_a_task_file_that_is_not_a_number(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    write_json(plain / ".legion/state" / path / "tasks/1.json", {**stored(plain, f"{path}/tasks/1.json"), "status": "dropped"})
    write_json(plain / ".legion/state" / path / "tasks/invalid.json", item("1", "Odd", "done", goalId=GOAL, milestoneId=REVIEW))
    milestone = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "not a valid id", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_milestone_refuses_an_unreadable_task_folder(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    tasks = plain / ".legion/state" / path / "tasks"
    milestone = stored(plain, f"{path}/milestone.json")
    scandir = os.scandir

    def deny_task_listing(folder: Any) -> Any:
        if folder == tasks or folder == str(tasks):
            raise PermissionError("task folder listing denied")
        return scandir(folder)

    monkeypatch.setattr(os, "scandir", deny_task_listing)
    refuse(plain, "goals_write", f"could not read {path}", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_milestone_finishes_with_its_own_goal_as_target(plain: Path) -> None:
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", "active"))
    milestone_path = plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "milestone.json"
    write_json(milestone_path, item(NEW_MILESTONE, "Empty", "planned", goalId=NEW_GOAL))
    outcome = act(plain, "goals_write", action="move", item=move_item(item(NEW_MILESTONE, "Empty", "planned"), "done"), target={"kind": "milestone", "goalId": NEW_GOAL})
    assert data(outcome)["item"]["status"] == "done"


def test_planned_milestone_refuses_a_file_where_tasks_belong(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{DOCS}"
    write_json(plain / ".legion/state" / path / "milestone.json", {**stored(plain, f"{path}/milestone.json"), "status": "planned"})
    shutil.rmtree(plain / ".legion/state" / path / "tasks")
    (plain / ".legion/state" / path / "tasks").write_text("not a folder", encoding="utf-8")
    milestone = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "tasks is not a folder", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_goal_refuses_a_file_where_milestones_belong(plain: Path) -> None:
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", "planned"))
    (plain / ".legion/state/goals" / NEW_GOAL / "milestones").write_text("not a folder", encoding="utf-8")
    refuse(plain, "goals_write", "milestones is not a folder", action="move", item=move_item(item(NEW_GOAL, "Moves", "planned"), "done"), target={"kind": "goal"})


# Safe roadmap writes: one guard, links refused, unsaved files kept, files checked again before each change.


IDEA = {"action": "add", "item": {"title": "Idea", "origin": "owner", "reason": "Later"}, "intent": "Park the idea.", "tags": {}}
NEW_TASK = {"action": "add", "item": {"title": "New", "description": "Add the next step."}, "target": {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "2"}}


def add_idea(repo: Path) -> dict[str, Any]:
    return mcp_write(repo, "backlog_write", **IDEA)["item"]


@pytest.mark.integration
def test_write_takes_guard_once_and_succeeds(shared_repo: Path) -> None:
    # A second guard taken inside the write would wait for the first and fail.
    assert add_idea(shared_repo)["title"] == "Idea"


HOLDER = """
import sys
import time
from pathlib import Path

from legion.services.repository import _guard

repo, ready, release = (Path(argument) for argument in sys.argv[1:])
with _guard.guard(repo):
    ready.write_text("held")
    while not release.exists():
        time.sleep(0.05)  # wait-ok: the holder polls for the test's release file
"""


@pytest.mark.integration
def test_strategy_busy_when_guard_held(shared_repo: Path, tmp_path: Path) -> None:
    ready, release = tmp_path / "ready", tmp_path / "release"
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(shared_repo), str(ready), str(release)])
    try:
        eventually(ready.exists, "the other process to hold the guard")
        mcp_refuse(shared_repo, "backlog_write", "strategy is busy; try again", **IDEA)
        release.write_text("go")
        eventually(lambda: holder.poll() == 0, "the holder to release the guard")
        assert add_idea(shared_repo)["title"] == "Idea"
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait()


@pytest.mark.integration
def test_write_from_linked_worktree_is_refused_before_any_io(shared_repo: Path, tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    git(shared_repo, "worktree", "add", "--quiet", str(linked))
    assert (linked / ".legion/state").is_dir()

    mcp_refuse(linked, "backlog_write", "roadmap writes run only in the main checkout", **IDEA)

    assert not (linked / ".legion/temp").exists()


UNSAVED = ["edited", "staged", "untracked", "ignored"]


def make_unsaved(owner: Path, path: Path, how: str) -> None:
    if how in ("edited", "staged"):
        path.write_text(path.read_text(encoding="utf-8") + "\nowner edit\n", encoding="utf-8")
    if how == "staged":
        git(owner, "add", str(path))
    if how in ("untracked", "ignored"):
        if how == "ignored":
            with (owner / ".gitignore").open("a", encoding="utf-8") as ignore:
                ignore.write(f"{path.name}\n")
            git(owner, "add", ".gitignore")
        git(owner, "rm", "--cached", "--quiet", str(path))
        git(owner, "commit", "--quiet", "-m", "Untrack the note")


@pytest.mark.integration
@pytest.mark.parametrize("how", UNSAVED)
def test_finish_refuses_unsaved_companion(repo: Path, mode: Mode, how: str) -> None:
    created = add_idea(repo)
    note = repo / f".legion/state/backlog/{created['id']}.md"
    make_unsaved(owner_of(repo, mode), note, how)
    before = snapshot(repo)

    advice = "commit or unstage" if how == "staged" else "commit or restore"
    mcp_refuse(
        repo,
        "backlog_write",
        f"{advice} backlog/{created['id']}.md first",
        action="move",
        item=move_item(stored(repo, f"backlog/{created['id']}.json"), "dropped"),
        why="done",
        tags=backlog_show(repo, created["id"]).tags | backlog_list(repo).tags,
    )

    assert snapshot(repo) == before


@pytest.mark.integration
def test_pickup_into_task_refuses_unsaved_source_markdown(repo: Path, mode: Mode) -> None:
    created = add_idea(repo)
    make_unsaved(owner_of(repo, mode), repo / f".legion/state/backlog/{created['id']}.md", "edited")
    before = snapshot(repo)
    target = {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "2", "description": "Document the workflow."}

    mcp_refuse(
        repo,
        "backlog_write",
        f"commit or restore backlog/{created['id']}.md first",
        action="pick_up",
        item=stored(repo, f"backlog/{created['id']}.json"),
        target=target,
        why="chosen",
        tags=backlog_show(repo, created["id"]).tags | backlog_list(repo).tags | goals_list(repo).tags,
    )

    assert snapshot(repo) == before


def milestone_folder(repo: Path) -> Path:
    return repo / ".legion/state/goals" / GOAL / "milestones" / REVIEW


def review_move(repo: Path, status: str, **target: str) -> dict[str, Any]:
    current = stored(repo, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")
    return {"action": "move", "item": move_item(current, status), "why": "gone", "target": {"kind": "milestone", **target}, "tags": goals_show(repo, GOAL).tags}


def mark_goal_children_finished(repo: Path, *, saved: bool = False) -> None:
    folder = repo / ".legion/state/goals" / GOAL
    for pattern in ("milestones/*/tasks/*.json", "milestones/*/milestone.json"):
        for path in folder.glob(pattern):
            if path.name == "order.json":
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            data.pop("waitingOn", None)
            data.pop("stage", None)
            write_json(path, {**data, "status": "done"})
    if saved:
        git(folder, "add", ".")
        git(folder, "commit", "--quiet", "-m", "Finish the goal's children")


def drop_goal(repo: Path) -> dict[str, Any]:
    current = stored(repo, f"goals/{GOAL}/goal.json")
    return {"action": "move", "item": move_item(current, "dropped"), "why": "gone", "target": {"kind": "goal"}, "tags": goals_show(repo, GOAL).tags | goals_list(repo).tags}


@pytest.mark.parametrize("operation", ["drop", "move"])
@pytest.mark.parametrize(
    "sharing",
    [
        "simulated",
        pytest.param("windows", marks=[pytest.mark.integration, pytest.mark.skipif(sys.platform != "win32", reason="needs Windows file sharing")]),
    ],
)
def test_strategy_change_retries_a_file_held_by_a_reader(plain: Path, monkeypatch: pytest.MonkeyPatch, operation: str, sharing: str) -> None:
    folder = milestone_folder(plain)
    task = folder / "tasks/1.json"
    if operation == "drop":
        mark_goal_children_finished(plain)
        request = drop_goal(plain)
    else:
        request = review_move(plain, "planned", goalId=SIDE)
    real_unlink, real_rename = Path.unlink, Path.rename
    attempts = 0

    def try_change[T](change: Callable[[], T]) -> T:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            if sharing == "simulated":
                raise PermissionError("file is being read")
            # Hold the real reader through the first system call, then release it before the retry.
            with task.open("rb"), pytest.raises(PermissionError) as busy:
                change()
            assert getattr(busy.value, "winerror", None) in (5, 32)
            raise busy.value
        return change()

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self == task:
            try_change(lambda: real_unlink(self, missing_ok=missing_ok))
        else:
            real_unlink(self, missing_ok=missing_ok)

    def rename(self: Path, target: Any) -> Path:
        if self == folder:
            return try_change(lambda: real_rename(self, target))
        return real_rename(self, target)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(Path, "rename", rename)

    write(plain, "goals_write", **request)

    assert attempts == 2
    assert not folder.exists()
    if operation == "move":
        assert (folder.parents[2] / SIDE / "milestones" / REVIEW / "tasks/1.json").is_file()


@pytest.mark.parametrize("edited", [False, True])
def test_drop_preserves_a_task_that_stays_busy_or_changes_before_retry(plain: Path, monkeypatch: pytest.MonkeyPatch, edited: bool) -> None:
    mark_goal_children_finished(plain)
    request = drop_goal(plain)
    task = milestone_folder(plain) / "tasks/1.json"
    real_unlink = Path.unlink
    attempts = 0

    def unlink(self: Path, missing_ok: bool = False) -> None:
        nonlocal attempts
        if self != task:
            real_unlink(self, missing_ok=missing_ok)
            return
        attempts += 1
        if edited and attempts == 1:
            self.write_bytes(b"owner edit")
        raise PermissionError("task is still busy")

    monkeypatch.setattr(Path, "unlink", unlink)
    message = "changed while Legion was writing: .*tasks/1.json" if edited else "strategy change could not be written: task is still busy"
    with pytest.raises(StrategyError, match=message):
        write(plain, "goals_write", **request)

    assert attempts == (1 if edited else 5)
    assert task.exists()
    if edited:
        assert task.read_bytes() == b"owner edit"


def test_a_write_retries_a_file_held_by_a_reader(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    order = plain / ".legion/state/goals/order.json"
    goals = [SIDE, GOAL]
    assert stored(plain, "goals/order.json") != goals
    real_replace = Path.replace
    attempts = 0

    def replace(self: Path, target: Any) -> Path:
        nonlocal attempts
        if Path(target) == order:
            attempts += 1
            if attempts == 1:
                raise PermissionError("file is being read")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    write(plain, "goals_write", action="reorder", target={"kind": "goal", "order": goals}, tags=goals_list(plain).tags)

    assert attempts == 2
    assert stored(plain, "goals/order.json") == goals


@pytest.mark.parametrize("changed", ["task", "destination"])
def test_a_move_checks_both_places_again_before_it_retries(plain: Path, monkeypatch: pytest.MonkeyPatch, changed: str) -> None:
    folder = milestone_folder(plain)
    task = folder / "tasks/1.json"
    destination = folder.parents[2] / SIDE / "milestones" / REVIEW
    request = review_move(plain, "planned", goalId=SIDE)
    real_rename = Path.rename
    attempts = 0

    def rename(self: Path, target: Any) -> Path:
        nonlocal attempts
        if self != folder:
            return real_rename(self, target)
        attempts += 1
        if changed == "task":
            task.write_bytes(b"owner edit")
        else:
            destination.mkdir()
        raise PermissionError("folder is being read")

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(StrategyError, match="changed while Legion was writing"):
        write(plain, "goals_write", **request)

    assert attempts == 1
    assert task.is_file()
    if changed == "task":
        assert task.read_bytes() == b"owner edit"


@pytest.mark.parametrize("stays_busy", [False, True])
def test_drop_distinguishes_an_empty_busy_folder_from_a_new_file(plain: Path, monkeypatch: pytest.MonkeyPatch, stays_busy: bool) -> None:
    mark_goal_children_finished(plain)
    request = drop_goal(plain)
    folder = milestone_folder(plain)
    real_rmdir = Path.rmdir
    attempts = 0

    def rmdir(self: Path) -> None:
        nonlocal attempts
        if self == folder:
            attempts += 1
            if stays_busy or attempts == 1:
                raise PermissionError("folder is still busy")
        real_rmdir(self)

    monkeypatch.setattr(Path, "rmdir", rmdir)
    if stays_busy:
        with pytest.raises(StrategyError, match="strategy change could not be written: folder is still busy"):
            write(plain, "goals_write", **request)
        assert folder.is_dir()
        assert attempts == 5
    else:
        write(plain, "goals_write", **request)
        assert not folder.exists()
        assert attempts == 2


@pytest.mark.integration
def test_drop_refuses_untracked_child_in_folder(repo: Path) -> None:
    mark_goal_children_finished(repo, saved=True)
    initialize_activity(repo)
    (milestone_folder(repo) / "milestone.md").write_text("owner notes\n", encoding="utf-8")
    before = snapshot(repo)

    mcp_refuse(repo, "goals_write", f"commit or restore goals/{GOAL}/milestones/{REVIEW}/milestone.md first", **drop_goal(repo))

    assert snapshot(repo) == before


@pytest.mark.integration
def test_move_refuses_unsaved_file_in_source(repo: Path) -> None:
    initialize_activity(repo)
    (milestone_folder(repo) / "notes.md").write_text("owner notes\n", encoding="utf-8")
    before = snapshot(repo)

    mcp_refuse(repo, "goals_write", f"commit or restore goals/{GOAL}/milestones/{REVIEW}/notes.md first", **review_move(repo, "planned", goalId=SIDE))

    assert snapshot(repo) == before


def test_created_path_that_appeared_is_refused(plain: Path) -> None:
    outcome = plan(plain, "backlog_write", **IDEA)
    companion = next(iter(outcome.change.companions))
    companion.write_text("owner text\n", encoding="utf-8")

    with pytest.raises(StrategyError, match=re.escape(f"backlog/{companion.name} already exists; read it first")):
        SafeFiles(plain / ".legion/state", outcome.change).take_snapshot()
    assert companion.read_text(encoding="utf-8") == "owner text\n"


def test_new_task_file_that_appeared_is_refused(plain: Path) -> None:
    state = plain / ".legion/state"
    outcome = plan(plain, "goals_write", **NEW_TASK)
    task = state / "goals" / GOAL / "milestones" / REVIEW / "tasks/2.json"
    task.write_text("owner text\n", encoding="utf-8")

    with pytest.raises(StrategyError, match=r"tasks/2\.json already exists; read it first"):
        SafeFiles(state, outcome.change).take_snapshot()
    assert task.read_text(encoding="utf-8") == "owner text\n"


def test_new_task_file_that_appears_after_the_snapshot_is_kept(plain: Path) -> None:
    state = plain / ".legion/state"
    outcome = plan(plain, "goals_write", **NEW_TASK)
    files = SafeFiles(state, outcome.change)
    snapshot = files.take_snapshot()
    task = state / "goals" / GOAL / "milestones" / REVIEW / "tasks/2.json"
    task.write_text("owner text\n", encoding="utf-8")

    with pytest.raises(StrategyError, match=r"changed while Legion was writing: goals/.*tasks/2\.json; nothing was committed"):
        files.apply(snapshot)
    assert task.read_text(encoding="utf-8") == "owner text\n"


def inject_once(monkeypatch: pytest.MonkeyPatch, action: Any) -> None:
    # Runs `action` right after the first file replace, as an editor saving at that moment would.
    real = Path.replace
    done: list[bool] = []

    def replace(self: Path, target: Any) -> Path:
        result = real(self, target)
        if not done and Path(target).name not in ("head.json", "activity.json"):
            done.append(True)
            action()
        return result

    monkeypatch.setattr(Path, "replace", replace)


@pytest.mark.integration
def test_change_between_scan_and_write_stops_with_pending(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mark_goal_children_finished(shared_repo, saved=True)
    order = shared_repo / ".legion/state/goals" / "order.json"
    head = git(shared_repo, "rev-parse", "HEAD")
    inject_once(monkeypatch, lambda: order.write_text('["owner"]\n', encoding="utf-8"))

    mcp_refuse(shared_repo, "goals_write", "changed while Legion was writing: goals/order.json; nothing was committed", **drop_goal(shared_repo))

    assert order.read_text(encoding="utf-8") == '["owner"]\n'
    assert git(shared_repo, "rev-parse", "HEAD") == head
    mcp_refuse(shared_repo, "backlog_write", "an earlier write was interrupted:", **IDEA)


@pytest.mark.integration
def test_force_stops_between_retained_children(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = force_finish(shared_repo, "milestone")
    head = git(shared_repo, "rev-parse", "HEAD")
    edited = shared_repo / ".legion/state" / FORCE_MILESTONE / "tasks/2.1.json"
    inject_once(monkeypatch, lambda: edited.write_text('{"owner": "edit"}\n', encoding="utf-8"))

    mcp_refuse(shared_repo, "goals_write", "nothing was committed; already written:", **request, force=True, why="Optional.")

    assert stored(shared_repo, f"{FORCE_MILESTONE}/tasks/2.json")["status"] == "dropped"
    assert stored(shared_repo, f"{FORCE_MILESTONE}/milestone.json")["status"] == "active"
    assert edited.read_text(encoding="utf-8") == '{"owner": "edit"}\n'
    assert git(shared_repo, "rev-parse", "HEAD") == head
    mcp_refuse(shared_repo, "goals_write", "an earlier write was interrupted:", **request)


@pytest.mark.integration
def test_new_child_before_folder_removal_stops(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mark_goal_children_finished(shared_repo, saved=True)
    late = milestone_folder(shared_repo) / "late.md"
    head = git(shared_repo, "rev-parse", "HEAD")
    inject_once(monkeypatch, lambda: late.write_text("owner text\n", encoding="utf-8"))

    mcp_refuse(shared_repo, "goals_write", f"changed while Legion was writing: goals/{GOAL}/milestones/{REVIEW}/late.md; nothing was committed", **drop_goal(shared_repo))

    assert late.read_text(encoding="utf-8") == "owner text\n"
    assert git(shared_repo, "rev-parse", "HEAD") == head


@pytest.mark.integration
def test_file_created_during_folder_removal_survives_and_the_refusal_names_what_was_removed(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mark_goal_children_finished(shared_repo, saved=True)
    folder = milestone_folder(shared_repo)
    late = folder / "late.md"
    head = git(shared_repo, "rev-parse", "HEAD")
    real = Path.unlink
    removed: list[Path] = []

    def unlink(self: Path, missing_ok: bool = False) -> None:
        real(self, missing_ok=missing_ok)
        if self.is_relative_to(folder) and not removed:
            removed.append(self)
            late.write_text("owner text\n", encoding="utf-8")

    monkeypatch.setattr(Path, "unlink", unlink)

    failed, message = call(shared_repo, "goals_write", drop_goal(shared_repo))
    assert failed
    gone = removed[0].relative_to(shared_repo / ".legion/state").as_posix()
    assert f"changed while Legion was writing: goals/{GOAL}/milestones/{REVIEW}/late.md; nothing was committed; already written: " in message
    assert gone in message
    assert late.read_text(encoding="utf-8") == "owner text\n"
    assert not removed[0].exists()
    assert git(shared_repo, "rev-parse", "HEAD") == head
    mcp_refuse(shared_repo, "backlog_write", "an earlier write was interrupted:", **IDEA)


@pytest.mark.integration
def test_file_saved_into_a_moved_folder_stays_on_disk_uncommitted_and_is_logged_as_an_outside_edit(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    initialize_activity(shared_repo)
    folder = milestone_folder(shared_repo)
    real = Path.rename

    def rename(self: Path, target: Any) -> Path:
        if self == folder:
            (folder / "note.md").write_text("owner note\n", encoding="utf-8")
        return real(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", rename)
        mcp_write(shared_repo, "goals_write", **review_move(shared_repo, "planned", goalId=SIDE))

    state = shared_repo / ".legion/state"
    [note] = state.glob("goals/**/note.md")
    assert note.read_text(encoding="utf-8") == "owner note\n"
    assert note.relative_to(state).as_posix() not in git(state, "show", "--name-only", "--format=", "HEAD")
    assert note.relative_to(state).as_posix() in git(state, "status", "--porcelain", "--untracked-files=all")
    goals_list(shared_repo)
    last = json.loads((shared_repo / ".legion/temp/activity.json").read_text(encoding="utf-8"))["entries"][-1]
    assert (last["what"], note.relative_to(state).as_posix() in last["files"]) == ("changed outside Legion", True)


@pytest.mark.integration
def test_nested_link_in_removed_tree_is_refused(shared_repo: Path, tmp_path: Path) -> None:
    mark_goal_children_finished(shared_repo, saved=True)
    initialize_activity(shared_repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.md").write_text("outside\n", encoding="utf-8")
    make_link(milestone_folder(shared_repo) / "linked", outside)

    mcp_refuse(shared_repo, "goals_write", "links are not followed", **drop_goal(shared_repo))

    assert (outside / "keep.md").read_text(encoding="utf-8") == "outside\n"


@pytest.mark.integration
def test_unreadable_subtree_is_refused(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mark_goal_children_finished(shared_repo, saved=True)
    real = os.walk

    def walk(top: Any, topdown: bool = True, onerror: Any = None, followlinks: bool = False) -> Any:
        if Path(top).name == GOAL and onerror is not None:
            onerror(OSError(13, "access denied", str(Path(top) / "milestones" / REVIEW / "tasks")))
        return real(top, topdown, onerror, followlinks)

    monkeypatch.setattr(os, "walk", walk)
    before = snapshot(shared_repo)

    mcp_refuse(shared_repo, "goals_write", f"could not read goals/{GOAL}/milestones/{REVIEW}/tasks", **drop_goal(shared_repo))

    assert snapshot(shared_repo) == before


@pytest.mark.integration
def test_move_stops_without_rewriting_files_already_changed(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    destination = shared_repo / ".legion/state/goals" / SIDE / "milestones" / REVIEW

    def edit_both() -> None:
        (destination / "tasks/1.json").write_text('{"owner": "edit"}\n', encoding="utf-8")
        (destination / "milestone.json").write_text('{"owner": "edit"}\n', encoding="utf-8")

    inject_once(monkeypatch, edit_both)

    moved = f"goals/{SIDE}/milestones/{REVIEW}"
    message = f"changed while Legion was writing: {moved}/milestone.json; nothing was committed; already written: {moved}, {moved}/tasks/1.json, goals/{GOAL}/milestones/order.json"
    recovery = "the move from {0} to {1} stopped half way. Keep your edits, reconcile the move against the state Git history, then retry"
    message += "; " + recovery.format(f"goals/{GOAL}/milestones/{REVIEW}", moved)
    mcp_refuse(shared_repo, "goals_write", message, **review_move(shared_repo, "planned", goalId=SIDE))

    assert (destination / "tasks/1.json").read_text(encoding="utf-8") == '{"owner": "edit"}\n'


@pytest.mark.integration
def test_finish_refuses_an_edit_hidden_by_assume_unchanged(shared_repo: Path) -> None:
    created = add_idea(shared_repo)
    note = shared_repo / f".legion/state/backlog/{created['id']}.md"
    git(shared_repo, "update-index", "--assume-unchanged", str(note))
    note.write_text("owner edit\n", encoding="utf-8")

    mcp_refuse(
        shared_repo,
        "backlog_write",
        f"commit or restore backlog/{created['id']}.md first",
        action="move",
        item=move_item(stored(shared_repo, f"backlog/{created['id']}.json"), "dropped"),
        why="done",
        tags=backlog_show(shared_repo, created["id"]).tags | backlog_list(shared_repo).tags,
    )

    assert note.read_text(encoding="utf-8") == "owner edit\n"


@pytest.mark.integration
def test_drop_refuses_a_tracked_file_deleted_on_disk(shared_repo: Path) -> None:
    mark_goal_children_finished(shared_repo, saved=True)
    initialize_activity(shared_repo)
    (milestone_folder(shared_repo) / "tasks/1.json").unlink()

    mcp_refuse(shared_repo, "goals_write", f"commit or restore goals/{GOAL}/milestones/{REVIEW}/tasks/1.json first", **drop_goal(shared_repo))


@pytest.mark.integration
def test_move_names_the_nested_dirty_file_among_same_named_notes(closing_repo: Path) -> None:
    notes = [milestone_folder(closing_repo) / folder / "1.md" for folder in ("tasks", "notes")]
    for path in notes:
        path.parent.mkdir(exist_ok=True)
        path.write_text("saved\n", encoding="utf-8")
    git(closing_repo, "add", "-A")
    git(closing_repo, "commit", "--quiet", "-m", "Add words")
    initialize_activity(closing_repo)
    notes[1].write_text("owner edit\n", encoding="utf-8")
    current = stored(closing_repo, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")
    tags = goals_show(closing_repo, GOAL).tags | goals_show(closing_repo, SIDE).tags | goals_list(closing_repo).tags

    mcp_refuse(
        closing_repo,
        "goals_write",
        f"commit or restore goals/{GOAL}/milestones/{REVIEW}/notes/1.md first",
        action="move",
        item={"id": current["id"], "revision": current["revision"]},
        target={"kind": "milestone", "goalId": SIDE},
        why="moved",
        tags=tags,
    )


@pytest.mark.integration
def test_drop_of_a_large_saved_folder_succeeds(shared_repo: Path) -> None:
    mark_goal_children_finished(shared_repo, saved=True)
    folder = milestone_folder(shared_repo) / "tasks"
    numbers = [str(number) for number in range(1, 201)]
    for number in numbers:
        write_json(folder / f"{number}.json", item(number, "Saved", "done", goalId=GOAL, milestoneId=REVIEW))
        (folder / f"{number}.md").write_text("saved\n", encoding="utf-8")
    write_json(folder / "order.json", numbers)
    git(shared_repo, "add", "-A")
    git(shared_repo, "commit", "--quiet", "-m", "Add tasks")

    assert mcp_write(shared_repo, "goals_write", **drop_goal(shared_repo))["outcome"] == "dropped"
    assert not milestone_folder(shared_repo).exists()


@pytest.mark.integration
def test_move_stopped_by_an_io_error_tells_how_to_recover(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = Path.replace
    calls: list[int] = []

    def replace(self: Path, target: Any) -> Path:
        if Path(target).name not in ("head.json", "activity.json"):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    moved = f"goals/{SIDE}/milestones/{REVIEW}"

    message = f"disk full; already written: {moved}, {moved}/tasks/1.json; the move from goals/{GOAL}/milestones/{REVIEW} to {moved} stopped half way. Keep your edits, reconcile"
    mcp_refuse(shared_repo, "goals_write", message, **review_move(shared_repo, "planned", goalId=SIDE))


@pytest.mark.integration
def test_finish_refuses_a_staged_edit_that_the_working_copy_no_longer_shows(shared_repo: Path) -> None:
    created = add_idea(shared_repo)
    note = shared_repo / f".legion/state/backlog/{created['id']}.md"
    saved = note.read_bytes()
    note.write_text("staged edit\n", encoding="utf-8")
    git(shared_repo, "add", str(note))
    note.write_bytes(saved)

    mcp_refuse(
        shared_repo,
        "backlog_write",
        f"commit or unstage backlog/{created['id']}.md first",
        action="move",
        item=move_item(stored(shared_repo, f"backlog/{created['id']}.json"), "dropped"),
        why="done",
        tags=backlog_show(shared_repo, created["id"]).tags | backlog_list(shared_repo).tags,
    )

    assert "staged edit" in git(shared_repo, "diff", "--cached")


def test_a_name_with_a_line_break_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    listing = RunResult(exit_code=0, output="", error="", timed_out=False)
    monkeypatch.setattr(_safe_files, "run_command", lambda *_args, **_kwargs: listing)
    change = Change(removes=[tmp_path / "folder"])
    files = Files(created=set(), rewritten=set(), removed={Path("folder/odd\nname.md")})

    with pytest.raises(StrategyError, match="contains a line break; rename it first"):
        SafeFiles(tmp_path, change).check_saved(files)


# Exercise tag checks through the guarded public write, including the first creation of an order file.
BACKLOG_ORDER = "backlog/order.json"
BACKLOG_ITEM = f"backlog/{ITEM_TWO}.json"
BACKLOG_NOTE = f"backlog/{ITEM_TWO}.md"
MILESTONES = f"goals/{GOAL}/milestones"
MILESTONE_ORDER = f"{MILESTONES}/order.json"
REVIEW_ORDER = f"{MILESTONES}/{REVIEW}/tasks/order.json"
TASKS = f"{MILESTONES}/{DOCS}/tasks"
GOAL_FILE = f"goals/{NEW_GOAL}/goal.json"
GOAL_NOTE = f"goals/{NEW_GOAL}/goal.md"
GOAL_TARGET = {"kind": "goal"}
REVIEW_TARGET = {"kind": "milestone"}
ORDER_TARGET = {"kind": "milestone", "goalId": GOAL}
TASK_TARGET = {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "2"}


@pytest.fixture
def tagged_repo(plain: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Git is the external boundary. The guard, file table, scan and on-disk writes stay real.
    (plain / ".git").mkdir()

    def git_boundary(command: str, arguments: list[str], **_options: object) -> RunResult:
        assert Path(command).stem == "git"
        if arguments[:2] == ["-c", "core.longpaths=true"]:
            arguments = arguments[2:]
        operation = arguments[3 if arguments[0] == "--literal-pathspecs" else 2]
        assert operation in ("rev-parse", "ls-files", "log", "status", "add", "commit")
        output = str(plain) if "--show-toplevel" in arguments else "fixture-commit" if operation == "rev-parse" else ""
        return RunResult(exit_code=0, output=output, error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", git_boundary)
    monkeypatch.setattr(_publishing, "run_command", git_boundary)
    monkeypatch.setattr(_safe_files, "run_command", git_boundary)
    return plain


@pytest.fixture
def closing_repo(shared_repo: Path) -> Path:
    state = shared_repo / ".legion/state"
    write_json(state / GOAL_FILE, item(NEW_GOAL, "Finished work", "done"))
    (state / GOAL_NOTE).write_text("Goal details\n", encoding="utf-8")
    write_json(state / "goals/order.json", [GOAL, NEW_GOAL])
    write_json(state / f"{MILESTONES}/{POLISH}/milestone.json", item(POLISH, "Polish", "done", goalId=GOAL))
    write_json(state / MILESTONE_ORDER, [DOCS, REVIEW, POLISH])
    (state / BACKLOG_NOTE).write_text("Backlog details\n", encoding="utf-8")
    git(shared_repo, "add", "-A")
    git(shared_repo, "commit", "--quiet", "-m", "Fixture for finish checks")
    return shared_repo


SMALL_PICK_UP = {"kind": "task", "description": "Deliver the parked request."}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("group", "action", "source", "fields", "target", "needed"),
    [
        pytest.param("goals", "add", None, {"title": "New", "description": "Add the next step."}, GOAL_TARGET, (), id="add-goal"),
        pytest.param("goals", "add", None, {"title": "New", "description": "Add the next step."}, ORDER_TARGET, (), id="add-milestone"),
        pytest.param("backlog", "add", None, IDEA["item"], {}, (), id="add-backlog"),
        pytest.param("goals", "add", None, {"title": "New", "description": "Add the next step."}, TASK_TARGET, (REVIEW_ORDER,), id="add-task"),
        pytest.param("goals", "set", f"goals/{GOAL}/goal.json", {"title": "Edited"}, GOAL_TARGET, (f"goals/{GOAL}/goal.json",), id="set"),
        pytest.param("backlog", "move", BACKLOG_ITEM, {"status": "open"}, {}, (BACKLOG_ITEM,), id="move-status"),
        pytest.param("goals", "reorder", None, {}, {**ORDER_TARGET, "order": [REVIEW, DOCS]}, (MILESTONE_ORDER,), id="reorder"),
        pytest.param("goals", "move", GOAL_FILE, {"status": "dropped"}, GOAL_TARGET, (GOAL_FILE, GOAL_NOTE, "goals/order.json"), id="drop-goal"),
        pytest.param("goals", "move", GOAL_FILE, {"status": "done", "result": "Checked."}, GOAL_TARGET, (GOAL_FILE, GOAL_NOTE, "goals/order.json"), id="finish-goal"),
        pytest.param("goals", "move", f"{MILESTONES}/{REVIEW}/milestone.json", {"status": "dropped"}, REVIEW_TARGET, (f"{MILESTONES}/{REVIEW}/milestone.json",), id="drop-milestone"),
        pytest.param("goals", "move", f"{TASKS}/2.json", {"status": "done", "result": "Checked."}, {"kind": "task"}, (f"{TASKS}/2.json",), id="finish-task"),
        pytest.param("backlog", "move", BACKLOG_ITEM, {"status": "dropped"}, {}, (BACKLOG_ITEM, BACKLOG_NOTE, BACKLOG_ORDER), id="drop-backlog"),
        pytest.param(
            "goals",
            "move",
            f"{MILESTONES}/{REVIEW}/milestone.json",
            {"status": "planned"},
            {**REVIEW_TARGET, "goalId": SIDE},
            (f"{MILESTONES}/{REVIEW}/milestone.json", REVIEW_ORDER, f"{MILESTONES}/{REVIEW}/tasks/1.json", MILESTONE_ORDER),
            id="move-milestone",
        ),
        pytest.param("backlog", "pick_up", BACKLOG_ITEM, {}, {**GOAL_TARGET, "description": "Deliver the parked request."}, (BACKLOG_ITEM, BACKLOG_NOTE, BACKLOG_ORDER), id="pick-up-goal"),
        pytest.param(
            "backlog", "pick_up", BACKLOG_ITEM, {}, {**TASK_TARGET, "description": "Deliver the parked request."}, (BACKLOG_ITEM, BACKLOG_NOTE, BACKLOG_ORDER, REVIEW_ORDER), id="pick-up-task"
        ),
        pytest.param("backlog", "pick_up", BACKLOG_ITEM, {}, SMALL_PICK_UP, (BACKLOG_ITEM, BACKLOG_NOTE, BACKLOG_ORDER, SMALL_ORDER, SMALL_COUNTER), id="pick-up-small-request"),
    ],
)
def test_tags_needed_per_write(
    closing_repo: Path,
    group: Literal["goals", "backlog"],
    action: Any,
    source: str | None,
    fields: dict[str, Any],
    target: dict[str, Any],
    needed: tuple[str, ...],
) -> None:
    repo = closing_repo
    payload = {**stored(repo, source), **fields} if source else fields
    if action == "move" and group == "goals":
        payload = {name: value for name, value in payload.items() if name in {"id", "revision", "status", "goalId", "milestoneId", "result"}}
    if action == "move" and source == GOAL_FILE and fields.get("status") == "dropped":
        write_json(repo / ".legion/state" / GOAL_FILE, {**stored(repo, GOAL_FILE), "status": "planned"})
        git(repo, "commit", "--quiet", "-am", "Keep the goal open for dropping")
    if action == "move" and source == f"{MILESTONES}/{REVIEW}/milestone.json" and fields.get("status") == "dropped":
        task = f"{MILESTONES}/{REVIEW}/tasks/1.json"
        write_json(repo / ".legion/state" / task, {**stored(repo, task), "status": "done"})
        git(repo, "commit", "--quiet", "-am", "Finish the milestone's task")
    if target == SMALL_PICK_UP:
        force_write(repo, {**SMALL_INPUT, "tags": goals_list(repo).tags})
    read_tags = goals_show(repo, GOAL).tags | goals_show(repo, NEW_GOAL).tags | goals_list(repo).tags | backlog_list(repo).tags | backlog_show(repo, ITEM_TWO).tags
    tags = {path: read_tags[path] for path in needed}
    why = "Owner chose it" if action == "pick_up" or fields.get("status") == "dropped" else None
    intent = "Owner wants this." if target == SMALL_PICK_UP or (action == "add" and target.get("kind") != "task") else None

    def run(tags: dict[str, str]) -> dict[str, object]:
        return write_strategy(
            repo, group, action, None if action == "reorder" else payload, why, Target.model_validate(target), intent=intent, tags=tags, home=repo.parent, caller=fixture_caller(repo.parent)
        )

    for path in needed:
        with pytest.raises(StrategyError, match=re.escape(path)):
            run({name: tag for name, tag in tags.items() if name != path})
    assert run(tags)["tags"]


def reorder_backlog(repo: Path, order: list[str], tags: dict[str, str]) -> dict[str, Any]:
    return write_strategy(repo, "backlog", "reorder", target=Target(order=order), tags=tags, home=repo.parent, caller=fixture_caller(repo.parent))


def set_reason(repo: Path, entry: dict[str, Any], reason: str, tags: dict[str, str]) -> dict[str, Any]:
    return write_strategy(repo, "backlog", "set", {**entry, "reason": reason}, tags=tags, home=repo.parent, caller=fixture_caller(repo.parent))


def test_empty_vs_none_order_tags(tagged_repo: Path) -> None:
    repo = tagged_repo
    order_file = repo / ".legion/state" / BACKLOG_ORDER
    order_file.unlink()
    with pytest.raises(StrategyError, match=r"^read backlog/order\.json first$"):
        reorder_backlog(repo, [ITEM_ONE], {})
    assert not order_file.exists()
    assert reorder_backlog(repo, [ITEM_ONE], {BACKLOG_ORDER: "none"})["order"] == [ITEM_ONE]


def other_launch(repo: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    # Replace the fixture's Guardian with a caller whose receipt must not authorize a write.
    if kind == "none":
        monkeypatch.delenv("LEGION_LAUNCH_ID")
    elif kind == "blank":
        monkeypatch.setenv("LEGION_LAUNCH_ID", "")
    elif kind == "generic":  # A launch receipt without a Guardian or repository.
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(repo.parent, guardian=""))
    elif kind == "other-repository":
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(repo.parent, repo=repo.parent, session=True))
    else:  # The receipt's own file is gone.
        launch_path(repo.parent, "a" * 32).unlink()


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["goals_write", "backlog_write"])
def test_write_without_a_guardian_launch_is_refused_through_mcp(shared_repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    arguments = (
        IDEA
        if tool == "backlog_write"
        else {"action": "add", "item": {"title": "Follow up", "description": "Track the follow-up."}, "target": {"kind": "goal"}, "intent": "Follow up on this", "tags": {}}
    )
    other_launch(shared_repo, monkeypatch, "none")
    before = snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")
    mcp_refuse(shared_repo, tool, f"no Guardian launch for {shared_repo}", **arguments)
    assert (snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")) == before


@pytest.mark.parametrize("kind", ["none", "blank", "generic", "other-repository", "missing-receipt"])
def test_write_and_repair_without_a_guardian_launch_change_nothing(shared_repo: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    other_launch(shared_repo, monkeypatch, kind)
    before = snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD"), git(shared_repo, "status", "--porcelain")
    message = "Read current context" if kind == "other-repository" else "no Guardian launch for"
    with pytest.raises(StrategyError, match=message):
        write_strategy(shared_repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=shared_repo.parent, caller=fixture_caller(shared_repo.parent))
    with pytest.raises(StrategyError, match=message):
        repair(shared_repo, Stores(shared_repo.parent), fixture_caller(shared_repo.parent))
    assert (snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD"), git(shared_repo, "status", "--porcelain")) == before
    assert not (shared_repo / ".legion/temp/activity.json").exists()


def test_another_guardian_writes_with_current_tags(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = backlog_list(shared_repo).tags
    entry = stored(shared_repo, BACKLOG_ITEM)
    authorize(shared_repo, monkeypatch, "b")
    set_reason(shared_repo, entry, "first edit", seen)
    authorize(shared_repo, monkeypatch, "a")
    with pytest.raises(StrategyError, match="changed since you read it"):
        set_reason(shared_repo, entry, "second edit", seen)  # A receipt does not excuse stale tags.
    assert set_reason(shared_repo, stored(shared_repo, BACKLOG_ITEM), "second edit", backlog_list(shared_repo).tags)["item"]["reason"] == "second edit"


def test_direct_writes_use_the_launched_home_and_an_explicit_home_wins(shared_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))  # The receipt lives here.
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "elsewhere")
    assert write_strategy(shared_repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, caller=fixture_caller(shared_repo.parent))["item"]
    with pytest.raises(StrategyError, match="no Guardian launch for"):
        write_strategy(shared_repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=tmp_path / "other", caller=fixture_caller(tmp_path / "other"))


def test_write_through_an_alias_of_the_repository_uses_the_receipt(shared_repo: Path, tmp_path: Path) -> None:
    alias = tmp_path / "alias"
    make_link(alias, shared_repo)
    result = write_strategy(alias, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=tmp_path, caller=fixture_caller(tmp_path))
    assert cast(dict[str, Any], result["item"])["title"] == "Idea"


def test_set_without_item_tag_is_refused(shared_repo: Path) -> None:
    repo = shared_repo
    before = snapshot(repo)
    with pytest.raises(StrategyError, match=rf"^read {re.escape(BACKLOG_ITEM)} first$"):
        set_reason(repo, stored(repo, BACKLOG_ITEM), "changed", {})
    assert snapshot(repo) == before


def test_add_goal_with_empty_tags_succeeds(shared_repo: Path) -> None:
    result = write_strategy(
        shared_repo,
        "goals",
        "add",
        {"title": "New", "description": "Add the next step."},
        target=Target.model_validate(GOAL_TARGET),
        intent="Owner wants this.",
        tags={},
        home=shared_repo.parent,
        caller=fixture_caller(shared_repo.parent),
    )
    assert result["tags"]


def test_first_task_add_needs_explicit_none_for_order_file(shared_repo: Path) -> None:
    repo = shared_repo
    order_file = repo / ".legion/state" / REVIEW_ORDER
    order_file.unlink()
    git(repo, "commit", "--quiet", "-am", "Review has no tasks yet")
    task = Target.model_validate(TASK_TARGET)
    with pytest.raises(StrategyError, match=rf"^read {re.escape(REVIEW_ORDER)} first$"):
        write_strategy(repo, "goals", "add", {"title": "New", "description": "Add the next step."}, target=task, tags={}, home=repo.parent, caller=fixture_caller(repo.parent))
    assert not order_file.exists()
    first_order_tag = goals_list(repo).tags[REVIEW_ORDER]
    assert first_order_tag == "none"
    assert write_strategy(
        repo, "goals", "add", {"title": "New", "description": "Add the next step."}, target=task, tags={REVIEW_ORDER: first_order_tag}, home=repo.parent, caller=fixture_caller(repo.parent)
    )["tags"]


def test_stale_tag_is_refused_with_paths_and_log_tag(tagged_repo: Path) -> None:
    repo = tagged_repo
    old = backlog_list(repo).tags[BACKLOG_ORDER]
    reorder_backlog(repo, [ITEM_ONE], {BACKLOG_ORDER: old})
    with pytest.raises(StrategyError) as failure:
        reorder_backlog(repo, [ITEM_TWO], {BACKLOG_ORDER: old})
    assert str(failure.value) == f"changed since you read it:\n{BACKLOG_ORDER} (you saw {old})\nread the log from {old}"
    assert stored(repo, BACKLOG_ORDER) == [ITEM_ONE]


def test_missing_tag_asks_to_read_first(tagged_repo: Path) -> None:
    with pytest.raises(StrategyError, match=r"^read backlog/.+\.json first$"):
        set_reason(tagged_repo, stored(tagged_repo, BACKLOG_ITEM), "changed", {})


def test_none_for_existing_file_is_refused(tagged_repo: Path) -> None:
    with pytest.raises(StrategyError, match=rf"{BACKLOG_ITEM} \(you saw none\)"):
        set_reason(tagged_repo, stored(tagged_repo, BACKLOG_ITEM), "changed", {BACKLOG_ITEM: "none"})


def test_seen_order_that_disappeared_is_refused(tagged_repo: Path) -> None:
    repo = tagged_repo
    seen = backlog_list(repo).tags
    order_file = repo / ".legion/state" / BACKLOG_ORDER
    order_file.unlink()
    with pytest.raises(StrategyError, match=rf"{BACKLOG_ORDER} \(you saw {seen[BACKLOG_ORDER]}\)"):
        reorder_backlog(repo, [ITEM_ONE], seen)
    assert not order_file.exists()


@pytest.mark.integration
def test_unnamed_file_under_removed_folder_is_refused(closing_repo: Path) -> None:
    repo = closing_repo
    mark_goal_children_finished(repo, saved=True)
    tags = goals_show(repo, GOAL).tags | goals_list(repo).tags
    folder = f"{MILESTONES}/{POLISH}/tasks"
    assert tags[f"{folder}/order.json"] == "none"
    (repo / ".legion/state" / folder).mkdir()
    write_json(repo / ".legion/state" / folder / "order.json", ["1"])
    write_json(repo / ".legion/state" / folder / "1.json", item("1", "Added late", "done", goalId=GOAL, milestoneId=POLISH))
    (repo / ".legion/state" / folder / "1.md").write_text("> Late words.\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "Add a task inside the milestone")
    before = commits(repo)
    current = stored(repo, f"goals/{GOAL}/goal.json")
    with pytest.raises(StrategyError) as failure:
        write_strategy(repo, "goals", "move", move_item(current, "dropped"), "Done", Target(kind="goal"), tags=tags, home=repo.parent, caller=fixture_caller(repo.parent))
    assert str(failure.value).splitlines() == [
        "changed since you read it:",
        f"{folder}/1.json (you saw no tag)",
        f"{folder}/1.md (you saw no tag)",
        f"{folder}/order.json (you saw none)",
        "read fresh",
    ]
    assert (repo / ".legion/state" / folder / "1.md").is_file()
    assert commits(repo) == before


def test_unrelated_extra_tags_are_ignored(tagged_repo: Path) -> None:
    repo = tagged_repo
    tags = backlog_list(repo).tags
    reorder_backlog(repo, [ITEM_ONE], tags)
    assert set_reason(repo, stored(repo, BACKLOG_ITEM), "changed", tags)["item"]["reason"] == "changed"


@pytest.mark.integration
def test_finish_with_merged_list_and_show_tags_succeeds(closing_repo: Path) -> None:
    repo = closing_repo
    shown = backlog_show(repo, ITEM_TWO)
    result = write_strategy(
        repo, "backlog", "move", move_item(stored(repo, BACKLOG_ITEM), "dropped"), "Done", tags=backlog_list(repo).tags | shown.tags, home=repo.parent, caller=fixture_caller(repo.parent)
    )
    assert result["outcome"] == "dropped"
    assert not (repo / ".legion/state" / BACKLOG_NOTE).exists()
    assert stored(repo, BACKLOG_ORDER) == []


@pytest.mark.integration
def test_refusal_lists_all_conflicts_and_uses_the_oldest_seen_tag(closing_repo: Path) -> None:
    repo = closing_repo
    old_order = backlog_list(repo).tags[BACKLOG_ORDER]
    note = repo / ".legion/state" / BACKLOG_NOTE
    note.write_text("Updated details\n", encoding="utf-8")
    tags = backlog_show(repo, ITEM_TWO).tags | {BACKLOG_ORDER: old_order, BACKLOG_ITEM: "none"}
    assert tags[BACKLOG_NOTE] > old_order
    reorder_backlog(repo, [ITEM_TWO, ITEM_ONE], backlog_list(repo).tags)
    note.write_text("More details\n", encoding="utf-8")
    git(repo, "commit", "--quiet", "-am", "Save new details")
    with pytest.raises(StrategyError) as failure:
        write_strategy(repo, "backlog", "move", move_item(stored(repo, BACKLOG_ITEM), "dropped"), "Done", tags=tags, home=repo.parent, caller=fixture_caller(repo.parent))
    assert str(failure.value).splitlines() == [
        "changed since you read it:",
        f"{BACKLOG_ITEM} (you saw none)",
        f"{BACKLOG_NOTE} (you saw {tags[BACKLOG_NOTE]})",
        f"{BACKLOG_ORDER} (you saw {old_order})",
        f"read the log from {old_order}",
    ]


def test_two_writes_from_one_read_second_is_refused_with_tag(tagged_repo: Path) -> None:
    repo = tagged_repo
    seen = backlog_list(repo).tags
    entry = stored(repo, BACKLOG_ITEM)
    set_reason(repo, entry, "first edit", seen)
    with pytest.raises(StrategyError) as failure:
        set_reason(repo, entry, "second edit", seen)
    old = seen[BACKLOG_ITEM]
    assert str(failure.value) == f"changed since you read it:\n{BACKLOG_ITEM} (you saw {old})\nread the log from {old}"


@pytest.mark.parametrize("extra", [{}, {BACKLOG_ITEM: "none"}])
def test_revision_only_mismatch_keeps_generic_stale(tagged_repo: Path, extra: dict[str, str]) -> None:
    repo = tagged_repo
    entry = stored(repo, BACKLOG_ITEM)
    set_reason(repo, entry, "new", backlog_list(repo).tags)
    tags = backlog_list(repo).tags | extra
    with pytest.raises(StrategyError, match=r"^changed since you read it; read it again$"):
        set_reason(repo, entry, "changed", tags)


def test_refusal_without_real_tag_says_read_fresh(tagged_repo: Path) -> None:
    with pytest.raises(StrategyError) as failure:
        reorder_backlog(tagged_repo, [ITEM_ONE], {BACKLOG_ORDER: "none"})
    assert str(failure.value).endswith("\nread fresh")


def test_worked_example_reorder_refused_then_adjusted_retry_accepted(tagged_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tagged_repo
    target = {**ORDER_TARGET, "order": [REVIEW, DOCS]}
    authorize(repo, monkeypatch, "a")
    tag = goals_show(repo, GOAL).tags[MILESTONE_ORDER]
    authorize(repo, monkeypatch, "b")
    write_strategy(repo, "goals", "reorder", target=Target.model_validate(target), tags={MILESTONE_ORDER: tag}, home=repo.parent, caller=fixture_caller(repo.parent))
    authorize(repo, monkeypatch, "a")
    adjusted = Target.model_validate({**target, "order": [POLISH, REVIEW, DOCS]})
    with pytest.raises(StrategyError, match=f"read the log from {tag}$"):
        write_strategy(repo, "goals", "reorder", target=adjusted, tags={MILESTONE_ORDER: tag}, home=repo.parent, caller=fixture_caller(repo.parent))
    entries = read_activity(repo, tag).entries
    assert entries[0].tag == tag
    assert entries[-1].by == "guardian-b"
    assert entries[-1].what == 'goals: reorder "Build docs"'
    assert entries[-1].files == [MILESTONE_ORDER]
    fresh = goals_show(repo, GOAL).tags
    assert write_strategy(repo, "goals", "reorder", target=adjusted, tags=fresh, home=repo.parent, caller=fixture_caller(repo.parent))["order"] == [POLISH, REVIEW, DOCS]


def test_backlog_add_by_other_does_not_refuse(tagged_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tagged_repo
    authorize(repo, monkeypatch, "a")
    tags = goals_show(repo, GOAL).tags
    authorize(repo, monkeypatch, "b")
    write_strategy(repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=repo.parent, caller=fixture_caller(repo.parent))
    authorize(repo, monkeypatch, "a")
    target = Target.model_validate({**ORDER_TARGET, "order": [REVIEW, DOCS]})
    assert write_strategy(repo, "goals", "reorder", target=target, tags=tags, home=repo.parent, caller=fixture_caller(repo.parent))["order"] == [REVIEW, DOCS]


@pytest.mark.integration
def test_matching_tags_keep_the_unsaved_edit_check(closing_repo: Path) -> None:
    repo = closing_repo
    note = repo / ".legion/state" / BACKLOG_NOTE
    assert backlog_list(repo).tags
    note.write_text("Unsaved owner edit\n", encoding="utf-8")
    entry = stored(repo, BACKLOG_ITEM)
    tags = backlog_list(repo).tags | backlog_show(repo, ITEM_TWO).tags
    with pytest.raises(StrategyError, match=f"commit or restore {BACKLOG_NOTE} first"):
        write_strategy(repo, "backlog", "move", move_item(entry, "dropped"), "Done", tags=tags, home=repo.parent, caller=fixture_caller(repo.parent))
    assert note.read_text(encoding="utf-8") == "Unsaved owner edit\n"


def test_returned_tags_allow_follow_up_write(tagged_repo: Path) -> None:
    repo = tagged_repo
    seen = backlog_list(repo).tags
    first = set_reason(repo, stored(repo, BACKLOG_ITEM), "first edit", seen)
    second = set_reason(repo, first["item"], "second edit", first["tags"])
    assert second["item"]["reason"] == "second edit"
    assert second["tags"][BACKLOG_ITEM] != first["tags"][BACKLOG_ITEM]


SMALL_INPUT = {
    "action": "add",
    "target": {"kind": "task"},
    "item": {"title": "Fix the links", "description": "Make the guide links work."},
    "intent": "Please fix the broken links.",
}


@pytest.mark.parametrize(
    ("parents", "intent", "message"),
    [
        ({"goalId": GOAL}, "Please fix it.", "target.milestoneId: required; name the milestone, or omit both for a small request"),
        ({"milestoneId": DOCS, "number": "4"}, "Please fix it.", "not found on its own; send target.goalId if it belongs to a goal"),
        ({"milestoneId": SMALL_MILESTONE, "number": "1"}, "Please fix it.", "target.number: Legion numbers small requests"),
        ({"goalId": GOAL, "milestoneId": SMALL_MILESTONE}, "Please fix it.", f"item {SMALL_MILESTONE} not found"),
        ({}, None, "intent: required"),
    ],
)
def test_a_small_request_validates_its_target(plain: Path, parents: dict[str, str], intent: str | None, message: str) -> None:
    request = {**SMALL_INPUT, "target": {"kind": "task", **parents}, "intent": intent}
    refuse(plain, "goals_write", message, **request)


@pytest.mark.integration
def test_the_first_small_request_is_one_commit_and_list_tags_can_finish_it(shared_repo: Path) -> None:
    before = goals_list(shared_repo)
    assert before.tags[SMALL_ORDER] == before.tags[SMALL_COUNTER] == "none"
    count = commits(shared_repo)
    answer = mcp_write(shared_repo, "goals_write", **SMALL_INPUT, tags=before.tags)
    assert commits(shared_repo) == count + 1
    assert answer["note"] == "Added as a small request, without a milestone."
    assert (answer["item"]["id"], answer["item"]["goalId"], answer["item"]["milestoneId"]) == ("1", SMALL_GOAL, SMALL_MILESTONE)
    assert set(answer["tags"]) == {
        f"goals/{SMALL_GOAL}/goal.json",
        f"{SMALL_FOLDER}/milestone.json",
        f"{SMALL_FOLDER}/tasks/1.json",
        f"{SMALL_FOLDER}/tasks/1.md",
        SMALL_ORDER,
    }
    mcp_refuse(shared_repo, "goals_write", "changed since you read it", **SMALL_INPUT, tags=before.tags)
    listing = goals_list(shared_repo)
    assert [task.id for task in listing.tasks] == ["1"]
    assert SMALL_GOAL not in {goal.id for goal in listing.goals}
    assert listing.counts == {"goal": 2, "milestone": 4, "task": 6}
    finished = mcp_write(shared_repo, "goals_write", action="move", item={**answer["item"], "status": "done", "result": "Links checked."}, tags=listing.tags)
    assert finished["outcome"] == "done"
    assert stored(shared_repo, SMALL_ORDER) == []
    [closed] = [row for row in goals_list(shared_repo, True).closed if row.id == f"{SMALL_MILESTONE}/1"]
    assert closed.file is not None
    assert "Please fix the broken links." in (shared_repo / ".legion/state" / closed.file).read_text(encoding="utf-8")
    again = mcp_write(shared_repo, "goals_write", **SMALL_INPUT, tags=goals_list(shared_repo).tags)
    assert again["item"]["id"] == "2"


def make_long_windows_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    task_file = Path(".legion/state") / SMALL_FOLDER / "tasks/1.json"
    repo = tmp_path / ("p" * (275 - len(str(tmp_path / task_file)) - 1))
    assert len(str(repo / task_file)) >= 275
    init_repo(repo)
    write_scaffold(repo)
    history(repo / ".legion/state")
    (repo / ".gitignore").write_text(".legion/temp/\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "Fixture")
    authorize(repo, monkeypatch)
    return repo, repo / task_file


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows Git path limit")
def test_a_small_request_can_be_saved_and_finished_under_a_long_windows_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, task_file = make_long_windows_repo(tmp_path, monkeypatch)
    task = mcp_write(repo, "goals_write", **SMALL_INPUT, tags=goals_list(repo).tags)["item"]
    assert task_file.is_file()
    finished = mcp_write(repo, "goals_write", action="move", item=move_item(task, "done"), tags=goals_list(repo).tags)
    assert finished["outcome"] == "done"
    assert not task_file.exists()
    [closed] = [row for row in goals_list(repo, True).closed if row.id == f"{SMALL_MILESTONE}/1"]
    assert closed.title == "Fix the links"
    assert git(repo, "status", "--porcelain", "--", ".legion/state") == ""
    assert "core.longpaths" not in git(repo, "config", "--get-regexp", "^core[.]")


def test_a_milestone_without_a_goal_files_its_tasks(plain: Path) -> None:
    answer = write(plain, "goals_write", action="add", target={"kind": "milestone"}, item=SMALL_INPUT["item"], intent="Keep the links working.")
    milestone = answer["item"]
    assert answer["note"] == "Added without a goal."
    task = write(plain, "goals_write", **{**SMALL_INPUT, "target": {"kind": "task", "milestoneId": milestone["id"], "number": "7"}})["item"]
    assert [entry.id for entry in goals_list(plain).milestones] == [milestone["id"]]
    assert goals_show(plain, SMALL_GOAL).goal is not None
    with pytest.raises(StrategyError, match="not found"):
        goals_show(plain, "On its own")
    write(plain, "goals_write", action="move", item={**task, "status": "done", "result": "Checked links."})
    finished = write(plain, "goals_write", action="move", item={**milestone, "status": "done", "result": "Checked."})
    assert finished["outcome"] == "done"
    assert goals_list(plain).milestones == []
    [closed] = [row for row in goals_list(plain, True).closed if row.id == milestone["id"]]
    assert closed.file is not None
    history_text = (plain / ".legion/state" / closed.file).read_text(encoding="utf-8")
    assert "Keep the links working." in history_text
    assert "Task 7: Fix the links" in history_text
    assert "Please fix the broken links." in history_text
    assert 'result: "Checked links."' in history_text


@pytest.mark.parametrize("damage", ["missing", "no-number"])
@pytest.mark.integration
def test_a_damaged_fixed_parent_does_not_start_again(shared_repo: Path, damage: str) -> None:
    mcp_write(shared_repo, "goals_write", **SMALL_INPUT, tags=goals_list(shared_repo).tags)
    state = shared_repo / ".legion/state"
    record = state / SMALL_COUNTER
    if damage == "no-number":
        value = stored(shared_repo, f"{SMALL_FOLDER}/milestone.json")
        del value["lastNumber"]
        write_json(record, value)
    else:
        record.unlink()
    before = snapshot(shared_repo)
    failed, answer = call(shared_repo, "goals_write", {**SMALL_INPUT, "tags": goals_list(shared_repo).tags})
    assert failed
    assert SMALL_COUNTER in answer
    if damage == "no-number":
        assert any(SMALL_COUNTER in problem and "lastNumber" in problem for problem in goals_list(shared_repo).problems)
    else:
        assert "except work the history already holds" in answer
    assert snapshot(shared_repo) == before


@pytest.mark.parametrize("identifier", [SMALL_GOAL, SMALL_MILESTONE])
@pytest.mark.parametrize("action", ["set", "move", "reorder"])
def test_the_fixed_parents_cannot_change(plain: Path, identifier: str, action: str) -> None:
    write(plain, "goals_write", **SMALL_INPUT)
    kind = "goal" if identifier == SMALL_GOAL else "milestone"
    request: dict[str, Any] = {"action": action}
    if action == "reorder":
        request["target"] = {"kind": kind, "order": [identifier]}
    else:
        request["item"] = {"id": identifier, "revision": 1, **({"status": "active"} if action == "move" else {"title": "Renamed"})}
    refuse(plain, "goals_write", "this place for work without a parent cannot be changed", **request)


@pytest.mark.parametrize(("status", "send_status"), [("planned", False), ("done", False), ("done", True), ("dropped", False), ("dropped", True)])
def test_only_an_open_milestone_can_leave_its_goal(plain: Path, status: str, send_status: bool) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}/milestone.json"
    old = {**stored(plain, path), "status": status}
    write_json(plain / ".legion/state" / path, old)
    fields = {"id": old["id"], "revision": old["revision"], **({"status": status} if send_status else {})}
    request = {"action": "move", "item": fields, "target": {"goalId": SIDE}, "why": "Settled." if status == "dropped" and send_status else None}
    if status != "planned":
        message = "To keep its history complete, leave a finished milestone in its goal and move milestones only while they are open."
        for goal_id in (SIDE, SMALL_GOAL):
            refuse(plain, "goals_write", message, **{**request, "target": {"goalId": goal_id}})
        assert write(plain, "goals_write", **{**request, "target": {"goalId": GOAL}})["skip"] == "already done"
        goal = stored(plain, f"goals/{GOAL}/goal.json")
        finished = write(plain, "goals_write", action="move", item=move_item(goal, "done"), force=True, why="Settled.")
        record = (plain / ".legion/state" / finished["history"]).read_text(encoding="utf-8")
        assert f'### Milestone: {old["title"]}\n\n- id: "{REVIEW}"\n- outcome: "{status}"' in record
        return
    moved = write(plain, "goals_write", **request)["item"]
    assert moved["goalId"] == SIDE
    assert stored(plain, f"goals/{SIDE}/milestones/{REVIEW}/tasks/1.json")["goalId"] == SIDE


def test_pick_up_and_reorder_small_requests(plain: Path) -> None:
    write(plain, "goals_write", **SMALL_INPUT)
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    target = {"kind": "task", "description": "Document the helper."}
    refuse(plain, "backlog_write", "target.number: Legion numbers small requests", action="pick_up", item=source, target={**target, "number": "2"})
    result = write(plain, "backlog_write", action="pick_up", item=source, target=target, intent="Please document it.")
    assert result["note"] == "Added as a small request, without a milestone."
    assert result["item"]["id"] == "2"
    assert "Please document it." in (plain / ".legion/state" / SMALL_FOLDER / "tasks/2.md").read_text(encoding="utf-8")
    reordered = act(plain, "goals_write", action="reorder", target={"kind": "task", "order": ["2", "1"]})
    assert data(reordered)["order"] == ["2", "1"]
    assert reordered.subject == 'goals: reorder "Small requests"'
    assert [task.id for task in goals_list(plain).tasks] == ["2", "1"]


def test_reorder_milestones_without_a_goal_names_the_group(plain: Path) -> None:
    added = write(plain, "goals_write", **{**SMALL_INPUT, "target": {"kind": "milestone"}})
    order = [added["item"]["id"]]
    reordered = act(plain, "goals_write", action="reorder", target={"kind": "milestone", "order": order})
    assert reordered.subject == 'goals: reorder "Without a goal"'


@pytest.mark.integration
def test_confirmed_finish_of_an_ordered_milestone_on_its_own(shared_repo: Path) -> None:
    request = {"action": "add", "target": {"kind": "milestone"}, "item": SMALL_INPUT["item"], "intent": "Repair the guide.", "tags": goals_list(shared_repo).tags}
    milestone = force_write(shared_repo, request)["item"]
    order = {"action": "reorder", "target": {"kind": "milestone", "order": [milestone["id"]]}, "tags": goals_list(shared_repo).tags}
    force_write(shared_repo, order)
    force_write(shared_repo, {**SMALL_INPUT, "target": {"kind": "task", "milestoneId": milestone["id"], "number": "1"}, "tags": goals_list(shared_repo).tags})
    finish = {"action": "move", "item": {**milestone, "status": "done", "result": "Guide checked."}, "tags": goals_list(shared_repo).tags}
    refusal = open_refusal(shared_repo, finish)
    parent_order = f"goals/{SMALL_GOAL}/milestones/order.json"
    assert parent_order in refusal["tags"]
    answer = force_write(shared_repo, {**finish, "force": True, "why": "The extra repair can wait.", "tags": refusal["tags"]})
    assert answer["dropped"] == [f"{milestone['id']}/1"]
    assert stored(shared_repo, parent_order) == []
    history_file = shared_repo / ".legion/state" / answer["history"]
    assert 'reason: "The extra repair can wait."' in history_file.read_text(encoding="utf-8")


@pytest.mark.integration
def test_restore_fixed_goal_uses_the_state_after_filing_a_milestone(shared_repo: Path) -> None:
    repo = shared_repo
    force_write(repo, {**SMALL_INPUT, "tags": goals_list(repo).tags})
    milestone = force_write(repo, {**SMALL_INPUT, "target": {"kind": "milestone"}, "tags": goals_list(repo).tags})["item"]
    force_write(repo, {"action": "move", "item": {**milestone, "status": "done", "result": "Checked."}, "tags": goals_show(repo, milestone["id"]).tags})
    last_intact = git(repo, "rev-parse", "HEAD")
    folder = f".legion/state/goals/{SMALL_GOAL}"
    git(repo, "rm", "-r", "--", folder)
    mcp_refuse(repo, "goals_write", "from state commit HEAD", **SMALL_INPUT, tags=goals_list(repo).tags)
    git(repo, "commit", "-m", "Remove fixed goal")
    mcp_refuse(repo, "goals_write", f"from state commit {last_intact}", **SMALL_INPUT, tags=goals_list(repo).tags)
    git(repo, "restore", "--source", last_intact, "--staged", "--worktree", "--", folder)
    git(repo, "commit", "-m", "Restore last intact fixed goal")
    assert not goals_list(repo).milestones
    assert force_write(repo, {**SMALL_INPUT, "tags": goals_list(repo).tags})["item"]["id"] == "2"


@pytest.mark.parametrize("damage", ["counter", "order"])
def test_small_request_finishes_without_a_counter_or_order(plain: Path, damage: str) -> None:
    task = write(plain, "goals_write", **SMALL_INPUT)["item"]
    state = plain / ".legion/state"
    if damage == "counter":
        (state / SMALL_COUNTER).unlink()
    else:
        (state / SMALL_ORDER).unlink()
    finished = write(plain, "goals_write", action="move", item={**task, "status": "done", "result": "Checked links."})
    assert finished["outcome"] == "done"
    [closed] = [row for row in goals_list(plain, True).closed if row.id == f"{SMALL_MILESTONE}/1"]
    assert closed.why == "Checked links."
    if damage == "order":
        assert write(plain, "goals_write", **SMALL_INPUT)["item"]["id"] == "2"


def test_a_fixed_parent_is_not_created_over_existing_files(plain: Path) -> None:
    state = plain / ".legion/state"
    write_json(state / f"goals/{SMALL_GOAL}/goal.json", item(SMALL_GOAL, "On its own", "planned"))
    write_json(state / SMALL_ORDER, ["1"])
    refuse(plain, "goals_write", f"restore {SMALL_COUNTER}", **SMALL_INPUT)
