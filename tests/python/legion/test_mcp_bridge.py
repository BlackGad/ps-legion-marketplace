import io
import json
from pathlib import Path
from typing import Any, Literal

import anyio
import pytest
from cli_runner import run
from mcp.server.fastmcp import Context, FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from strategy_fixtures import ITEM_ONE, history, seed
from test_limits import (
    ACCOUNTS,
    Bench,
    copilot_quota,
    copilot_replies,
    write_settings,
)
from test_strategy_writes import make_repo

from legion.mcp import server
from legion.mcp.server import MEMBER_TOOLS, build


@pytest.fixture(autouse=True)
def owner_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LEGION_ROLE", "LEGION_TASK", "LEGION_LAUNCH_ID", "LEGION_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def echo(monkeypatch: pytest.MonkeyPatch) -> None:
    # Add tools that report back what they received and one that reports progress.

    def with_echo(home: Path | None) -> FastMCP:
        mcp = build(home)

        @mcp.tool()
        async def echo(count: int, flag: bool, mode: Literal["fast", "slow"], payload: dict[str, object], names: list[str], ratio: float = 1.0) -> dict[str, object]:
            return {"count": count, "flag": flag, "mode": mode, "payload": payload, "names": names, "ratio": ratio}

        @mcp.tool()
        async def working(ctx: Context) -> str:
            await ctx.report_progress(1, message="copying")
            return "done"

        return mcp

    monkeypatch.setattr(server, "build", with_echo)


