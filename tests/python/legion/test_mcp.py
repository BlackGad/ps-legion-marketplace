import builtins
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import anyio
import pytest
import strategy_fixtures
import test_dispatch
import test_strategy_writes
from cli_runner import run
from dispatch_fakes import external_dispatch, reserve
from launch_fakes import register_launch, seed_guardian
from launcher_fakes import only_on_path, write_executable
from legion.core._process import process_started_at
from legion.core._run import run_command
from legion.core._strategy_models import TITLE_LIMIT
from legion.mcp import _paging
from legion.mcp.server import build
from legion.services.dispatch import _attachments
from legion.services.post.channels import Capabilities, Channel
from legion.services.repository import _guard
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session_store import SessionStore
from legion.services.strategy import backlog_list, goals_list
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
from mcp_protocol_fake import TOOLS, Connection
from post_fixtures import open_test_post, set_test_channel
from strategy_fixtures import (
    ITEM_ONE,
    ITEM_TWO,
    SIDE,
    seed,
    track_scaffold,
    write_scaffold,
)
from test_activity import pend
from test_dispatch import SESSION, DispatchBench
from test_limits import (
    ACCOUNTS,
    Bench,
    copilot_quota,
    copilot_replies,
    write_settings,
)
from test_open_chat import attached
from test_strategy_writes import call, make_repo
from waiting import eventually

pytest_plugins = ["status_parity"]
dispatch = test_dispatch.dispatch
paging_repo = strategy_fixtures.paging_repo
shared_repo = test_strategy_writes.shared_repo
pytestmark = pytest.mark.integration


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    result = Bench(tmp_path, monkeypatch)
    write_settings(result.home, ACCOUNTS)
    return result


@pytest.fixture
def connection(bench: Bench) -> Iterator[Connection]:
    result = Connection(bench.home)
    try:
        result.ready()
        yield result
    finally:
        result.close()


def wait_pid(path: Path) -> int:
    # The writer renames the closed file into place, so Windows can open it for reading.
    eventually(path.is_file, f"PID file {path.name}")
    return int(path.read_text(encoding="utf-8"))


def assert_dead(pid: int) -> None:
    eventually(lambda: process_started_at(pid) is None, f"process {pid} to exit after disconnect", timeout=5)


