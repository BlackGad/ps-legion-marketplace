# What a Guardian window does right now, and the story it may tell on the dashboard.
import asyncio
import io
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from cli_runner import terminal
from dashboard_home import DashboardHome
from legion.cli._dashboard_page import DashboardPage
from legion.console._box import Box
from legion.console._box_grid import BoxGrid
from legion.console._renderer import Renderer
from legion.console._view import View
from legion.core._home import dispatch_journal, settings_path
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    launch_path,
    read_guardian_launch,
)
from legion.core._launch_writer import mark_turn, publish_launch
from legion.hook._hook import main, mode_text, record_thread
from legion.hook._turn_end import turn_end
from legion.mcp.server import build
from legion.reports._dashboard import DashboardReport
from legion.reports._dashboard_view import dashboard_book, dashboard_view
from legion.reports._dashboard_work import browser_work
from legion.services.context._context import overseer_pack
from legion.services.dashboard._models import Dashboard
from legion.services.dashboard._reader import DashboardReader
from mcp.shared.memory import create_connected_server_and_client_session
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from vt_screen import shown
from waiting import eventually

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
def window(place: DashboardHome, title: str = "Requests", pid: int | None = None, *, story_on: bool = False) -> GuardianLaunch:
    launch = place.launch("river", title, place.root, pid=pid)
    launch = replace(launch, thread=f"thread-{title}", story_on=story_on)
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
    body = json.dumps({"session_id": launch.thread, **event})
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(body.encode())))
    assert main(["--format", mode]) == 0


def stop(place: DashboardHome, launch: GuardianLaunch, **event: object) -> None:
    body = {"hook_event_name": "Stop", "stop_hook_active": False, "session_id": launch.thread, **event}
    turn_end(json.dumps(body), place.home, environment(place, launch))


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


def test_the_tool_and_the_instruction_follow_what_the_window_opened_with(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    off, on = window(place), window(place, "Checkout", os.getppid(), story_on=True)
    turn_on(place.home)
    monkeypatch.setenv(LAUNCH_ID, off.launch_id)
    assert "story" not in tools(place)
    assert "Dashboard story" not in overseer_pack(place.stores, off, show_extras=False).text

    turn_on(place.home, False)
    monkeypatch.setenv(LAUNCH_ID, on.launch_id)
    assert set(tools(place)["story"].inputSchema["properties"]) == {"session", "text"}
    pack = overseer_pack(place.stores, on, show_extras=False)
    assert "`story`" in pack.text
    assert "call the people who check the work fresh eyes" in pack.text
    assert pack.read_tag == overseer_pack(place.stores, off, show_extras=False).read_tag
    # An open chat has no window.
    monkeypatch.delenv(LAUNCH_ID)
    assert "story" not in tools(place)


# Copilot offers only the tools that its list names.
def test_the_list_for_copilot_names_every_tool_a_guardian_can_get(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    listed = json.loads((Path(__file__).parents[3] / "plugins/legion/.mcp.json").read_text(encoding="utf-8"))["mcpServers"]["legion"]["tools"]
    monkeypatch.setenv(LAUNCH_ID, window(place, story_on=True).launch_id)
    assert sorted(listed) == sorted(tools(place))


def test_hooks_say_working_and_stand_by(monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes], place: DashboardHome) -> None:
    launch = window(place)
    assert stored(place, launch).working is None
    prompt(monkeypatch, place, launch)
    assert stored(place, launch).working is True
    assert capsysbinary.readouterr().out == b""
    for event in ({}, {"stop_hook_active": True}):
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
    prompt(monkeypatch, place, launch, session_id="")
    for body in (b"", b"not json", b"{}"):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(body)))
        assert main(["--format", "turn-start"]) == 0
    assert stored(place, launch).working is None