def answer(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    # Exactly one JSON object on standard output.
    value = json.loads(capsys.readouterr().out)
    assert set(value) == {"ok", "data", "warnings", "error"}
    return value


def mcp_call(capsys: pytest.CaptureFixture[str], *words: str, home: Path | None = None) -> tuple[int, dict[str, Any]]:
    code = run([*(["--home", str(home)] if home is not None else []), "mcp", *words])
    return code, answer(capsys)


BASE = ["-p", "count", "1", "-p", "flag", "true", "-p", "mode", "fast", "-p", "payload", "{}", "-p", "names", "[]"]


@pytest.mark.usefixtures("echo")
def test_typing_follows_the_input_schema(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, result = mcp_call(
        capsys,
        *("echo", "-p", "count", "42", "-p", "flag", "false", "-p", "mode", "slow", "-p", "ratio", "0.5"),
        *("-p", "payload", '{"a": [1, 2]}', "-p", "names", '["x"]'),
        home=tmp_path,
    )
    assert code == 0
    assert result["data"] == {"count": 42, "flag": False, "mode": "slow", "payload": {"a": [1, 2]}, "names": ["x"], "ratio": 0.5}
    assert result["error"] is None
    assert result["warnings"] == []


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize(
    ("words", "payload", "names"),
    [
        (["-p", "names[0]", "a", "-p", "names[1]", "b"], {}, ["a", "b"]),
        (["-p", "$.names[0]", "a"], {}, ["a"]),
        (["-p", "$['names'][0]", "a"], {}, ["a"]),
        (["-p", "payload.count", "3"], {"count": "3"}, []),
        (["-p", "payload.inner.deep", "x"], {"inner": {"deep": "x"}}, []),
        (["-p", "payload.items[0].id", "7", "-p", "payload.items[0].name", "n"], {"items": [{"id": "7", "name": "n"}]}, []),
        (["-p", "payload['goals/x.json']", "tag"], {"goals/x.json": "tag"}, []),
        (["-p", "payload['a.b c']", "1", "-p", "payload.other-key", "2"], {"a.b c": "1", "other-key": "2"}, []),
    ],
)
def test_path_forms_and_untyped_values_stay_text(capsys: pytest.CaptureFixture[str], tmp_path: Path, words: list[str], payload: dict[str, Any], names: list[str]) -> None:
    base = ["-p", "count", "1", "-p", "flag", "true", "-p", "mode", "fast"]
    if not any(word.startswith(("payload", "$['payload")) for word in words):
        base += ["-p", "payload", "{}"]
    if not any("names" in word for word in words):
        base += ["-p", "names", "[]"]
    code, result = mcp_call(capsys, "echo", *base, *words, home=tmp_path)
    assert code == 0, result
    assert result["data"]["payload"] == payload
    assert result["data"]["names"] == names


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize(
    "path",
    ["", "$", "$.", "a..b", "..a", "a.*", "*", "a[*]", "a[?(@.x)]", "a[1:2]", "a[-1]", "a[x]", "$a", "a.", "a b", "a['x'", '$["x"]', "a[1.5]", "1a"],
)
def test_unsupported_paths_are_usage_errors(capsys: pytest.CaptureFixture[str], tmp_path: Path, path: str) -> None:
    code, result = mcp_call(capsys, "echo", "-p", path, "1", home=tmp_path)
    assert code == 2
    assert result["ok"] is False
    assert result["data"] is None
    assert result["error"]["code"] == "usage"


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize(
    "words",
    [
        ["-p", "count", "many"],
        ["-p", "ratio", "half"],
        ["-p", "flag", "yes"],
        ["-p", "payload", "[1]"],
        ["-p", "names", '{"a": 1}'],
        ["-p", "names", "not json"],
        ["-p", "count", "1", "-p", "count", "2"],
        ["-p", "names[1]", "b"],
        ["-p", "names[0]", "a", "-p", "names.x", "b"],
        ["-p", "names", "[]", "-p", "names[0]", "a"],
        ["-p", "payload.a", "1", "-p", "payload", "{}"],
    ],
)
def test_values_that_do_not_fit_are_usage_errors(capsys: pytest.CaptureFixture[str], tmp_path: Path, words: list[str]) -> None:
    code, result = mcp_call(capsys, "echo", *words, home=tmp_path)
    assert code == 2
    assert result["error"]["code"] == "usage"


@pytest.mark.usefixtures("echo")
def test_the_schema_check_runs_before_the_tool(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, result = mcp_call(capsys, "echo", "-p", "count", "1", "-p", "mode", "medium", home=tmp_path)
    assert code == 2
    assert result["error"]["code"] == "usage"
    assert "Input validation error" in result["error"]["message"]


@pytest.mark.usefixtures("echo")
def test_input_from_a_file_and_standard_input(capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    arguments = {"count": 3, "flag": True, "mode": "fast", "payload": {"n": 1}, "names": ["z"]}
    file = tmp_path / "args.json"
    file.write_text(json.dumps(arguments), encoding="utf-8")
    code, result = mcp_call(capsys, "echo", "--input", str(file), home=tmp_path)
    assert code == 0
    assert result["data"] == {**arguments, "ratio": 1.0}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(arguments)))
    code, from_input = mcp_call(capsys, "echo", "--input", "-", home=tmp_path)
    assert code == 0
    assert from_input["data"] == result["data"]


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize("content", ["not json", "[1, 2]", '"text"', "", '{"count": '])
def test_input_must_be_one_json_object(capsys: pytest.CaptureFixture[str], tmp_path: Path, content: str) -> None:
    file = tmp_path / "args.json"
    file.write_text(content, encoding="utf-8")
    code, result = mcp_call(capsys, "echo", "--input", str(file), home=tmp_path)
    assert code == 2
    assert result["error"]["code"] == "usage"


@pytest.mark.usefixtures("echo")
def test_input_cannot_mix_with_assignments_or_be_missing(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    file = tmp_path / "args.json"
    file.write_text("{}", encoding="utf-8")
    code, result = mcp_call(capsys, "echo", "--input", str(file), "-p", "count", "1", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")
    code, result = mcp_call(capsys, "echo", "--input", str(tmp_path / "missing.json"), home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")


def test_unknown_tool_and_arguments_without_a_tool_are_usage_errors(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, result = mcp_call(capsys, "nothing", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")
    assert "unknown tool 'nothing'" in result["error"]["message"]
    code, result = mcp_call(capsys, "-p", "action", "list", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")
    code, result = mcp_call(capsys, "nothing", "--help", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")


@pytest.mark.usefixtures("echo")
def test_progress_goes_to_standard_error(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert run(["--home", str(tmp_path), "mcp", "working"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["data"] == "done"
    assert captured.err == "copying\n"


def test_help_lists_every_tool_and_the_member_list_is_a_subset(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    async def listed() -> dict[str, str]:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            return {tool.name: tool.description or "" for tool in (await session.list_tools()).tools}

    tools = anyio.run(listed)
    assert run(["--home", str(tmp_path), "mcp", "--help"]) == 0
    overview = capsys.readouterr().out
    assert set(MEMBER_TOOLS) <= set(tools)
    for name, description in tools.items():
        assert f"\n  {name}  " in overview
        assert run(["--home", str(tmp_path), "mcp", name, "--help"]) == 0
        text = capsys.readouterr().out
        assert text.startswith(f"{name}\n\n{description}\n\nInput schema:\n")
        with pytest.raises(ValueError, match="Expecting value"):
            json.loads(text)
        assert json.loads(text.split("Input schema:\n", 1)[1]) == next(tool.inputSchema for tool in anyio.run(_schemas, tmp_path) if tool.name == name)


async def _schemas(home: Path) -> list[Any]:
    async with create_connected_server_and_client_session(build(home)) as session:
        return (await session.list_tools()).tools


def test_limits_equals_mcp_and_is_a_fresh_array(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    bench = Bench(tmp_path, monkeypatch)
    write_settings(bench.home, ACCOUNTS)
    quota = copilot_quota("premium_interactions", budgetMetadata={"entitlement": 300, "remainingPercentage": 80, "overage": 9, "overageLimit": 60, "overageAllowedWhenExhausted": True})
    bench.metadata("copilot", copilot_replies([quota]))

    async def over_mcp() -> Any:
        async with create_connected_server_and_client_session(build(bench.home)) as session:
            result = await session.call_tool("limits", {"accounts": ["copilot-a", "claude-a"]})
            assert not result.isError
            assert result.structuredContent is not None
            return result.structuredContent["result"]

    reports = anyio.run(over_mcp)
    code, result = mcp_call(capsys, "limits", "-p", "accounts[0]", "copilot-a", "-p", "accounts[1]", "claude-a", home=bench.home)
    assert code == 0
    assert isinstance(result["data"], list)
    assert result["data"][0]["observed_at"] > reports[0]["observed_at"]
    assert result["data"] == [reports[0] | {"observed_at": result["data"][0]["observed_at"]}, reports[1]]
    assert [account["rows"][0]["left"] for account in result["data"]] == ["80%", "unknown"]


@pytest.mark.parametrize(
    ("tool", "service", "text"),
    [("progress", "dispatch_progress", "skipped 3 bytes\nmember output"), ("dispatch_close", "close_dispatch", "closed: dispatch run-1")],
)
def test_string_results_are_the_unwrapped_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, service: str, text: str) -> None:
    monkeypatch.setattr(server, service, lambda _home, _id: text)
    code, result = mcp_call(capsys, tool, "-p", "id", "run-1", home=tmp_path)
    assert code == 0
    assert result == {"ok": True, "data": text, "warnings": [], "error": None}


def test_strategy_read_equals_the_cli_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    history(seed(repo))
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "backlog", "show", ITEM_ONE, "--json"]) == 0
    expected = answer(capsys)
    code, result = mcp_call(capsys, "backlog", "-p", "action", "show", "-p", "id", ITEM_ONE, home=home)
    assert code == 0
    assert result == expected
    code, result = mcp_call(capsys, "goals", "-p", "action", "list", "-p", "all", "true", home=home)
    assert code == 0
    assert result["data"]["goals"]


def test_a_tool_failure_keeps_its_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    code, result = mcp_call(capsys, "goals", "-p", "action", "show", home=tmp_path)
    assert code == 1
    assert result["error"] == {"code": "failed", "message": result["error"]["message"]}
    assert "id is required for show" in result["error"]["message"]


def test_a_write_without_a_launch_fails_with_the_guardian_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    monkeypatch.delenv("LEGION_LAUNCH_ID")
    arguments = {"action": "add", "item": {"title": "Idea", "origin": "owner", "reason": "Later"}, "intent": "Park it.", "tags": {}, "repo": str(repo)}
    code, result = mcp_call(capsys, "backlog_write", "--input", _write_json(tmp_path, arguments), home=tmp_path)
    assert code == 1
    assert result["error"]["code"] == "failed"
    assert "no Guardian launch" in result["error"]["message"]


def _write_json(folder: Path, value: object) -> str:
    file = folder / "write.json"
    file.write_text(json.dumps(value), encoding="utf-8")
    return str(file)


def test_a_write_with_a_launch_changes_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    words = ["-p", "action", "add", "-p", "intent", "Park the idea.", "-p", "item", '{"title": "Idea", "origin": "owner", "reason": "Later"}', "-p", "tags", "{}", "-p", "repo", str(repo)]
    code, result = mcp_call(capsys, "backlog_write", *words, home=tmp_path)
    assert code == 0, result
    assert result["data"]["item"]["title"] == "Idea"


@pytest.mark.parametrize("marker", [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_members_read_goals_and_backlog_and_nothing_else(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], marker: tuple[str, str]) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(*marker)
    for tool in MEMBER_TOOLS:
        code, result = mcp_call(capsys, tool, "-p", "action", "list", home=tmp_path)
        assert (code, result["ok"]) == (0, True)
    for words in (["status"], ["limits", "-p", "accounts[0]", "x"], ["goals_write", "--input", "-"], ["nothing"]):
        code, result = mcp_call(capsys, *words, home=tmp_path)
        assert code == 1
        assert result["error"] == {"code": "refused", "message": "Legion members can only read goals and backlog"}
    assert run(["--home", str(tmp_path), "mcp", "status", "--help"]) == 0
    assert capsys.readouterr().out.startswith("status\n")
