import os
import time
from dataclasses import replace
from pathlib import Path

import anyio
import pytest
from launch_fakes import seed_guardian
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    launch_path,
    read_guardian_launch,
)
from legion.core._launch_writer import publish_launch
from legion.hook._hook import mode_text
from legion.mcp.server import build
from legion.services.sessions._session_store import SessionStore
from legion.services.sessions._silent_hooks import silent_hook_warning
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult, TextContent

SILENT = "Legion's start hook has not checked in"
WAKE = ", so letters may not wake this session"
CODEX_APPROVE = " Approve Legion's hooks with `/hooks` in Codex and start the session again."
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
    launch = read_guardian_launch(home, IDENTIFIER)
    assert launch is not None
    return launch.call_id


@pytest.mark.parametrize(
    ("tool", "thread", "sentence"),
    [
        ("codex", "", f"{SILENT}{WAKE}.{CODEX_APPROVE}"),
        ("codex", "saved-thread", f"{SILENT}{WAKE}.{CODEX_APPROVE}"),
        ("claude", "planned-thread", f"{SILENT}{WAKE}."),
        ("copilot", "", f"{SILENT}{WAKE}."),
    ],
)
def test_a_session_whose_start_hook_has_not_checked_in_asks_the_agent_to_tell_the_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, thread: str, sentence: str) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, tool, thread=thread)
    started_a_minute_ago(home)

    for text in guardian_answers(home):
        [line] = [line for line in text.splitlines() if SILENT in line]
        assert line == f"Tell the owner: {sentence}"


def test_a_session_that_has_only_just_started_is_not_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, "codex")

    assert all(SILENT not in text for text in guardian_answers(home))


@pytest.mark.parametrize(
    ("tool", "thread", "event"),
    [
        ("codex", "", {"hook_event_name": "SessionStart", "session_id": "new-thread", "source": "startup"}),
        ("codex", "saved-thread", {"hook_event_name": "SessionStart", "session_id": "saved-thread", "source": "resume"}),
        ("claude", "planned-thread", {"hook_event_name": "SessionStart", "session_id": "planned-thread", "source": "startup"}),
        ("copilot", "", {"sessionId": "new-thread", "source": "new"}),
    ],
)
def test_a_session_whose_start_hook_reported_is_not_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, thread: str, event: dict[str, str]) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, tool, thread=thread)
    assert mode_text({"LEGION_HOME": str(home), LAUNCH_ID: IDENTIFIER}, event)
    started_a_minute_ago(home)

    assert all(SILENT not in text for text in guardian_answers(home))


def test_a_start_without_thread_evidence_still_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, "codex")
    assert mode_text({"LEGION_HOME": str(home), LAUNCH_ID: IDENTIFIER}, {"hook_event_name": "SessionStart"})
    started_a_minute_ago(home)

    assert all(SILENT in text for text in guardian_answers(home))


def test_an_open_chat_has_no_start_hook_to_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    open_session(home, tmp_path, monkeypatch, "codex")
    started_a_minute_ago(home)
    launch = read_guardian_launch(home, IDENTIFIER)
    assert launch is not None

    assert silent_hook_warning(home, replace(launch, open_chat=True)) is None
