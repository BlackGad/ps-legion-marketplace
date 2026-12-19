import json
import os
from pathlib import Path
from typing import Any, BinaryIO

import anyio
import pytest
from cli_runner import run as cli
from filelock import FileLock
from mcp.shared.memory import create_connected_server_and_client_session
from test_bridge import (
    LAUNCH_ID,
    Script,
    bridge_words,
    fixture_bot_folder,
    own_launch,
    run,
    saved_messages,
    update,
)
from test_mcp_bridge import mcp_call

from legion.core._launch_record import context_path
from legion.mcp import server
from legion.services.channels import _bridge, _inbox, _telegram

bot_folder = fixture_bot_folder


@pytest.mark.usefixtures("bot_folder")
def test_listener_saves_owner_message_and_channel_reads_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    own_launch(tmp_path, tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    assert _bridge.run("main", tmp_path, LAUNCH_ID, post=Script([update(1)], KeyboardInterrupt()), home=tmp_path) == 0
    assert (tmp_path / ".legion/messages/main/new/00000000000000000001.json").is_file()
    code, response = mcp_call(capsys, "channel", home=tmp_path)
    assert code == 0
    assert response["data"] == {
        "channel": "main",
        "kind": "telegram",
        "receiver": "stopped",
        "messages": [{"id": "10", "from": "ann", "at": "1970-01-01T00:00:00+00:00", "text": "hello", "reply_to": None, "files": []}],
        "more": False,
    }


def test_listener_ignores_allowlisted_chat_that_is_not_the_target(tmp_path: Path, bot_folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (bot_folder / "access.json").write_text('{"allowFrom":["42","7"]}', encoding="utf-8")
    other = update(2, sender=7, text="dropped owner text")
    other["message"]["chat"]["id"] = 7
    script = Script([update(1), other], KeyboardInterrupt())
    assert run(tmp_path, script) == 0
    assert [message["id"] for message in saved_messages(tmp_path)] == ["10"]
    captured = capsys.readouterr()
    assert "dropped owner text" not in captured.out + captured.err


@pytest.mark.usefixtures("bot_folder")
def test_offset_advances_only_after_the_batch_is_saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write = _inbox.atomic_write_bytes
    attempts: list[str] = []

    def fail_once(path: Path, data: bytes, *, keep_mode: bool) -> None:
        attempts.append(path.stem)
        if len(attempts) == 3:
            raise OSError("fixture write failed")
        write(path, data, keep_mode=keep_mode)

    monkeypatch.setattr(_inbox, "atomic_write_bytes", fail_once)
    batch = [update(4), update(5)]
    script = Script([update(3)], batch, batch, KeyboardInterrupt())
    # Fail after saving part of the second batch, then redeliver that batch.
    assert run(tmp_path, script) == 0
    assert [call.get("offset") for call in script.calls] == [None, "4", "4", "6"]
    assert [int(stem) for stem in attempts] == [3, 4, 5, 5]
    assert [message["id"] for message in saved_messages(tmp_path)] == ["30", "40", "50"]


@pytest.mark.usefixtures("bot_folder")
def test_busy_folder_retries_at_the_next_poll(tmp_path: Path) -> None:
    folder = tmp_path / ".legion/messages/main"
    folder.mkdir(parents=True)
    lock = FileLock(folder / ".messages.lock")

    class Busy(Script):
        def __call__(self, token: str, method: str, fields: dict[str, str], files: list[tuple[str, BinaryIO]]) -> Any:
            if len(self.calls) == 1:
                lock.release()
                assert not saved_messages(tmp_path)
            return super().__call__(token, method, fields, files)

    script = Busy([update(1)], [update(1)], KeyboardInterrupt())
    with lock:
        assert run(tmp_path, script) == 0
    assert [call.get("offset") for call in script.calls] == [None, None, "2"]
    assert len(saved_messages(tmp_path)) == 1


@pytest.mark.usefixtures("bot_folder")
def test_listener_dedupes_a_redelivered_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    item = update(1)
    assert run(tmp_path, Script([item], [item], KeyboardInterrupt())) == 0
    assert len(saved_messages(tmp_path)) == 1
    assert mcp_call(capsys, "channel", home=tmp_path)[0] == 0
    assert run(tmp_path, Script([item], KeyboardInterrupt())) == 0
    assert not saved_messages(tmp_path)
    assert len(list((tmp_path / ".legion/messages/main/done").glob("*.json"))) == 1


@pytest.mark.usefixtures("bot_folder")
def test_channel_read_marks_only_returned_messages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    assert run(tmp_path, Script([update(1, text="x" * 2500), update(2)], KeyboardInterrupt())) == 0
    code, first = mcp_call(capsys, "channel", "-p", "max_tokens", "1", home=tmp_path)
    assert (code, first["data"]["more"], [message["id"] for message in first["data"]["messages"]]) == (0, True, ["10"])
    assert [message["id"] for message in saved_messages(tmp_path)] == ["20"]
    code, rest = mcp_call(capsys, "channel", home=tmp_path)
    assert (code, rest["data"]["more"], [message["id"] for message in rest["data"]["messages"]]) == (0, False, ["20"])


@pytest.mark.usefixtures("bot_folder")
def test_failed_pointer_keeps_message_pending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    thread = context_path(tmp_path, LAUNCH_ID) / "thread.json"
    thread.parent.mkdir(parents=True)
    thread.write_text('"fixture-thread"', encoding="utf-8")
    # A live launch has a thread, but the settings fixture has no account to run the pointer command.
    assert run(tmp_path, Script([update(1)], KeyboardInterrupt())) == 0
    assert "channel message saved; Codex nudge failed." in caplog.messages
    code, result = mcp_call(capsys, "channel", home=tmp_path)
    assert (code, result["data"]["messages"][0]["id"]) == (0, "10")


@pytest.mark.parametrize(("tool", "filename"), [("codex", "bridge.pid"), ("claude", "bot.pid")])
def test_channel_read_reports_receiver_state(tmp_path: Path, bot_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, filename: str) -> None:
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    assert run(tmp_path, Script([update(1)], KeyboardInterrupt())) == 0
    own_launch(tmp_path, tmp_path, tool=tool)
    (bot_folder / filename).write_text(str(os.getpid()), encoding="utf-8")
    code, result = mcp_call(capsys, "channel", home=tmp_path)
    assert (code, result["data"]["receiver"]) == (0, "running")
    assert [message["id"] for message in result["data"]["messages"]] == (["10"] if tool == "codex" else [])
    if tool == "claude":
        assert len(saved_messages(tmp_path)) == 1
        assert result["data"]["more"] is False
    (bot_folder / filename).unlink()
    assert mcp_call(capsys, "channel", home=tmp_path)[1]["data"]["receiver"] == "stopped"


@pytest.mark.usefixtures("bot_folder")
def test_owner_messages_never_reach_the_inbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    assert run(tmp_path, Script([update(1)], KeyboardInterrupt())) == 0
    assert not (tmp_path / ".legion/inbox").exists()
    code, result = mcp_call(capsys, "inbox", home=tmp_path)
    assert (code, result["data"]) == (0, {"messages": [], "more": False})


@pytest.mark.usefixtures("bot_folder")
def test_channel_message_id_can_be_used_for_reply_and_reaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    item = update(1)
    item["message"]["reply_to_message"] = {"message_id": 8}
    assert run(tmp_path, Script([item], KeyboardInterrupt())) == 0
    code, result = mcp_call(capsys, "channel", home=tmp_path)
    [message] = result["data"]["messages"]
    assert (code, message["id"], message["reply_to"]) == (0, "10", "8")
    calls: dict[str, dict[str, str]] = {}

    def post(_token: str, method: str, fields: dict[str, str], _files: list[tuple[str, BinaryIO]], **_kwargs: object) -> Any:
        calls[method] = fields
        return {"message_id": 11, "chat": {"id": 42, "type": "private"}} if method == "sendMessage" else True

    monkeypatch.setattr(_telegram, "call_bot", post)
    assert mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "reply", "-p", "reply_to", message["id"], home=tmp_path)[0] == 0
    assert mcp_call(capsys, "channel_write", "-p", "action", "react", "-p", "message", message["id"], "-p", "emoji", "👍", home=tmp_path)[0] == 0
    assert json.loads(calls["sendMessage"]["reply_parameters"]) == {"message_id": 10}
    assert calls["setMessageReaction"]["message_id"] == "10"


@pytest.mark.parametrize(("key", "value"), [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_members_cannot_reach_channel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], key: str, value: str) -> None:
    own_launch(tmp_path, tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    monkeypatch.setenv(key, value)
    assert cli(bridge_words(tmp_path, tmp_path)) == 1
    assert "Legion members cannot run legion commands" in capsys.readouterr().err
    code, result = mcp_call(capsys, "channel", home=tmp_path)
    assert code == 1
    assert result["error"]["code"] == "refused"

    async def check_mcp() -> None:
        async with create_connected_server_and_client_session(server.build(tmp_path)) as session:
            answer = await session.call_tool("channel")
            assert answer.isError
            assert "Legion members do not use MCP tools" in str(answer.content)

    anyio.run(check_mcp)