def test_mcp_lists_status_limits_strategy_and_dispatch_tools(connection: Connection) -> None:
    connection.send("tools/list", request=3)
    tools = connection.receive(3)["result"]["tools"]
    assert {tool["name"] for tool in tools} == TOOLS
    assert all(tool["description"] and "\n" not in tool["description"] for tool in tools)
    assert all(tool["outputSchema"] for tool in tools if tool["name"] != "overseer")
    assert "outputSchema" not in next(tool for tool in tools if tool["name"] == "overseer")
    limits = next(tool for tool in tools if tool["name"] == "limits")
    status = next(tool for tool in tools if tool["name"] == "status")
    assert "accounts" in limits["inputSchema"]["required"]
    assert limits["annotations"]["readOnlyHint"] is False
    assert limits["annotations"]["destructiveHint"] is False
    assert limits["annotations"]["openWorldHint"] is True
    assert status["annotations"]["readOnlyHint"] is True
    assert status["annotations"]["openWorldHint"] is True
    status_inputs = status["inputSchema"]["properties"]
    assert set(status_inputs) == {"view", "repo", "page", "tag", "max_tokens", "session", "full"}
    assert status_inputs["page"]["minimum"] == status_inputs["page"]["default"] == 1
    assert status_inputs["max_tokens"]["anyOf"] == [{"minimum": 0, "type": "integer"}, {"type": "null"}]
    assert not status["inputSchema"].get("required")
    view = status_inputs["view"]
    assert view["enum"] == ["overview", "takeover"]
    assert view["default"] == "overview"
    writer = next(tool["inputSchema"] for tool in tools if tool["name"] == "context_write")
    properties = writer["properties"]
    assert set(properties) == {"action", "text", "scope", "repo", "override", "session"}
    assert writer["required"] == ["action", "text"]
    assert properties["scope"]["default"] == "repo"
    assert set(properties["scope"]["enum"]) == {"repo", "guardian", "global", "team", "knowledge"}
    assert properties["override"]["type"] == "boolean"
    assert properties["override"]["default"] is False
    dispatch = next(tool for tool in tools if tool["name"] == "dispatch")
    schema = dispatch["inputSchema"]
    assert schema["required"] == ["action"]
    assert set(schema["properties"]) == {"action", "request", "id", "task_key", "abandon", "session"}
    assert schema["properties"]["action"]["enum"] == ["start", "link", "progress", "collect", "close"]
    request = schema["$defs"]["Request"]
    assert set(request["required"]) == {"id", "account", "brief", "report", "intent", "kind", "task"}
    assert request["properties"]["kind"]["enum"] == ["research", "plan", "build", "check"]
    assert set(request["properties"]) == {
        "id",
        "account",
        "brief",
        "report",
        "repo",
        "worktree",
        "intent",
        "model",
        "commit",
        "resume",
        "effort",
        "expected_minutes",
        "kind",
        "task",
        "task_key",
        "attachments",
    }
    attachments = request["properties"]["attachments"]
    assert attachments["type"] == "array"
    assert attachments["items"]["type"] == "string"
    assert attachments["default"] == []
    assert dispatch["annotations"] == {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}
    assert {"dispatch_close", "progress"}.isdisjoint(tool["name"] for tool in tools)
    for name in ("goals", "backlog"):
        reads = next(tool for tool in tools if tool["name"] == name)
        assert reads["inputSchema"]["required"] == ["action"]
        properties = reads["inputSchema"]["properties"]
        assert properties["page"]["minimum"] == properties["page"]["default"] == 1
        assert properties["max_tokens"]["anyOf"] == [{"minimum": 0, "type": "integer"}, {"type": "null"}]
        assert reads["annotations"]["readOnlyHint"] is True
    log = next(tool for tool in tools if tool["name"] == "activity")
    assert log["inputSchema"]["required"] == ["since"]
    assert set(log["inputSchema"]["properties"]) == {"since", "repo", "page", "tag", "max_tokens", "session"}
    assert log["annotations"]["readOnlyHint"] is True
    for name in ("goals", "backlog"):
        assert "without changing anything" not in next(tool for tool in tools if tool["name"] == name)["description"]
    for name in ("goals_write", "backlog_write"):
        changes = next(tool for tool in tools if tool["name"] == name)
        assert changes["inputSchema"]["required"] == ["action", "tags"]
        assert changes["annotations"]["readOnlyHint"] is False
        assert changes["annotations"]["openWorldHint"] is False
    goals_item = next(tool for tool in tools if tool["name"] == "goals_write")["inputSchema"]["properties"]["item"]
    assert goals_item["properties"]["title"]["maxLength"] == TITLE_LIMIT
    description = goals_item["properties"]["description"]
    assert description["minLength"] == 1
    assert description["maxLength"] == 200
    assert "dashboard" in description["description"]
    assert "required" not in goals_item
    backlog = next(tool for tool in tools if tool["name"] == "backlog_write")["inputSchema"]["properties"]
    backlog_item = backlog["item"]
    assert backlog_item["properties"]["title"]["maxLength"] == TITLE_LIMIT
    assert "description" not in backlog_item["properties"]
    assert backlog["target"]["properties"]["description"] == description


