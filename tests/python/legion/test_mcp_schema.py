import json
from pathlib import Path

import anyio
import pytest
from click.testing import CliRunner
from cli_runner import run
from launch_fakes import register_launch
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from legion.cli import main
from legion.core._home import settings_path
from legion.mcp.server import build
from legion.services.dispatch import Receipt, Request

pytest_plugins = ["status_parity"]


def test_dispatch_lists_optional_attachments(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            dispatch = next(tool for tool in (await session.list_tools()).tools if tool.name == "dispatch")
            schema = dispatch.inputSchema
            print(json.dumps(schema, indent=2, sort_keys=True))
            assert set(schema["properties"]) == {"request"}
            assert schema["required"] == ["request"]
            assert schema["properties"]["request"]["$ref"] == "#/$defs/Request"
            request = schema["$defs"]["Request"]
            attachments = request["properties"]["attachments"]
            assert attachments["type"] == "array"
            assert attachments["items"]["type"] == "string"
            assert attachments["items"]["format"] == "path"
            assert attachments["default"] == []
            assert "attachments" not in request["required"]
            assert request == Request.model_json_schema()

    anyio.run(check)


def test_dispatch_schema_exposes_optional_task_key(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            dispatch = next(tool for tool in (await session.list_tools()).tools if tool.name == "dispatch")
            request = dispatch.inputSchema["$defs"]["Request"]
            assert "task_key" not in request["required"]
            key = request["properties"]["task_key"]
            assert key["default"] is None
            assert any(option.get("type") == "string" and "pattern" in option for option in key["anyOf"])

    anyio.run(check)


def test_dispatch_accepts_request_object(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[Request] = []

    def record(_home: Path, request: Request, **_kwargs: object) -> Receipt:
        requests.append(request)
        return Receipt(
            id=request.id,
            state="starting",
            runner_pid=None,
            account=request.account,
            tool="claude",
            model=request.model,
            report=str(request.report),
            fallback="",
            stdout="",
            log="",
            guest_check_pending=False,
            skip=False,
        )

    monkeypatch.setattr("legion.mcp.server.start", record)
    attachment = tmp_path / "input.txt"
    arguments = {
        "id": "fixture",
        "account": "claude-a",
        "mode": "build",
        "brief": str(tmp_path / "brief.md"),
        "report": str(tmp_path / "report.md"),
        "repo": str(tmp_path),
        "worktree": str(tmp_path),
        "intent": "Verify dispatch accepts a request object.",
    }

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            assert not (await session.call_tool("dispatch", {"request": arguments})).isError
            assert not (await session.call_tool("dispatch", {"request": {**arguments, "attachments": [str(attachment)]}})).isError
            assert (await session.call_tool("dispatch", {"request": {**arguments, "attachments": json.dumps([str(attachment)])}})).isError
            assert (await session.call_tool("dispatch", arguments)).isError

    anyio.run(check)
    assert requests == [Request.model_validate(arguments), Request.model_validate({**arguments, "attachments": [str(attachment)]})]


def test_status_advertises_both_views_and_the_context_read_first(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            status = tools["status"]
            assert status.description is not None
            for phrase in ("overview", "takeover", "reading all of `context`", "once per takeover", "after context compaction", "Guardian launch"):
                assert phrase in status.description
            assert "takeover_brief" not in tools

    anyio.run(check)


@pytest.mark.integration
def test_status_views_and_takeover_receipt(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    settings_path(home).unlink()  # This check needs no accounts or live probes.
    command = ["--home", str(home), "mcp", "status"]
    takeover = [*command, "-p", "view", "takeover", "-p", "repo", str(repo)]

    assert run(command) == 0
    overview = json.loads(capsys.readouterr().out)
    assert run([*command, "-p", "view", "overview"]) == 0
    assert json.loads(capsys.readouterr().out) == overview
    assert "repository" in overview["data"]

    assert run([*command, "-p", "view", "unknown"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
    for tool in ("takeover_brief", "takeover-brief"):
        assert run([*command[:-1], tool]) == 2
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
    assert CliRunner().invoke(main, ["takeover-brief", "--json"]).exit_code == 2

    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, "codex", "codex-a", repo=repo))
    assert run(takeover) == 0
    brief = json.loads(capsys.readouterr().out)["data"]
    assert brief["launch"]["account"] == "codex-a"
    assert brief["warnings"] == []


def test_activity_tool_schema_is_the_published_activity_log(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            activity = next(tool for tool in (await session.list_tools()).tools if tool.name == "activity")
            assert activity.inputSchema["required"] == ["since"]
            assert set(activity.inputSchema["properties"]) == {"since", "repo"}
            assert activity.outputSchema is not None
            assert set(activity.outputSchema["properties"]) == {"entries", "interrupted"}

    anyio.run(check)


def test_write_schema_requires_tags(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            for name in ("goals_write", "backlog_write"):
                schema = tools[name].inputSchema
                assert "tags" in schema["required"]
                tags = schema["properties"]["tags"]
                assert "default" not in tags
                assert "anyOf" not in tags
                assert tags["type"] == "object"
                assert tags["additionalProperties"] == {"type": "string"}

    anyio.run(check)


def test_context_read_takes_no_write_fields(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            read, write = tools["context"], tools["context_write"]
            assert "remember" not in tools
            assert set(read.inputSchema["properties"]) == {"page", "tag", "max_tokens"}
            assert set(write.inputSchema["properties"]) == {"action", "text", "repo", "scope", "override"}
            assert set(write.inputSchema["required"]) == {"action", "text"}
            assert read.annotations is not None
            assert read.annotations.readOnlyHint is True
            assert write.annotations is not None
            assert not write.annotations.readOnlyHint
            for tool in (read, write):
                assert not ({"anyOf", "oneOf", "allOf"} & tool.inputSchema.keys())
            result = await session.call_tool("context", {"text": "write this"})
            assert result.isError
            assert any(isinstance(part, TextContent) and "Input validation error" in part.text for part in result.content)

    anyio.run(check)
