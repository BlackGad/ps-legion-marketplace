import os
import time
from pathlib import Path

import anyio
import pytest
from launch_fakes import seed_guardian
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    launch_path,
)
from legion.core._launch_writer import publish_launch
from legion.hook._hook import mode_text
from legion.mcp.server import build
from legion.services.sessions._session_store import SessionStore
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult, TextContent

SILENT = "Legion's hooks did not run, so letters cannot wake this session"
IDENTIFIER = "a" * 32


def answer(result: CallToolResult) -> str:
    return "\n".join(item.text for item in result.content if isinstance(item, TextContent))


def open_session(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str, *, thread: str = "") -> None:
    seed_guardian(home, "river", "Review the work.")
    session = SessionStore(home).create_session("river", tool, "account-a", repo, thread=thread)
    publish_launch(
        home,
        GuardianLaunch(tool, "account-a", IDENTIFIER, guardian="river", repo=repo, channel="", session_id=session.id, conversation_id=session.conversations[0].id, thread=thread),
    )
    monkeypatch.setenv(LAUNCH_ID, IDENTIFIER)


def started_a_minute_ago(home: Path) -> None:
    past = time.time() - 60
    os.utime(launch_path(home, IDENTIFIER), (past, past))


def guardian_answers(home: Path) -> list[str]:
    async def exercise() -> list[str]:
        async with create_connected_server_and_client_session(build(home)) as client:
            return [
                answer(await client.call_tool("overseer")),
                answer(await client.call_tool("context")),
                answer(await client.call_tool("overseer", {"session": call_id(home), "title": "Named"})),
            ]

    return anyio.run(exercise)


def call_id(home: Path) -> str:
    from legion.core._launch_record import read_guardian_launch

    launch = read_guardian_launch(home, IDENTIFIER)
    assert launch is not None
    return launch.call_id


@pytest.mark.parametrize(
    ("tool", "thread", "approve"),
    [("codex", "", "with `/hooks` in Codex"), ("codex", "saved-thread", "with `/hooks` in Codex"), ("claude", "planned-thread", "in the tool")],
)
def test_a_session_whose_start_hook_never_reported_asks_the_agent_to_tell_the_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, thread: str, approve: str) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, tool, thread=thread)
    started_a_minute_ago(home)

    for text in guardian_answers(home):
        assert f"Tell the owner: {SILENT}; approve them {approve} and start the session again." in text


def test_a_session_that_has_only_just_started_is_not_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, "codex")

    assert all(SILENT not in text for text in guardian_answers(home))


@pytest.mark.parametrize(("thread", "source"), [("", "startup"), ("saved-thread", "resume")])
def test_a_session_whose_start_hook_reported_is_not_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, thread: str, source: str) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, "codex", thread=thread)
    event = {"hook_event_name": "SessionStart", "session_id": thread or "new-thread", "source": source}
    assert mode_text({"LEGION_HOME": str(home), LAUNCH_ID: IDENTIFIER}, event)
    started_a_minute_ago(home)

    assert all(SILENT not in text for text in guardian_answers(home))