def test_goals_write_refuses_a_title_over_the_limit_before_the_service_runs(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            result = await session.call_tool("goals_write", {"action": "add", "item": {"title": "x" * (TITLE_LIMIT + 1)}, "tags": {}})
            assert result.isError
            assert "Input validation error" in str(result.content)
            assert f"item.title: String should have at most {TITLE_LIMIT} characters" in str(result.content)

    anyio.run(check)


def test_all_hosts_register_same_installed_command() -> None:
    root = Path(__file__).resolve().parents[3] / "plugins/legion"
    config = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))
    assert config["mcpServers"] == {
        "legion": {
            "type": "stdio",
            "command": "legion",
            "args": ["mcp"],
            "env": {name: f"${{{name}:-}}" for name in ("LEGION_HOME", "LEGION_LAUNCH_ID", "LEGION_ROLE", "LEGION_TASK")},
            "tools": [
                "status",
                "overseer",
                "context",
                "context_write",
                "limits",
                "goals",
                "backlog",
                "goals_write",
                "backlog_write",
                "activity",
                "dispatch",
                "inbox",
                "inbox_write",
                "inbox_owner",
                "story",
                "artifacts",
            ],
        }
    }
    assert json.loads((root / "plugin.json").read_text(encoding="utf-8"))["mcpServers"] == "./.mcp.json"
    # Codex silently drops a server that carries Copilot's tools list, so it reads its own file with the same command.
    assert json.loads((root / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["mcpServers"] == "./.codex-plugin/mcp.json"
    codex = json.loads((root / ".codex-plugin/mcp.json").read_text(encoding="utf-8"))
    shared = config["mcpServers"]["legion"]
    assert codex["mcpServers"] == {"legion": {"command": shared["command"], "args": shared["args"], "env_vars": ["LEGION_ROLE", "LEGION_TASK"]}}
    # Claude discovers the root .mcp.json automatically. No host user configuration is written.
    assert (root / ".claude-plugin/plugin.json").is_file()
    member = (root / "skills/legion-member/SKILL.md").read_text(encoding="utf-8")
    assert "Never use Legion's MCP tools" in member


def test_mcp_status_equals_cli_and_writes_nothing(parity_home: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    caps = Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))
    with open_test_post(home, session_exists=lambda _: False) as post:
        set_test_channel(post, Channel(id="quill", name="Quill", mode="simple", own_program=True, capabilities=caps))
    assert reserve(home, "pending", repo=repo)
    head = _guard.guard_path(repo).parent / "legion/head.json"
    head.parent.mkdir(parents=True)
    head.write_text('{"last":"0abcdefghi","pending":null}', encoding="utf-8")
    git = shutil.which("git")
    assert git is not None
    only_on_path(monkeypatch, tmp_path, Path(git).parent)
    assert run(["--home", str(home), "status", "--json"]) == 0
    expected = json.loads(capsys.readouterr().out)["data"]
    assert set(expected) == {"legion", "accounts", "channels", "containers", "workers", "issues", "proofs"}
    assert expected["channels"] == [{"id": "quill", "name": "Quill", "kind": "own-program", "state": "Unknown"}]
    before = {str(path): path.read_bytes() for path in home.rglob("*") if path.is_file()}

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            for arguments in ({}, {"repo": str(repo)}):
                result = await session.call_tool("status", arguments)
                assert not result.isError
                assert result.structuredContent == {"result": expected}
        params = StdioServerParameters(command=sys.executable, args=["-m", "legion.cli", "--home", str(home), "mcp"], env=dict(os.environ))
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("status", {"repo": str(repo)})
            assert not result.isError
            assert result.structuredContent == {"result": expected}

    anyio.run(check)
    assert before == {str(path): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def test_stdio_limits_equals_cli_explicit_accounts(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    quota = copilot_quota(
        "premium_interactions",
        budgetMetadata={
            "entitlement": 300,
            "remainingPercentage": 80,
            "overage": 9,
            "overageLimit": 60,
            "overageAllowedWhenExhausted": True,
        },
    )
    bench.metadata("copilot", copilot_replies([quota]))
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--id", "claude-a", "--json"]) == 0
    expected = json.loads(capsys.readouterr().out)["data"]
    assert [account["rows"][0]["left"] for account in expected] == ["80%", "unknown"]

    async def check() -> None:
        params = StdioServerParameters(command=sys.executable, args=["-m", "legion.cli", "--home", str(bench.home), "mcp"], env=dict(os.environ))
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("limits", {"accounts": ["copilot-a", "claude-a"]})
            assert not result.isError
            # MCP structured output requires an object; the SDK wraps array results.
            assert result.structuredContent is not None
            reports = result.structuredContent["result"]
            paid = reports[0]["rows"][-1]
            assert (paid["window"], paid["left"], paid["unit"], paid["used_amount"], paid["limit_amount"]) == ("paid", "85%", "requests", "9", "60")
            assert all(reports[1]["rows"][0][field] is None for field in ("unit", "used_amount", "limit_amount", "left_amount"))
            assert reports[0]["observed_at"] > expected[0]["observed_at"]
            assert reports == [expected[0] | {"observed_at": reports[0]["observed_at"]}, expected[1]]

    anyio.run(check)
    assert len(bench.calls("copilot")) == 2
    assert bench.calls("claude") == []


@pytest.mark.parametrize(
    ("action", "service", "text"),
    [("progress", "dispatch_progress", "skipped 3 bytes\nmember output"), ("close", "close_dispatch", "closed: dispatch run-1")],
)
def test_mcp_string_results_keep_sdk_shape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str, service: str, text: str) -> None:
    monkeypatch.setattr(f"legion.mcp._dispatch_tool.{service}", lambda *_args, **_kwargs: text)

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            result = await session.call_tool("dispatch", {"action": action, "id": "run-1"})
            assert not result.isError
            assert result.structuredContent == {"result": text}

    anyio.run(check)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({}, "accounts"),
        ({"accounts": []}, "name at least one account"),
        ({"accounts": ["claude-a", "unknown"]}, "unknown account"),
        ({"accounts": "claude-a"}, "array"),
        ({"accounts": '["claude-a"]'}, "array"),
        ({"accounts": '["codex-a"]'}, "array"),
        ({"accounts": {"0": "claude-a"}}, "array"),
        ({"accounts": [42]}, "string"),
    ],
)
def test_invalid_limits_never_start_probes(connection: Connection, bench: Bench, arguments: dict[str, Any], message: str) -> None:
    connection.send("tools/call", {"name": "limits", "arguments": arguments}, 3)
    result = connection.receive(3)["result"]
    assert result["isError"]
    assert message in str(result["content"])
    assert not list(bench.logs.iterdir())


