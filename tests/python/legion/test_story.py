# What a Guardian window does right now, and the story it may tell on the dashboard.
import asyncio
import io
import os
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from dashboard_home import DashboardHome
from legion.console._box_grid import BoxGrid
from legion.console._renderer import Renderer
from legion.core._home import settings_path
from legion.core._launch_record import LAUNCH_ID, GuardianLaunch, read_guardian_launch
from legion.core._launch_writer import publish_launch
from legion.hook._hook import main, mode_text
from legion.hook._turn_end import turn_end
from legion.mcp.server import build
from legion.reports._dashboard_view import dashboard_book
from legion.reports._dashboard_work import browser_work
from legion.services.context._context import overseer_pack
from legion.services.dashboard._models import Dashboard
from legion.services.dashboard._reader import DashboardReader
from mcp.shared.memory import create_connected_server_and_client_session

STORY = "We are making Legion easier to follow.\nThat part is being tested."


@pytest.fixture
def place(tmp_path: Path) -> DashboardHome:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    return home


def turn_on(home: Path, on: bool = True) -> None:
    settings_path(home).parent.mkdir(parents=True, exist_ok=True)
    settings_path(home).write_text(f'{{"schemaVersion": 1, "agents": [], "guardian_story": {str(on).lower()}}}', encoding="utf-8")


# The launcher registry holds one window for each process, so a second window needs another live one.
def window(place: DashboardHome, title: str = "Requests", pid: int | None = None) -> GuardianLaunch:
    launch = place.launch("river", title, place.root, pid=pid)
    launch = replace(launch, thread=f"thread-{title}")
    publish_launch(place.home, launch)
    return launch


def stored(place: DashboardHome, launch: GuardianLaunch) -> GuardianLaunch:
    found = read_guardian_launch(place.home, launch.launch_id)
    assert found is not None
    return found


def environment(place: DashboardHome, launch: GuardianLaunch) -> dict[str, str]:
    return {LAUNCH_ID: launch.launch_id, "LEGION_HOME": str(place.home)}


def prompt(monkeypatch: pytest.MonkeyPatch, place: DashboardHome, launch: GuardianLaunch, mode: str = "turn-start", **event: str) -> None:
    for name, value in environment(place, launch).items():
        monkeypatch.setenv(name, value)
    body = {"session_id": launch.thread, **event}
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(str(body).replace("'", '"').encode())))
    assert main(["--format", mode]) == 0


def stop(place: DashboardHome, launch: GuardianLaunch, **event: object) -> None:
    body = {"hook_event_name": "Stop", "stop_hook_active": False, "session_id": launch.thread, **event}
    turn_end(str(body).replace("'", '"').replace("False", "false").replace("True", "true"), place.home, environment(place, launch))


def tools(place: DashboardHome) -> dict:
    async def listed() -> dict:
        async with create_connected_server_and_client_session(build(place.home)) as session:
            return {tool.name: tool for tool in (await session.list_tools()).tools}

    return asyncio.run(listed())


def tell(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, launch: GuardianLaunch, text: str) -> tuple[bool, str]:
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)

    async def call() -> tuple[bool, str]:
        async with create_connected_server_and_client_session(build(place.home)) as session:
            result = await session.call_tool("story", {"session": launch.call_id, "text": text})
            return result.isError, " ".join(getattr(part, "text", "") for part in result.content)

    return asyncio.run(call())


def read(place: DashboardHome) -> Dashboard:
    return DashboardReader(place.stores, place.inbox).read()


def printed(data: Dashboard, selected: str = "all") -> str:
    out = io.StringIO()
    Renderer(width=100).write(dashboard_book(data).view(selected), out)
    return out.getvalue()


def test_the_story_tool_and_instruction_exist_only_when_the_option_is_on(place: DashboardHome) -> None:
    launch = window(place)
    stores = place.stores
    assert "story" not in tools(place)
    off = overseer_pack(stores, launch, show_extras=False)
    assert "`story`" not in off.text
    assert "Dashboard story" not in off.text

    turn_on(place.home)
    assert set(tools(place)["story"].inputSchema["properties"]) == {"session", "text"}
    on = overseer_pack(stores, launch, show_extras=False, story=True)
    assert "`story`" in on.text
    assert on.read_tag == off.read_tag


def test_hooks_say_working_and_stand_by(monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes], place: DashboardHome) -> None:
    launch = window(place)
    assert stored(place, launch).working is None
    prompt(monkeypatch, place, launch)
    assert stored(place, launch).working is True
    assert capsysbinary.readouterr().out == b""
    stop(place, launch)
    assert stored(place, launch).working is False
    for event in ({"stop_hook_active": True}, {"hook_event_name": "Stop"}):
        prompt(monkeypatch, place, launch)
        stop(place, launch, **event)
        assert stored(place, launch).working is False
    prompt(monkeypatch, place, launch)
    prompt(monkeypatch, place, launch, "turn-end")
    assert stored(place, launch).working is False


