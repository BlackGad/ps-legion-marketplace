import asyncio
from pathlib import Path

import pytest
from legion.core._launch_record import LAUNCH_ID
from legion.mcp.server import build, call
from post_fixtures import caller, mailbox


def test_inbox_needs_running_service_without_starting_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)
    response = asyncio.run(call(tmp_path, "inbox", lambda _: {}))
    assert response.error is not None
    assert "service register" in response.error["message"]
    assert not (tmp_path / ".legion/service").exists()


def test_inbox_schema_has_no_sender(tmp_path: Path) -> None:
    tools = {item.name: item.inputSchema for item in asyncio.run(build(tmp_path).list_tools())}
    for name in ("inbox", "inbox_write"):
        assert "sender" not in tools[name]["properties"]
        assert "session" in tools[name]["properties"]
        assert tools[name]["additionalProperties"] is False
    assert set(tools["inbox_write"]["properties"]["action"]["enum"]) == {"send", "answer", "take", "done", "put_back"}


def test_invalid_letter_arguments_keep_values_out_of_the_error(tmp_path: Path) -> None:
    reply = asyncio.run(call(tmp_path, "inbox_write", lambda _: {"action": "send", "guardian": "keeper", "text": ["fixture private text"]}))
    assert reply.error is not None
    assert reply.error["code"] == "usage"
    assert "fixture private text" not in reply.error["message"]