def test_mcp_limits_requires_ids_on_a_fresh_home(connection: Connection, bench: Bench) -> None:
    (bench.home / ".legion/configuration/personalisation.json").unlink()
    connection.send("tools/call", {"name": "limits", "arguments": {"accounts": []}}, 3)
    result = connection.receive(3)["result"]
    assert result["isError"]
    assert "name at least one account" in str(result["content"])


def test_default_single_account_is_usable(connection: Connection, bench: Bench) -> None:
    connection.send("tools/call", {"name": "limits", "arguments": {"accounts": ["copilot-a"]}}, 3)
    result = connection.receive(3)["result"]
    assert not result.get("isError", False)
    assert result["structuredContent"]["result"][0]["account"] == "copilot-a"
    assert len(bench.calls("copilot")) == 1
    assert bench.calls("claude") == []


def test_default_multi_account_call_returns_results_in_selection_order(connection: Connection, bench: Bench) -> None:
    connection.send("tools/call", {"name": "limits", "arguments": {"accounts": ["copilot-a", "claude-a"]}}, 3)
    result = connection.receive(3)["result"]
    assert not result.get("isError", False), result
    assert [entry["account"] for entry in result["structuredContent"]["result"]] == ["copilot-a", "claude-a"]
    assert len(bench.calls("copilot")) == 1
    assert bench.calls("claude") == []


def test_reads_need_no_second_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    repo.mkdir()
    track_scaffold(repo)
    seed(repo)
    write_settings(home, [{"id": "claude-a", "tool": "claude", "configDir": "~/.claude"}])
    git = shutil.which("git")
    assert git is not None
    only_on_path(monkeypatch, tmp_path, Path(git).parent)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "no-python"))
    calls: list[tuple[str, dict[str, Any]]] = [
        ("status", {"repo": str(repo)}),
        ("goals", {"action": "list", "repo": str(repo)}),
        ("backlog", {"action": "list", "repo": str(repo)}),
        ("limits", {"accounts": ["claude-a"]}),
    ]

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            for tool, arguments in calls:
                result = await session.call_tool(tool, arguments)
                assert not result.isError, (tool, result.content)

    anyio.run(check)


def test_limits_reads_the_selected_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other = tmp_path / "home", tmp_path / "other"
    other.mkdir()
    write_settings(home, [{"id": "claude-a", "tool": "claude", "configDir": "~/.claude"}])
    only_on_path(monkeypatch, tmp_path)
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.setenv("HOME", str(other))
    monkeypatch.setenv("USERPROFILE", str(other))

    async def check() -> None:
        async with create_connected_server_and_client_session(build()) as session:
            result = await session.call_tool("limits", {"accounts": ["claude-a"]})
            assert not result.isError, result.content
            assert result.structuredContent is not None
            assert [row["account"] for row in result.structuredContent["result"]] == ["claude-a"]

    anyio.run(check)


@pytest.mark.parametrize(("tool", "arguments"), [("status", {"view": "takeover"}), ("goals", {"action": "list"}), ("backlog", {"action": "list"})])
def test_reads_refuse_a_folder_that_does_not_exist(tmp_path: Path, tool: str, arguments: dict[str, Any]) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            result = await session.call_tool(tool, {**arguments, "repo": str(tmp_path / "gone")})
            assert result.isError
            assert "Context path must be an existing folder" in str(result.content)

    anyio.run(check)