def test_subagents_and_other_chats_change_nothing(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    launch = window(place)
    prompt(monkeypatch, place, launch, agent_id="helper")
    prompt(monkeypatch, place, launch, session_id="another-chat")
    assert stored(place, launch).working is None


def test_a_session_start_stands_by_and_keeps_a_working_turn(place: DashboardHome) -> None:
    launch = window(place)
    start = {"hook_event_name": "SessionStart", "source": "startup", "session_id": launch.thread}
    assert mode_text(environment(place, launch), start)
    assert stored(place, launch).working is False
    publish_launch(place.home, replace(stored(place, launch), working=True))
    mode_text(environment(place, launch), {**start, "source": "compact"})
    assert stored(place, launch).working is True


def test_the_story_stays_over_a_stop_and_each_window_keeps_its_own(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    turn_on(place.home)
    first, second = window(place), window(place, "Checkout", os.getppid())
    assert not tell(place, monkeypatch, first, STORY)[0]
    told = stored(place, first)
    stop(place, first)
    assert (stored(place, first).story, stored(place, first).story_at) == (STORY, told.story_at)
    assert stored(place, second).story == ""
    chats = {chat.title: chat for chat in read(place).guardians[0].conversations}
    assert (chats["Requests"].story, chats["Requests"].working, chats["Checkout"].story) == (STORY, False, None)

    turn_on(place.home, False)
    assert [chat.story for chat in read(place).guardians[0].conversations] == [None, None]


def test_a_closed_window_leaves_the_dashboard(place: DashboardHome) -> None:
    window(place)
    place.launch("river", "Closed", pid=2**30)
    assert [chat.title for chat in read(place).guardians[0].conversations] == ["Requests"]


@pytest.mark.parametrize(
    ("text", "reason"),
    [("  ", "empty"), ("word " * 200, "too long"), ("bad \x1b[31m text", "control characters"), ("a\u202eb", "control characters")],
)
def test_a_bad_story_is_refused_with_a_plain_reason(monkeypatch: pytest.MonkeyPatch, place: DashboardHome, text: str, reason: str) -> None:
    turn_on(place.home)
    launch = window(place)
    failed, message = tell(place, monkeypatch, launch, text)
    assert failed
    assert reason in message
    assert stored(place, launch).story == ""


def test_a_story_loses_unsafe_links(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    turn_on(place.home)
    launch = window(place)
    tell(place, monkeypatch, launch, "See https://user:secret@example.com/a now.")
    assert stored(place, launch).story == "See [link removed] now."


def test_the_list_and_details_show_the_story_or_what_legion_knows(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    turn_on(place.home)
    shop = place.project("shop")
    launch = window(place)
    place.read_places(launch, shop)
    free = window(place, "Receipts", os.getppid())
    for one in (launch, free):
        stop(place, one)
    place.handoff(launch.session_id, "- Use the name Requests?")
    place.run("cards-1", "river", shop, "Test cards", launch_id=launch.launch_id)
    place.run("review-1", "river", shop, "Review checkout", launch_id=launch.launch_id, mode="review")

    shown = printed(read(place))
    assert "Stand by" in shown
    assert "Your decision · +2" in shown
    assert "Free" in shown

    tell(place, monkeypatch, launch, STORY)
    data = read(place)
    shown = printed(data)
    assert "We are making Legion easier to follow." in shown
    assert "That part is being tested." not in shown
    assert "claude-a · just now" in shown
    chat = next(chat for chat in data.guardians[0].conversations if chat.title == "Requests")
    grids = [piece for piece in dashboard_book(data).view("guardian:river").pieces if isinstance(piece, BoxGrid)]
    view = next(row.detail for grid in grids for column in grid.columns for box in column for row in box.rows if row.id == f"chat:{chat.id}")
    assert view is not None
    out = io.StringIO()
    Renderer(width=100).write(view, out)
    for text in ("Stand by", "Story · just now", "That part is being tested.", "Your decision · session", "Use the name Requests?", "2 members", "Test cards", "Review checkout"):
        assert text in out.getvalue()
    web = cast(dict, browser_work(data)[f"chat:{chat.session}:{chat.id}"])
    assert web["label"] == "Stand by"
    assert web["story"] == STORY.split("\n")
    assert '"launch"' not in data.model_dump_json()
