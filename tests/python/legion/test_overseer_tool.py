import json
from pathlib import Path

import anyio
import pytest
from launch_fakes import seed_guardian
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult, TextContent

from legion.core._guardian_store import guardian_notes
from legion.core._home import repo_key
from legion.core._launch_record import launch_path, publish_launch, read_guardian_launch
from legion.core._session_rename import rename_session
from legion.core._session_store import create_session, read_session, sessions_folder
from legion.core._stop_event import registered
from legion.hook._hook import mode_text
from legion.mcp.server import build


def answer(result: CallToolResult) -> str:
    return "\n".join(item.text for item in result.content if isinstance(item, TextContent))


def test_overseer_attaches_and_renames_only_its_live_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    folder = tmp_path / "work"
    folder.mkdir()
    seed_guardian(home, "river", "Review the work.")
    seed_guardian(home, "stone", "Run the checks.")
    own = create_session(home, "river", "codex", "account-a", folder)
    other = create_session(home, "stone", "codex", "account-a", folder)
    current, old, peer = ("a" * 32, "b" * 32, "c" * 32)
    for identifier, session in ((current, own), (old, own), (peer, other)):
        publish_launch(launch_path(home, identifier), session.tool, session.account, guardian=session.guardian, repo=folder, channel="", session_id=session.id)

    async def exercise() -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            outside = await client.call_tool("overseer")
            assert not outside.isError
            assert own.id in answer(outside)
            assert other.id in answer(outside)
            assert "river" in answer(outside)
            assert "developer" in answer(outside)
            assert "Run `legion`" in answer(outside)

            monkeypatch.setenv("LEGION_LAUNCH_ID", current)
            attached = await client.call_tool("overseer")
            assert not attached.isError
            start = answer(attached).splitlines()[0]
            call_id = start.split("`")[1]
            assert call_id.startswith(f"{own.id}-")
            assert "Review the work." in answer(attached)
            assert attached.structuredContent is None
            assert call_id in mode_text({"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": current})
            assert call_id not in answer(outside)
            assert call_id not in launch_path(home, current).read_text(encoding="utf-8")
            assert call_id not in answer(await client.call_tool("context"))
            assert (sessions_folder(home) / own.id / "reads.json").is_file()

            same = await client.call_tool("overseer", {"session": call_id})
            assert not same.isError
            assert call_id in answer(same)
            for identifier in (old, peer):
                foreign = read_guardian_launch(home, identifier)
                assert foreign is not None
                denied = await client.call_tool("overseer", {"session": foreign.call_id})
                assert denied.isError
                assert foreign.call_id not in answer(denied)

            monkeypatch.setenv("LEGION_LAUNCH_ID", old)
            assert (await client.call_tool("overseer")).isError
            monkeypatch.setenv("LEGION_LAUNCH_ID", current)
            invalid = await client.call_tool("overseer", {"session": [call_id]})
            assert invalid.isError
            assert call_id not in answer(invalid)
            rejected_title = await client.call_tool("overseer", {"session": call_id, "title": f"Notes for {call_id}"})
            assert rejected_title.isError
            assert call_id not in answer(rejected_title)
            renamed = await client.call_tool("overseer", {"session": call_id, "title": "Review"})
            assert not renamed.isError
            assert "Review" in answer(renamed)
            assert read_session(home, own.id).title == "Review"
            assert read_session(home, other.id).title is None
            rename_session(home, own.id, "Owner’s title")
            protected = await client.call_tool("overseer", {"session": call_id, "title": "Another title"})
            assert protected.isError
            assert "owner" in answer(protected)
            assert read_session(home, own.id).title == "Owner’s title"

            monkeypatch.delenv("LEGION_LAUNCH_ID")
            for requested in (own.id, call_id):
                denied = await client.call_tool("overseer", {"session": requested})
                assert denied.isError
                assert call_id not in answer(denied)

            monkeypatch.setenv("LEGION_TASK", "brief.md")
            denied = await client.call_tool("overseer", {"session": [call_id]})
            assert denied.isError
            assert answer(denied) == "Legion members do not use MCP tools"

    with registered(home, account=(own.tool, own.account), launch_id=current, guardian=own.guardian, repo=repo_key(folder), session_id=own.id):
        anyio.run(exercise)


def test_overseer_pages_finish_through_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    seed_guardian(home, "river", "Review the work.")
    own = create_session(home, "river", "claude", "account-a", tmp_path)
    identifier = "d" * 32
    publish_launch(launch_path(home, identifier), own.tool, own.account, guardian=own.guardian, repo=tmp_path, channel="", session_id=own.id)
    monkeypatch.setenv("LEGION_LAUNCH_ID", identifier)
    guardian_notes(home, "river").write_text("Owner note.\n" * 4300, encoding="utf-8")
    reads = sessions_folder(home) / own.id / "reads.json"

    async def exercise() -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            first = await client.call_tool("overseer", {"max_tokens": 8000})
            assert not first.isError
            assert not reads.exists()
            text = answer(first)
            call_id = text.splitlines()[0].split("`")[1]
            page = json.loads(text.split("`context(", 1)[1].split(")`", 1)[0])
            assert page["page"] == 2
            while page:
                result = await client.call_tool("context", page)
                assert not result.isError
                assert call_id not in answer(result)
                data = result.structuredContent
                assert data is not None
                next_page = data["result"]["next"]
                if next_page:
                    assert not reads.exists()
                    page["page"] += 1
                else:
                    assert "Legion context is " in answer(result)
                    break
            assert "" in json.loads(reads.read_bytes())["texts"]

    with registered(home, account=(own.tool, own.account), launch_id=identifier, guardian=own.guardian, repo=repo_key(tmp_path), session_id=own.id):
        anyio.run(exercise)