def test_a_session_start_stands_by_and_keeps_a_working_turn(place: DashboardHome) -> None:
    launch = window(place)
    start = {"hook_event_name": "SessionStart", "source": "startup", "session_id": launch.thread}
    assert mode_text(environment(place, launch), start)
    assert stored(place, launch).working is False
    publish_launch(place.home, replace(stored(place, launch), working=True))
    mode_text(environment(place, launch), {**start, "source": "compact"})
    assert stored(place, launch).working is True


def test_an_interrupt_of_an_older_turn_changes_nothing(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    launch = window(place)
    prompt(monkeypatch, place, launch, turn_id="second")
    prompt(monkeypatch, place, launch, "turn-end", hook_event_name="Interrupt", turn_id="first")
    assert stored(place, launch).working is True
    prompt(monkeypatch, place, launch, "turn-end", hook_event_name="Interrupt", turn_id="second")
    assert stored(place, launch).working is False
    # Standing by, another turn's interrupt leaves the time too.
    before = stored(place, launch)
    prompt(monkeypatch, place, launch, "turn-end", hook_event_name="Interrupt", turn_id="first")
    assert stored(place, launch) == before


def test_a_late_prompt_hook_keeps_a_state_written_after_it_began(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    launch = window(place)
    publish_launch(place.home, replace(launch, working=False, working_at=time.time() + 60))
    prompt(monkeypatch, place, launch)
    assert stored(place, launch).working is False


def test_a_late_hook_writes_only_its_own_fields(place: DashboardHome) -> None:
    old = window(place, story_on=True)
    publish_launch(place.home, replace(old, story=STORY, story_at=1.0, thread="newer"))
    mark_turn(place.home, old, {"session_id": "newer"}, working=True)
    found = stored(place, old)
    assert (found.working, found.story, found.thread) == (True, STORY, "newer")
    # The thread moved on since this hook read the launch.
    mark_turn(place.home, old, {"session_id": old.thread}, working=False)
    assert record_thread(place.stores.sessions, old, {"hook_event_name": "SessionStart", "source": "startup", "session_id": "stray"}) is False
    assert stored(place, old).working is True
    assert stored(place, old).thread == "newer"

    launch_path(place.home, old.launch_id).unlink()
    mark_turn(place.home, old, {"session_id": old.thread}, working=False)
    record_thread(place.stores.sessions, old, {"hook_event_name": "SessionStart", "source": "resume", "session_id": old.thread})
    assert not launch_path(place.home, old.launch_id).exists()


def test_the_story_stays_over_a_stop_and_each_window_keeps_its_own(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    turn_on(place.home)
    first, second = window(place, story_on=True), window(place, "Checkout", os.getppid())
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
    [("  ", "empty"), ("word " * 200, "too long"), ("a://b " * 100, "too long"), ("bad \x1b[31m text", "control characters"), ("a\u202eb", "control characters"), ("ok\x1f", "control characters")],
)
def test_a_bad_story_is_refused_with_a_plain_reason(monkeypatch: pytest.MonkeyPatch, place: DashboardHome, text: str, reason: str) -> None:
    launch = window(place, story_on=True)
    failed, message = tell(place, monkeypatch, launch, text)
    assert failed
    assert reason in message
    assert stored(place, launch).story == ""


def test_a_story_loses_unsafe_links(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    launch = window(place, story_on=True)
    tell(place, monkeypatch, launch, "See https://user:secret@example.com/a now.")
    assert stored(place, launch).story == "See [link removed] now."


def test_the_list_and_details_show_the_story_or_what_legion_knows(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    turn_on(place.home)
    shop = place.project("shop")
    launch = window(place, story_on=True)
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
    assert "Free" not in shown

    tell(place, monkeypatch, launch, STORY)
    data = read(place)
    shown = printed(data)
    assert "Your decision · +2" in shown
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
    for by, project_id in (("project", None), ("guardian", None), ("project", data.projects[0].id)):
        out = io.StringIO()
        Renderer(width=100).write(dashboard_view(DashboardReader(place.stores, place.inbox).read(place=project_id or ""), by=by), out)
        heading = "Story · River" if project_id else "Story · just now"  # A project's Now names who told it.
        for text in (heading, "We are making Legion easier to follow.", "That part is being tested.", "Your decision · session", "2 members"):
            assert out.getvalue().count(text) == 1, (by, project_id, text)
        # Only the row without a story below keeps its age. A project page lists no window that read no project.
        assert out.getvalue().count("claude-a · just now") == (0 if project_id else 1), (by, project_id)
    web = cast(dict, browser_work(data)[f"chat:{chat.session}:{chat.id}"])
    assert web["label"] == "Stand by"
    assert '"launch"' not in data.model_dump_json()


def now_box(data: Dashboard) -> Box:
    pieces = dashboard_book(data).view(f"project:{data.projects[0].id}").pieces
    return next(box for piece in pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column if box.id == "now")


def drawn_box(box: Box, width: int = 80) -> list[str]:
    out = io.StringIO()
    Renderer(width=width).write(View([BoxGrid([[box]])]), out)
    return out.getvalue().splitlines()


def rules(lines: list[str]) -> list[int]:
    return [index for index, line in enumerate(lines) if line.startswith("│ ─") and line.endswith("─ │") and not line.strip("│ ─")]


def at(lines: list[str], text: str) -> int:
    return next(index for index, line in enumerate(lines) if text in line)


def two_windows(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> tuple[Path, GuardianLaunch, GuardianLaunch]:
    turn_on(place.home)
    shop = place.project("shop")
    first = window(place, story_on=True)
    second = window(place, "Receipts", os.getppid(), story_on=True)
    for one in (first, second):
        place.read_places(one, shop)
        stop(place, one)
    assert not tell(place, monkeypatch, first, "The older story.")[0]
    assert not tell(place, monkeypatch, second, STORY)[0]
    publish_launch(place.home, replace(stored(place, first), story_at=time.time() - 3600))
    return shop, first, second


def test_now_of_a_project_has_the_newest_story_then_windows_then_runs(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    shop, _, _ = two_windows(monkeypatch, place)
    place.run("cards-1", "river", shop, "Test cards")
    place.run("cards-2", "river", shop, "Test receipts")
    data = read(place)
    box = now_box(data)
    lines = drawn_box(box)
    story_line, window_line = rules(lines)

    assert box.badge.text == "4"
    assert at(lines, "Story · River") < at(lines, "We are making") < at(lines, "That part is being tested.") < story_line
    assert story_line < at(lines, "Requests · River") < window_line < at(lines, "Test cards") < at(lines, "Test receipts")
    assert lines[at(lines, "Story · River")].endswith("just now │")
    assert "The older story." in "\n".join(lines)
    # Windows stand together, each with what it waits for. Runs keep their gap.
    assert at(lines, "Receipts · River") - at(lines, "Requests · River") in (2, -2)
    assert not any("Free" in line for line in lines)
    assert not lines[at(lines, "Test receipts") - 1].strip("│ ")
    assert [row.id.partition(":")[0] for row in box.rows] == ["", "chat", "chat", "run", "run"]
    assert box.rows[0].detail is None

    out = io.StringIO()
    Renderer(width=100).write(dashboard_view(DashboardReader(place.stores, place.inbox).read(place=data.projects[0].id), by="project"), out)
    for text in ("We are making Legion easier to follow.", "That part is being tested.", "The older story."):
        assert out.getvalue().count(text) == 1, text


@pytest.mark.parametrize("width", [40, 56, 116])
def test_the_story_wraps_and_the_lines_fit_the_box(monkeypatch: pytest.MonkeyPatch, place: DashboardHome, width: int) -> None:
    shop, _, _ = two_windows(monkeypatch, place)
    place.run("cards-1", "river", shop, "Test cards")
    lines = drawn_box(now_box(read(place)), width)

    assert len(rules(lines)) == 2
    assert all(len(line) == width for line in lines)
    assert "We are making Legion easier to follow." in " ".join(line.strip("│ ") for line in lines)


def test_now_leaves_out_an_empty_block_and_its_line(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    shop, _, _ = two_windows(monkeypatch, place)
    assert len(rules(drawn_box(now_box(read(place))))) == 1  # Story and windows.

    turn_on(place.home, False)
    off = drawn_box(now_box(read(place)))
    assert not rules(off)
    assert "Story" not in "\n".join(off)
    place.run("cards-1", "river", shop, "Test cards")
    assert len(rules(drawn_box(now_box(read(place))))) == 1  # Windows and runs.


def test_now_with_only_runs_has_no_line(place: DashboardHome) -> None:
    shop = place.project("shop")
    place.run("cards-1", "river", shop, "Test cards")
    lines = drawn_box(now_box(read(place)))
    assert not rules(lines)
    assert "Test cards" in "\n".join(lines)


def test_the_browser_gets_the_story_and_what_a_window_waits_for(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    two_windows(monkeypatch, place)
    data = read(place)
    chat = next(chat for chat in data.guardians[0].conversations if chat.title == "Receipts")
    web = cast(dict, browser_work(data)[f"chat:{chat.session}:{chat.id}"])
    assert chat.story == STORY
    assert "story" not in web
    assert web["storyAge"] == "just now"
    assert (web["waits"], web["waitsColor"]) == ("We are making Legion easier to follow.", None)
    assert web["note"] == "We are making Legion easier to follow."
    assert web["reasons"] == []


def test_a_window_still_shows_when_a_read_failed(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    two_windows(monkeypatch, place)
    dispatch_journal(place.home).write_text("not a journal", encoding="utf-8")
    data = read(place)
    chat = next(chat for chat in data.guardians[0].conversations if chat.title == "Receipts")
    web = cast(dict, browser_work(data)[f"chat:{chat.session}:{chat.id}"])
    assert web["note"] == web["waits"] == "Not known"
    assert web["reasons"] == [{"title": "Not known", "color": "muted", "items": []}]
    project_data = DashboardReader(place.stores, place.inbox).read(place=data.projects[0].id)
    assert "Not known" in "\n".join(drawn_box(now_box(project_data)))


def test_the_terminal_skips_the_story_and_opens_the_windows_details(monkeypatch: pytest.MonkeyPatch, place: DashboardHome) -> None:
    turn_on(place.home)
    shop = place.project("shop")
    first, second = window(place, story_on=True), window(place, "Receipts", os.getppid(), story_on=True)
    for one in (first, second):
        place.read_places(one, shop)
    long_story = "The story starts here.\n" + "Testing the card form.\n" * 26 + "The end of the story."
    assert not tell(place, monkeypatch, first, long_story)[0]
    page = DashboardPage(DashboardReport(place.stores, place.inbox), color=False, interval=0.05)

    with terminal(monkeypatch, None, columns=130, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        # The page waits ten times its last read before the next one, so a busy machine needs the default wait.
        def see(word: str) -> None:
            eventually(lambda: word in "\n".join(shown(screen.getvalue(), 130, 24)), word, timeout=10)

        def visit() -> None:
            try:
                see("╭─ shop")
                pipe.send_text("\x1b[B\r")
                see("❯ Goal")
                pipe.send_text("\x1b[B\x1b[B")
                see("❯ Now")
                see("The story starts here.")
                pipe.send_text("\x1b[6~")
                see("The end of the story.")
                pipe.send_text("\x1b[5~")
                see("❯ Now")
                assert not tell(place, monkeypatch, first, "Told first.")[0]
                see("Told first.")
                pipe.send_text("\x1b[C")
                see("❯• Requests")
                pipe.send_text("\x1b[B")
                see("❯• Receipts")
                pipe.send_text("\x1b[A")
                see("❯• Requests")
                pipe.send_text("\r")
                see("┃ Conversation")
                assert not tell(place, monkeypatch, second, "Told later.")[0]
                see("Told later.")
                text = "\n".join(shown(screen.getvalue(), 130, 24))
                assert "┃ Conversation" in text
                assert "┃ Told first." in text
                assert "no longer shown" not in text
                pipe.send_text("\x1b")
                see("❯• Requests")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()