def test_calls_at_once_answer_apart_and_print_only_protocol_messages(shared_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    seed(shared_repo)
    write_settings(home, [{"id": "claude-a", "tool": "claude", "configDir": "~/.claude"}])
    # A damaged record makes the status answers carry a warning. The uncommitted file keeps the reads from repairing it.
    (shared_repo / ".git/legion").mkdir(parents=True, exist_ok=True)
    (shared_repo / ".git/legion/head.json").write_text("{broken", encoding="utf-8")
    (shared_repo / ".legion/state/note.md").write_text("Not committed.", encoding="utf-8")
    (tmp_path / "other").mkdir()
    other_repo = make_repo(tmp_path / "other", "shared", monkeypatch)
    # Two open chats, each with its own repository and handoff, call one server.
    monkeypatch.delenv("LEGION_LAUNCH_ID")
    calls_as = []
    for guardian, folder, handoff in (("river", shared_repo, b"## Now\nPublish.\n"), ("stone", other_repo, None)):
        seed_guardian(home, guardian, "Review the work.")
        chat = SessionStore(home).create_session(guardian, "codex", "", folder, open_chat=True)
        if handoff:
            store = SessionStore(home)
            store.save_handoff(chat.id, handoff.decode(), tags=store.read_handoff(chat.id).tags)
        calls_as.append(open_chat_launch(chat, chat.conversations[0]).call_id)
    git = shutil.which("git")
    assert git is not None
    only_on_path(monkeypatch, tmp_path, Path(git).parent)
    # Unbuffered, so a stray print reaches the pipe at once and cannot hide in a buffer.
    monkeypatch.setenv("PYTHONUNBUFFERED", "1")
    repo = str(shared_repo)
    calls: dict[int, tuple[str, dict[str, Any]]] = {
        3: ("status", {"repo": repo, "session": calls_as[0]}),
        4: ("status", {"repo": repo, "view": "takeover", "session": calls_as[0]}),
        9: ("status", {"repo": str(other_repo), "session": calls_as[1]}),
        5: ("goals", {"action": "list", "repo": repo}),
        6: ("backlog", {"action": "list", "repo": repo}),
        7: ("limits", {"accounts": ["claude-a"]}),
        8: ("goals", {"action": "show", "id": "no such goal", "repo": repo}),
    }
    connection = Connection(home)
    try:
        connection.ready()
        for request, (tool, arguments) in calls.items():
            connection.send("tools/call", {"name": tool, "arguments": arguments, "_meta": {"progressToken": str(request)}}, request)
        answers: dict[int, dict[str, Any]] = {}
        while answers.keys() != calls.keys():
            message = connection.messages.get(timeout=90)
            if "id" in message:
                answers[message["id"]] = message["result"]
    finally:
        connection.close()
    messages = [json.loads(line) for line in connection.output]
    assert all(message["jsonrpc"] == "2.0" for message in messages)
    assert any(message.get("method") == "notifications/progress" and message["params"]["progressToken"] == "4" for message in messages)
    assert [request for request, answer in sorted(answers.items()) if answer.get("isError")] == [8]
    first, second = (answers[request]["structuredContent"]["result"] for request in (3, 9))
    assert first == second
    takeover = answers[4]["structuredContent"]["result"]
    assert takeover["files"]["handoff"]["state"] == "ok"
    assert takeover["repository"]["newest_tag"] is None
    assert any("tag record" in warning for warning in takeover["warnings"])
    assert answers[5]["structuredContent"]["result"]["goals"]
    assert answers[6]["structuredContent"]["result"]["items"]
    assert answers[7]["structuredContent"]["result"][0]["account"] == "claude-a"


@pytest.mark.parametrize(("module", "step"), [(_paging._files, "write_bytes")])
def test_a_slow_disk_step_of_a_read_leaves_other_tools_answering(shared_repo: Path, monkeypatch: pytest.MonkeyPatch, module: ModuleType, step: str) -> None:
    reading, other_answered = threading.Event(), threading.Event()
    waited: list[bool] = []
    real = getattr(module, step)

    def slow(*args: Any, **kwargs: Any) -> Any:
        if step == "resolve_directory" and args[0] != shared_repo:
            return real(*args, **kwargs)
        reading.set()
        waited.append(other_answered.wait(10))
        return real(*args, **kwargs)

    monkeypatch.setattr(module, step, slow)
    # Enough accounts for a status answer of more than one page.
    write_settings(shared_repo.parent, [{"id": f"claude-{number}", "tool": "claude", "configDir": "~/.claude"} for number in range(30)])

    async def check() -> None:
        async with create_connected_server_and_client_session(build(shared_repo.parent)) as session, anyio.create_task_group() as tasks:
            tasks.start_soon(session.call_tool, "status", {"repo": str(shared_repo), "max_tokens": 1})
            assert await anyio.to_thread.run_sync(reading.wait, 30)
            assert (await session.call_tool("limits", {"accounts": []})).isError
            other_answered.set()

    anyio.run(check)
    assert waited
    assert all(waited)


def repo_with_slow_git(bench: Bench, tmp_path: Path) -> Path:
    repo = tmp_path / "repository"
    for name in ("configuration/project.json", "configuration/workflow.md", "scripts/index.md"):
        path = repo / ".legion" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
    write_executable(bench.path, "git", {"LEGION_FAKE_GIT_SLEEP": "3"})
    return repo


def test_a_cancelled_read_leaves_the_server_answering(connection: Connection, bench: Bench, tmp_path: Path) -> None:
    repo = repo_with_slow_git(bench, tmp_path)
    connection.send("tools/call", {"name": "goals", "arguments": {"action": "list", "repo": str(repo)}}, 3)
    pid = wait_pid(bench.logs / "grandchild.pid")
    connection.send("notifications/cancelled", {"requestId": 3})
    connection.send("tools/call", {"name": "limits", "arguments": {"accounts": ["copilot-a"]}}, 4)
    assert not connection.receive(4)["result"].get("isError", False)
    # The read is not stopped from outside; its program ends on its own.
    eventually(lambda: process_started_at(pid) is None, f"process {pid} to end")
    connection.eof()
    assert connection.process.wait(timeout=30) == 0


def test_abrupt_host_loss_ends_server_and_reconnects(bench: Bench, tmp_path: Path) -> None:
    repo = repo_with_slow_git(bench, tmp_path)
    marker = bench.logs / "server.pid"
    host = subprocess.Popen([sys.executable, str(Path(__file__).with_name("mcp_protocol_fake.py")), str(bench.home), str(marker), str(repo)], stdin=subprocess.PIPE)
    try:
        server_pid = wait_pid(marker)
        probe_pid = wait_pid(bench.logs / "grandchild.pid")
        host.kill()
        host.wait(timeout=5)
        # A read that already runs finishes first; then the server leaves.
        for pid in (probe_pid, server_pid):
            eventually(lambda pid=pid: process_started_at(pid) is None, f"process {pid} to end")
        reconnect = Connection(bench.home)
        try:
            reconnect.ready()
            assert reconnect.process.pid != server_pid
            reconnect.eof()
            assert reconnect.process.wait(timeout=5) == 0
        finally:
            reconnect.close()
    finally:
        if host.poll() is None:
            host.kill()
            host.wait(timeout=5)
        assert host.stdin is not None
        host.stdin.close()


@pytest.mark.parametrize("marker", [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_member_connection_is_harmless(bench: Bench, monkeypatch: pytest.MonkeyPatch, marker: tuple[str, str]) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(bench.home)) as session:
            assert {tool.name for tool in (await session.list_tools()).tools} == TOOLS
            monkeypatch.setenv(*marker)
            for tool in sorted(TOOLS | {"unknown"}):
                result = await session.call_tool(tool, {})
                assert result.isError, tool
                assert "Legion members do not use MCP tools" in str(result.content), tool
            result = await session.call_tool("goals", {"action": "list", "repo": str(bench.home)})
            assert result.isError
            assert "Legion members do not use MCP tools" in str(result.content)

    anyio.run(check)
    assert not list(bench.logs.iterdir())


@pytest.mark.parametrize("open_chat", [False, True])
def test_mcp_dispatch_delivers_attachments_and_repeats(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, open_chat: bool) -> None:
    source = tmp_path / "input file.bin"
    source.write_bytes(b"\x00\xff\x01")
    arguments = {"action": "start", "request": dispatch.arguments("with-input", attachments=[str(source)])}
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 2)
    updates: list[tuple[float, float | None, str | None]] = []
    expected = [(1, None, "Copying attachments..."), (2, None, "Still copying attachments...")]

    async def on_progress(progress: float, total: float | None, message: str | None) -> None:
        updates.append((progress, total, message))

    async def check() -> None:
        async with create_connected_server_and_client_session(build(dispatch.home)) as session:
            if open_chat:
                monkeypatch.delenv("LEGION_LAUNCH_ID")
                seed_guardian(dispatch.home, "guardian-a", "Review the work.")
                started = await session.call_tool("overseer", {"guardian": "guardian-a", "path": str(dispatch.repo), "max_tokens": 0})
                arguments["session"] = attached(started)
                current = await session.call_tool("context", {"session": arguments["session"], "path": str(dispatch.repo), "max_tokens": 0})
                assert not current.isError, current.content
            result = await session.call_tool("dispatch", arguments, meta={"threadId": SESSION}, progress_callback=on_progress)
            assert not result.isError, result.content
            assert result.structuredContent is not None
            receipt = result.structuredContent["result"]
            assert receipt["warning"] == "Warning: attachments exceed 2 bytes in total."
            assert updates == expected
            source.unlink()
            repeat = await session.call_tool("dispatch", arguments, meta={"threadId": SESSION}, progress_callback=on_progress)
            assert not repeat.isError, repeat.content
            assert repeat.structuredContent is not None
            assert repeat.structuredContent["result"]["skip"] is True
            for key in ("id", "report", "warning"):
                assert repeat.structuredContent["result"][key] == receipt[key]
            assert updates == expected

    with external_dispatch("slow-source", str(source)):
        anyio.run(check)
    assert dispatch.wait("with-input").returncode == 0
    records = dispatch.member_records()
    assert len(records) == 1
    assert records[0]["inbox_files"] == {source.name: ["00ff01", False]}


def test_mcp_dispatch_omitted_attachments_match_empty_list(dispatch: DispatchBench) -> None:
    with dispatch.connect() as connection:
        receipt = dispatch.start("no-input", connection=connection)
        repeat = dispatch.start("no-input", attachments=[], connection=connection)
    assert receipt["warning"] is None
    assert repeat["skip"] is True
    assert repeat["id"] == receipt["id"]
    assert repeat["report"] == receipt["report"]
    assert dispatch.wait("no-input").returncode == 0
    records = dispatch.member_records()
    assert len(records) == 1
    assert records[0]["inbox"] is None


def test_mcp_dispatch_attachment_refusal_hides_source(dispatch: DispatchBench, tmp_path: Path) -> None:
    source = tmp_path / "private-input.bin"
    result = dispatch.call("bad-input", attachments=[str(source)])
    assert result["isError"]
    assert "Attachment 1 must be a readable regular file" in result["content"][0]["text"]
    assert source.name not in str(result)
    assert not dispatch.snapshots()
    assert not (dispatch.temp / "starts").exists()


def test_mcp_dispatch_with_attachments_requires_overseer(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "input.txt"
    source.touch()
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(dispatch.home, guardian=""))

    async def check() -> None:
        async with create_connected_server_and_client_session(build(dispatch.home)) as session:
            result = await session.call_tool("dispatch", {"action": "start", "request": dispatch.arguments("not-overseer", attachments=[str(source)])})
            assert result.isError
            assert "no Guardian launch for" in str(result.content)

    anyio.run(check)
    assert not dispatch.snapshots()
    assert not (dispatch.temp / "starts").exists()


def test_open_chat_can_write_strategy_and_repository_notes(tmp_path: Path) -> None:
    repo, home = tmp_path / "repo", tmp_path
    repo.mkdir()
    write_scaffold(repo)
    seed(repo)

    def run_git(*args: str) -> str:
        result = run_command("git", ["-C", str(repo), *args])
        assert result.exit_code == 0, result.error
        return result.output

    run_git("init", "--quiet")
    run_git("config", "user.name", "Fixture Owner")
    run_git("config", "user.email", "fixture@example.invalid")
    run_git("add", "-A")
    run_git("commit", "--quiet", "-m", "Fixture")
    seed_guardian(home, "river", "Review the work.")
    head = run_git("rev-parse", "HEAD")
    write = {"action": "add", "item": {"title": "Idea", "origin": "owner", "reason": "Later"}, "intent": "Park the idea.", "tags": {}, "repo": str(repo)}

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            annotations = tools["goals_write"].annotations
            assert annotations is not None
            assert annotations.readOnlyHint is False
            goal = {
                "action": "add",
                "item": {"title": "A goal", "description": "Track the work.", "status": "active"},
                "target": {"kind": "goal"},
                "intent": "Start it.",
                "tags": {},
                "repo": str(repo),
            }
            refusal = await session.call_tool("goals_write", goal)
            assert refusal.isError
            assert any(part.type == "text" and "item.status: not accepted" in part.text for part in refusal.content)
            started = await session.call_tool("overseer", {"guardian": "river", "path": str(repo), "max_tokens": 0})
            call_id = attached(started)
            goal = {**goal, "item": {"title": "A goal", "description": "Track the work."}, "session": call_id}
            del goal["repo"]
            unread = await session.call_tool("goals_write", goal)
            assert unread.isError
            assert "<call ID>" in str(unread.content)
            assert call_id not in str(unread.content)
            assert not (await session.call_tool("context", {"session": call_id, "path": str(repo), "max_tokens": 0})).isError
            added = await session.call_tool("goals_write", goal)
            assert not added.isError, added.content
            note = await session.call_tool("context_write", {"session": call_id, "action": "add", "text": "Review every change."})
            assert not note.isError, note.content
            place = await session.call_tool("context", {"session": call_id, "path": str(repo), "max_tokens": 0})
            assert "Review every change." in str(place.content)
            result = await session.call_tool("backlog_write", {**write, "session": call_id})
            assert not result.isError, result.content
            assert result.structuredContent is not None
            assert result.structuredContent["item"]["status"] == "open"
            assert not (await session.call_tool("backlog", {"action": "list", "repo": str(repo)})).isError

    anyio.run(check)
    assert run_git("rev-parse", "HEAD") != head


def test_mcp_command_without_extra_says_run_install(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    original = builtins.__import__

    def missing(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "legion.mcp.server":
            raise ModuleNotFoundError("missing SDK", name="mcp")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    assert run(["mcp"]) == 1
    assert capsys.readouterr().err == "MCP dependencies are missing; run legion install.\n"


@pytest.mark.parametrize(("tool", "path", "target"), [("goals_write", "goals/order.json", {"kind": "goal"}), ("backlog_write", "backlog/order.json", {})])
def test_strategy_write_mcp_applies_tags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, path: str, target: dict[str, str]) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    order = [SIDE] if tool == "goals_write" else [ITEM_TWO, ITEM_ONE]
    request = {"action": "reorder", "target": {**target, "order": order}}
    failed, refusal = call(repo, tool, {**request, "tags": {path: "none"}})
    assert failed
    assert f"changed since you read it:\n{path} (you saw none)\nread fresh" in refusal
    old = goals_list(repo).tags if tool == "goals_write" else backlog_list(repo).tags
    failed, result = call(repo, tool, {**request, "tags": {path: old[path]}})
    assert not failed, result
    assert result["order"] == order


def test_bridge_continues_snapshot_in_another_process(paging_repo: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    command = [sys.executable, "-m", "legion.cli", "--home", str(home)]
    arguments = {"action": "list", "all": True, "max_tokens": 10_000}

    def read(*words: str, payload: dict[str, Any] | None = None) -> Any:
        output = subprocess.run([*command, *words], cwd=paging_repo, input=json.dumps(payload), capture_output=True, encoding="utf-8", timeout=60, check=False)
        assert output.returncode == 0, output.stdout or output.stderr
        return json.loads(output.stdout)["data"]

    expected = read("backlog", "list", "--all", "--json")
    first = read("mcp", "backlog", "--input", "-", payload=arguments)
    assert first["pages"] == 4
    state = paging_repo / ".legion/state"
    (state / f"backlog/{ITEM_ONE}.json").unlink()
    parts = [first["text"]]
    for number in range(2, first["pages"] + 1):
        page = read("mcp", "backlog", "--input", "-", payload={**arguments, "page": number, "tag": first["tag"]})
        assert page["page"] == number
        assert page["tag"] == first["tag"]
        parts.append(page["text"])
    rendered = json.dumps(expected, ensure_ascii=False, indent=2)
    assert "".join(parts) == rendered
    assert read("backlog", "list", "--all", "--json") != expected


def test_mcp_and_bridge_default_budgets(paging_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(paging_repo)
    pend(paging_repo)
    folder = tmp_path / "home"
    folder.mkdir()
    home = ["--home", str(folder)]
    assert run([*home, "backlog", "list", "--all", "--json"]) == 0
    expected = json.loads(capsys.readouterr().out)
    assert expected["data"]["interrupted"].startswith("an earlier write was interrupted")
    assert expected["data"]["tags"] == {}
    assert expected["data"]["problems"]
    assert len(json.dumps(expected["data"], ensure_ascii=False, indent=2)) > 40_000
    assert run([*home, "mcp", "backlog", "-p", "action", "list", "-p", "all", "true", "-p", "repo", str(paging_repo)]) == 0
    assert json.loads(capsys.readouterr().out) == expected
    assert not (folder / ".legion/temp/pages").exists()

    def native(request: int, **paging: object) -> Any:
        arguments = {"action": "list", "all": True, "repo": str(paging_repo), **paging}
        connection.send("tools/call", {"name": "backlog", "arguments": arguments}, request)
        result = connection.receive(request)["result"]
        assert not result["isError"], result
        value = json.loads(result["content"][0]["text"])
        assert result["structuredContent"] == {"result": value}
        return value

    connection = Connection(folder)
    try:
        connection.ready()
        first = native(3)
        assert first["page"] == 1
        assert first["pages"] > 1
        assert json.dumps(expected["data"], ensure_ascii=False, indent=2).startswith(first["text"])
        assert native(100, max_tokens=0) == native(101, max_tokens=100_000) == expected["data"]
    finally:
        connection.close()


@pytest.mark.parametrize("marker", [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_shell_bridge_in_a_member_environment_prints_one_answer_per_call(tmp_path: Path, marker: tuple[str, str]) -> None:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("LEGION_")} | dict([marker])
    base = [sys.executable, "-m", "legion.cli", "--home", str(tmp_path / "home"), "mcp"]
    message = "The Legion bridge refuses member sessions"
    for words in (["goals", "-p", "action", "list"], ["status", "--input", "-"]):
        done = subprocess.run([*base, *words], cwd=tmp_path, env=environment, input="invalid", capture_output=True, text=True, timeout=60, check=False)
        assert done.returncode == 1
        assert json.loads(done.stdout) == {"ok": False, "data": None, "warnings": [], "error": {"code": "refused", "message": message}}
    for words in ([], ["--help"], ["goals", "--help"]):
        done = subprocess.run([*base, *words], cwd=tmp_path, env=environment, input="", capture_output=True, text=True, timeout=60, check=False)
        assert (done.returncode, done.stdout, done.stderr.strip()) == (1, "", f"Error: {message}")
    assert not list(tmp_path.iterdir())
