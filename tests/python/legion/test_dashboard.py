# The dashboard: its facts, both views, the page of one project and the command.
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from typing import cast
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock

import httpx
import pytest
from app_fakes import make_link
from cli_runner import run, terminal
from dashboard_home import (
    GOAL,
    MILESTONE,
    DashboardHome,
    answer,
    drawn_home,
)
from legion.cli._dashboard_page import DashboardPage
from legion.console import (
    Action,
    Cell,
    Renderer,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page as ConsolePage
from legion.core._home import dispatch_journal, repository_notes_path
from legion.core import _place
from legion.core._run import RunResult
from legion.host._post_refusal import PostRefusalError
from legion.host._health import Health
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp._context_view import read_context
from legion.mcp._paging import Page
from legion.reports._dashboard import DashboardGroup, DashboardReport
from legion.reports._report import ReportError
from legion.services.dashboard._models import Dashboard, DashboardProject
from legion.services.post.letters import InboxListing, InboxReason, PostError
from legion.services.sessions._reads import Reads
from legion.services.takeover.dispatches import dispatch_status
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from pydantic import SecretStr
from strategy_fixtures import item, write_json, write_tasks
from vt_screen import shown
from waiting import eventually

DESIGN = Path(__file__).parents[3] / "docs/design/dashboard.md"
VIEWS: tuple[DashboardGroup, ...] = ("guardian", "project")
START_HINT = "Post needs the Legion service. Run `legion service` to start it."


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DashboardHome:
    # The invented projects are plain folders, so Git must not find the checkout around them.
    monkeypatch.setenv("PATH", str(tmp_path))
    return DashboardHome(tmp_path)


def report(place: DashboardHome, *, by: DashboardGroup = "guardian", project: Path | None = None) -> DashboardReport:
    return DashboardReport(place.stores, place.inbox, by=by, project=project)


def read(place: DashboardHome) -> Dashboard:
    return report(place).read().data


def fake_git(monkeypatch: pytest.MonkeyPatch, worktree: Path, main: Path) -> list[list[str]]:
    calls: list[list[str]] = []

    def git(_program: str, arguments: list[str], **_options: object) -> RunResult:
        calls.append(arguments)
        return RunResult(exit_code=0, output=f"{worktree}\n{main / '.git'}\n", error="", timed_out=False)

    monkeypatch.setattr(shutil, "which", lambda _name: "git")
    monkeypatch.setattr(_place, "run_command", git)
    return calls


def project(data: Dashboard, name: str) -> DashboardProject:
    return next(item for item in data.projects if item.name == name)


def drawn(source: DashboardReport, width: int = 72) -> str:
    output = StringIO()
    Renderer(width=width, color=True).write(source.view(source.read()), output, screen=True)
    return re.sub(r"\x1b\[[0-9;]*m", "", output.getvalue())


def shape(text: str) -> list[str]:
    # The design draws wider columns, so only the order and the gaps of the cells count.
    lines = [re.sub(r" {2,}", "  ", line.replace("❯", " ").strip()) for line in text.splitlines()]
    return [re.sub(r"─+$", "─", line) for line in lines if line]


@pytest.mark.parametrize(("by", "drawing"), [("guardian", 0), ("project", 1)])
def test_a_view_is_the_drawing_of_the_design(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by: DashboardGroup, drawing: int) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    blocks = re.findall(r"```text\n(.*?)```", DESIGN.read_text(encoding="utf-8"), re.DOTALL)
    # The page adds its last four lines: a rule, Back, a rule and the keys.
    expected = "\n".join(blocks[drawing].splitlines()[:-4])

    text = drawn(report(drawn_home(tmp_path), by=by))

    assert shape(text) == shape(expected)
    lines = text.splitlines()
    work = next(index for index, line in enumerate(lines) if "■ Build the card form" in line)
    assert lines[work].index("■") == lines[work + 1].index("Customers")
    if by == "project":
        assert lines[work].endswith("Running 12 min")
        assert len(lines[work]) == 72


def test_the_page_of_one_project_shows_its_parts_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = drawn_home(tmp_path)
    shop = tmp_path / "shop"
    write_tasks(shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}", GOAL, MILESTONE, [("1", "Card form", "active", None), ("2", "Receipts", "planned", None)])
    write_json(shop / ".legion/state/backlog/20260501-100200-c001.json", item("20260501-100200-c001", "Gift cards", "open", origin="owner", reason="later"))
    write_json(shop / ".legion/state/backlog/20260501-100200-c002.json", item("20260501-100200-c002", "Coupons", "planned", origin="owner", reason="next"))
    place.run("form-2", "stone", shop, None, state="failed", task_key=f"{MILESTONE}/1")

    source = report(place, project=shop)
    lines = drawn(source, 90).splitlines()

    sections = [line.split(" ─")[0] for line in lines if line.endswith("──")]
    assert sections == ["Dashboard / shop", "Now", "Roadmap", "Not ordered", "Inbox", "Backlog"]
    task = next(index for index, line in enumerate(lines) if "task 1 Card form" in line)
    assert lines[task + 1].split("  ")[-2:] == ["■ form-2", "Failed, not closed"]
    assert "task 2 Receipts" in lines[task + 2]
    now = lines[lines.index(next(line for line in lines if line.startswith("Now"))) :]
    assert any(line.startswith("Payment page") and line.endswith("active just now") for line in now)
    text = "\n".join(now)
    assert "Which card brands do we accept?" in text
    assert "Waiting 2 days" in text
    assert "2 open items" in text
    assert "Compare three hosts" not in text
    details = source.read().data.project
    assert details is not None
    assert details.backlog == 2
    assert [entry.model_dump() for entry in details.backlog_items] == [
        {"id": "20260501-100200-c001", "title": "Gift cards", "status": "open", "reason": "later"},
        {"id": "20260501-100200-c002", "title": "Coupons", "status": "planned", "reason": "next"},
    ]
    assert details.done_milestones == []
    assert [letter.first_line for letter in details.letters or []] == ["Which card brands do we accept?"]


def test_taken_letter_names_the_guardian(place: DashboardHome) -> None:
    place.guardian("River")
    place.letter(place.root / "shop", "Question")
    row = place.letters[0]
    row.taken_guardian = "river"
    row.attention = InboxReason(kind="taken", detail="last active yesterday")
    row.reason = row.attention.text("river")
    letters = read(place).letters
    assert letters
    assert letters[0].reason == "Taken by River, last active yesterday"


@pytest.mark.parametrize("closed", [False, True])
def test_earlier_milestones_need_a_unique_goal_title(tmp_path: Path, closed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    shop = tmp_path / "shop"
    source = report(drawn_home(tmp_path), project=shop)
    history = shop / ".legion/state/history"
    history.mkdir(exist_ok=True)
    (history / "goals-2026.md").write_text(
        "| id | kind | title | parent | date | outcome | why | link |\n"
        "| a | milestone | Catalogue | Open the spring shop | 2026-01-01 | done | private | - |\n"
        "| b | milestone | Another | Other | 2026-01-02 | done | private | - |\n"
        "| damaged |\n",
        encoding="utf-8",
    )
    details = source.read().data.project
    assert details is not None
    assert details.done_milestones == ["Catalogue"]
    assert "private" not in details.model_dump_json()
    assert "line 4" in details.history_problems[0]
    second = "20260501-100300-a002"
    if closed:
        (history / "goals-2025.md").write_text("| c | goal | Open the spring shop | - | 2025-12-01 | done | private | - |\n", encoding="utf-8")
    else:
        write_json(shop / f".legion/state/goals/{second}/goal.json", item(second, "Open the spring shop", "planned"))
    ambiguous = source.read().data.project
    assert ambiguous is not None
    assert ambiguous.done_milestones == []
    assert "not known" in ambiguous.history_problems[0]


def test_a_shortcut_works_on_a_row_added_by_reload(monkeypatch: pytest.MonkeyPatch) -> None:
    shortcut = Action("rename", Cell("Rename"), lambda: "rename", key="r")
    row = Action("river", Cell("River"), lambda: "open", shortcuts=[shortcut])
    page = ConsolePage[str](View([]))
    with terminal(monkeypatch, None) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def rename() -> None:
            try:
                eventually(lambda: "[R] Rename" in screen.getvalue(), "the new row", timeout=5)
            finally:
                pipe.send_text("R\x1b")

        typing = driver.submit(rename)
        action = page.choose(first=False, reload=lambda: ConsolePage(View([]), [ActionGroup([row])]))
        typing.result()
        assert action is not None
        assert action() == "rename"


def test_live_dashboard_switches_views_and_returns_to_the_chosen_row(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    shop = place.project("shop", "Open the shop", "Payment")
    place.project("blog")
    place.chat("river", "Payment page", shop)
    place.run("loose", "river", None, "Compare three hosts")
    backlog = shop / ".legion/state/backlog/20260501-100200-c001.json"
    write_json(backlog, item(backlog.stem, "Gift cards", "open", origin="owner", reason="later"))
    calls = []

    def inbox() -> InboxListing:
        calls.append(True)
        return place.inbox()

    page = DashboardPage(DashboardReport(place.stores, inbox), color=False, interval=30)
    with terminal(monkeypatch, None, columns=90, rows=16) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(pattern: str) -> None:
            eventually(lambda: re.search(pattern, "\n".join(shown(screen.getvalue(), 90, 16)), re.MULTILINE), pattern, timeout=5)

        def visit() -> None:
            try:
                see(r"^❯ shop +Payment page")
                pipe.send_text("\x1b[B")
                see(r"^❯ No project +.*Compare three hosts")
                see(r"Move · \[V\] By project")
                pipe.send_text("\rV")
                see(r"^❯ shop +■ Under work")
                assert len(calls) == 1
                pipe.send_text("v\r")
                see(r"^Dashboard / shop ─")
                see(r"^Now ─")
                pipe.send_text("\x1b[6~" * 4)
                see("1 open item")
                pipe.send_text("\x1b")
                see(r"^❯ shop +Payment page")
                pipe.send_text("V\x1b[B\r")
                see(r"^Dashboard / blog ─")
                pipe.send_text("\x1b")
                see(r"^❯ blog +Quiet")
                see(r"\[V\] By Guardian")
                eventually(lambda: len(calls) == 5, "a reading at each return", timeout=5)
            except BaseException:
                pipe.send_text("\x03")
                raise
            pipe.send_text("\x1b")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def test_live_dashboard_shows_the_newest_work_when_work_starts(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    shop = place.project("shop")
    started = []

    def inbox() -> InboxListing:
        started.append(monotonic())
        if len(started) == 1:
            sleep(0.04)  # wait-ok: make the first read slower than the timer's minimum.
        return place.inbox()

    page = DashboardPage(DashboardReport(place.stores, inbox), color=False, interval=0.05)
    with terminal(monkeypatch, None, columns=90, rows=16) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(pattern: str) -> None:
            eventually(lambda: re.search(pattern, "\n".join(shown(screen.getvalue(), 90, 16)), re.MULTILINE), pattern, timeout=5)

        def visit() -> None:
            try:
                see(r"^Nothing is running")
                see(r"^❯ Back")
                for number in range(9):
                    place.run(f"run-{number}", "river", shop, f"Task {number}")
                see(r"^❯ shop +.*Task")
                see(r"^River ─")
                assert started[1] - started[0] >= 0.4
            except BaseException:
                pipe.send_text("\x03")
                raise
            pipe.send_text("\x1b")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def test_live_dashboard_refreshes_and_reports_partial_failures(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    shop = place.project("shop")
    first = place.chat("river", "Payment page", shop)
    place.chat("river", "Review notes", shop, minutes=2)
    place.letter(shop, "A question for you")
    calls = []
    unavailable = Event()
    failed = Event()
    closing = Event()
    started = Event()
    release = Event()
    finished = Event()

    def inbox() -> InboxListing:
        calls.append(True)
        if closing.is_set():
            started.set()
            try:
                assert release.wait(timeout=8)
            finally:
                finished.set()
        if unavailable.is_set():
            raise PostError("Fixture Inbox unavailable")
        if failed.is_set():
            raise OSError("Fixture report failed")
        return place.inbox()

    page = DashboardPage(DashboardReport(place.stores, inbox), color=False, interval=0.05)
    try:
        with terminal(monkeypatch, None, columns=100, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
            pipe = cast(PipeInput, get_app_session().input)

            def current() -> str:
                return "\n".join(shown(screen.getvalue(), 100, 24))

            def visit() -> None:
                try:
                    eventually(lambda: re.search(r"^❯ shop +Payment page", current(), re.MULTILINE), "selected conversation", timeout=5)
                    output = len(screen.getvalue())
                    count = len(calls)
                    eventually(lambda: len(calls) >= count + 3, "repeated unchanged reads", timeout=5)
                    # A redraw may write terminal controls, but it does not repaint the row.
                    assert not re.sub(r"\x1b\[[?0-9;]*[A-Za-z]", "", screen.getvalue()[output:]).strip()
                    place.stores.sessions.delete(first.id)
                    eventually(lambda: re.search(r"^❯ shop +Review notes", current(), re.MULTILINE), "neighbour selected", timeout=5)
                    pipe.send_text("v")
                    eventually(lambda: "1 letter needs you" in current(), "Inbox count", timeout=5)
                    unavailable.set()
                    eventually(lambda: "Fixture Inbox unavailable" in current() and "1 letter needs you" not in current(), "partial failure", timeout=5)
                    assert "Read failed." not in current()
                    unavailable.clear()
                    eventually(lambda: "1 letter needs you" in current() and "Fixture Inbox unavailable" not in current(), "Inbox recovered", timeout=5)
                    pipe.send_text("\r")
                    eventually(lambda: "A question for you" in current(), "project opened", timeout=5)
                    place.letter(shop, "Another question for you")
                    eventually(lambda: "Another question for you" in current(), "project refresh", timeout=5)
                    failed.set()
                    eventually(lambda: "Read failed." in current(), "whole read failed", timeout=5)
                    assert "Another question for you" in current()
                    failed.clear()
                    eventually(lambda: "Read failed." not in current(), "whole read recovered", timeout=5)
                    pipe.send_text("\x1b")
                    eventually(lambda: "Dashboard / by project" in current(), "returned from project", timeout=5)
                    closing.set()
                    eventually(started.is_set, "read blocked in Inbox", timeout=5)
                    pipe.send_text("v")
                    eventually(lambda: "Dashboard / by Guardian" in current(), "switch during a read", timeout=5)
                except BaseException:
                    pipe.send_text("\x03")
                    raise
                pipe.send_text("\x1b")

            visiting = driver.submit(visit)
            with suppress(KeyboardInterrupt):
                page.show()
            visiting.result()
        assert not finished.is_set()
        count, output = len(calls), len(screen.getvalue())
    finally:
        release.set()
    eventually(finished.is_set, "abandoned read ended", timeout=5)
    until = monotonic() + 2 * page.interval
    eventually(lambda: monotonic() >= until, "two timer intervals after close", timeout=5)
    assert len(calls) == count
    assert len(screen.getvalue()) == output


@pytest.mark.parametrize("empty", ["", "goal"])
def test_empty_parts_of_a_project_are_left_out(place: DashboardHome, empty: str) -> None:
    shop = place.project("shop", empty)
    text = drawn(report(place, project=shop))
    assert ("Roadmap" in text) == bool(empty)
    assert not any(part in text for part in ("Now", "Inbox", "Backlog"))


@pytest.mark.parametrize(
    ("words", "under_work", "options"),
    [
        ("Starting", True, {"state": "starting"}),
        ("Running 12 min", True, {"minutes": 12}),
        ("In progress 12 min", True, {"minutes": 12, "mode": "review"}),
        ("Overdue", True, {"minutes": 12, "expected": 10}),
        ("Overdue", True, {"state": "starting", "minutes": 12, "expected": 10, "claim_seconds": 3600}),
        ("Did not start", False, {"state": "starting", "minutes": 12}),
        ("No watcher", False, {"watched": False}),
        ("Done, not closed", False, {"state": "done"}),
        ("Failed, not closed", False, {"state": "failed"}),
        ("Stopped, not closed", False, {"state": "stopped"}),
        ("Lost, not closed", False, {"state": "lost"}),
    ],
)
def test_the_words_of_a_run_and_whether_it_counts(place: DashboardHome, words: str, under_work: bool, options: dict) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("form-1", "river", shop, "Build the card form", **options)
    before = dispatch_journal(place.home).read_bytes()

    assert project(read(place), "shop").under_work is under_work
    for by in VIEWS:
        assert any("Build the card form" in line and line.endswith("  " + words) for line in drawn(report(place, by=by)).splitlines())
    assert dispatch_journal(place.home).read_bytes() == before


def test_a_conversation_that_read_two_projects_marks_both(place: DashboardHome) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    place.project("garden")
    place.launch("river", "Payment page", shop, blog)

    data = read(place)

    assert {item.name: item.under_work for item in data.projects} == {"shop": True, "blog": True, "garden": False}
    rows = [line.split()[0] for line in drawn(report(place)).splitlines() if "Payment page" in line]
    assert sorted(rows) == ["blog", "shop"]


def test_a_new_conversation_of_an_old_session_has_only_its_own_projects(place: DashboardHome) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    session = place.chat("river", "Payment page", shop, minutes=70)
    place.chat("river", "Payment page", blog, session=session)

    data = read(place)

    (conversation,) = data.guardians[0].conversations
    assert conversation.projects == [blog]
    assert [project(data, name).under_work for name in ("shop", "blog")] == [False, True]


def test_a_conversation_is_open_while_its_launcher_runs(place: DashboardHome) -> None:
    place.guardian("River")
    place.guardian("Stone")
    shop = place.project("shop")
    place.launch("river", "Payment page", shop, minutes=130)
    place.launch("stone", "Gone", shop, pid=2**30)

    data = read(place)

    assert [item.title for guardian in data.guardians for item in guardian.conversations] == ["Payment page"]
    assert project(data, "shop").under_work is False
    text = drawn(report(place))
    assert "active 2 hours ago" in text
    assert "Quiet: Stone" in text


def test_a_guardian_that_read_a_whole_sealed_place_lists_its_project(place: DashboardHome) -> None:
    place.guardian("River")
    shop, plain = place.project("shop", listed=False), place.root / "plain"
    plain.mkdir()
    (shop / ".legion/configuration").mkdir()
    (shop / ".legion/configuration/workflow.md").write_text("Use the checks of this project.\n" * 300, encoding="utf-8")
    launch = place.launch("river", "Payment page")
    listed = repository_notes_path(place.home, shop).with_name("path.txt")

    def read_place(page: int, tag: str | None = None) -> Page:
        answer = asyncio.run(read_context(place.stores, launch, str(shop), page, tag, 1000))
        assert not isinstance(answer, str)
        return answer

    first = read_place(1)
    assert not listed.exists()
    for page in range(2, first.pages + 1):
        read_place(page, first.tag)
    assert listed.read_text(encoding="utf-8") == str(shop)
    assert [item.path for item in read(place).projects] == [shop]

    os.utime(listed, (1, 1))
    first = read_place(1)
    for page in range(2, first.pages + 1):
        read_place(page, first.tag)
    assert listed.stat().st_mtime == 1

    asyncio.run(read_context(place.stores, launch, str(plain), 1, None, None))
    assert not repository_notes_path(place.home, plain).with_name("path.txt").exists()


def test_a_project_returns_with_its_folder(place: DashboardHome) -> None:
    shop = place.project("shop")
    place.project("blog")
    (shop / ".legion").rmdir()
    assert [item.name for item in read(place).projects] == ["blog"]
    shop.rmdir()
    assert [item.name for item in read(place).projects] == ["blog"]
    (shop / ".legion").mkdir(parents=True)
    assert [item.name for item in read(place).projects] == ["blog", "shop"]


def test_projects_of_one_name_show_the_folder_above(place: DashboardHome) -> None:
    for name in ("work/shop", "home-page/shop", "blog"):
        place.project(name)
    assert [item.name for item in read(place).projects] == ["blog", "home-page/shop", "work/shop"]


def test_the_first_active_goal_and_milestone_count_before_a_waiting_one(place: DashboardHome) -> None:
    shop = place.project("shop", "Second", "Payment")
    first = "20260101-100000-a000"
    folder = shop / ".legion/state/goals"
    write_json(folder / first / "goal.json", item(first, "First", "waiting", waitingOn="owner"))
    assert (project(read(place), "shop").goal, project(read(place), "shop").milestone) == ("Second", "Payment")
    write_json(folder / GOAL / "goal.json", item(GOAL, "Second", "planned"))
    assert (project(read(place), "shop").goal, project(read(place), "shop").milestone) == ("First", None)


def test_nothing_runs_and_no_projects(place: DashboardHome) -> None:
    place.guardian("River")
    text = drawn(report(place))
    assert "Nothing is running." in text
    assert "Quiet: River" in text
    assert "No projects yet. A project appears when a Guardian has read its whole context or works on it." in " ".join(drawn(report(place, by="project")).split())
    place.project("shop")
    assert re.search(r"^shop +Quiet$", drawn(report(place, by="project")), re.MULTILINE)


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (PostError(START_HINT, code="unavailable"), "Not available, the Legion service is stopped"),
        (PostRefusalError("Post did not answer.", code="unavailable"), "Not available, Post did not answer."),
        (PostError("Post did not answer."), "Not available, Post did not answer."),
    ],
)
def test_letters_that_cannot_be_read(place: DashboardHome, error: PostError, words: str) -> None:
    shop = place.project("shop")

    def stopped() -> InboxListing:
        raise error

    assert words in drawn(DashboardReport(place.stores, stopped, by="project"))
    page = DashboardReport(place.stores, stopped, project=shop)
    lines = drawn(page).splitlines()
    assert lines[next(index for index, line in enumerate(lines) if line.startswith("Inbox")) + 1] == words
    data = page.read().data
    assert data.projects[0].letters is None
    assert data.letters is None
    assert (START_HINT in str(data.problems[0].fix)) == (words == "Not available, the Legion service is stopped")


def test_an_unreadable_journal_calls_nothing_quiet(place: DashboardHome) -> None:
    place.guardian("River")
    place.guardian("Stone")
    shop = place.project("shop")
    place.project("blog")
    place.chat("river", "Payment page", shop)
    dispatch_journal(place.home).write_text("not a journal", encoding="utf-8")

    data = read(place)
    assert data.runs is None
    assert [project(data, name).under_work for name in ("shop", "blog")] == [True, None]
    for by in VIEWS:
        # A long path wraps the line.
        text = " ".join(drawn(report(place, by=by), 200).split())
        assert text.index("is not a readable journal") < text.index("shop")
        assert "Fix: Move it aside" in text
        assert "Quiet" not in text


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE dispatches SET request = '{}' WHERE id = 'form-2'",
        "UPDATE dispatches SET request = '[]' WHERE id = 'form-2'",
        "UPDATE dispatches SET request = json_set(request, '$.repo', '') WHERE id = 'form-2'",
        "UPDATE dispatches SET request = json_set(request, '$.expected_minutes', 'ten') WHERE id = 'form-2'",
        "UPDATE dispatches SET request = json_set(request, '$.tool', 5) WHERE id = 'form-2'",
        "UPDATE dispatches SET state = 'dreaming' WHERE id = 'form-2'",
        "UPDATE dispatches SET state = 'starting', requested_at = 'yesterday' WHERE id = 'form-2'",
        "UPDATE dispatches SET state = 'starting', closed_at = 1 WHERE id = 'form-2'",
        "UPDATE dispatches SET started_at = 'yesterday' WHERE id = 'form-2'",
        "UPDATE dispatches SET state = 'done', ended_at = 1e99 WHERE id = 'form-2'",
        "UPDATE dispatches SET runner_pid = 'one' WHERE id = 'form-2'",
    ],
)
def test_a_damaged_run_is_named_and_counts_nowhere(place: DashboardHome, statement: str) -> None:
    for name in ("River", "Stone", "Fern"):
        place.guardian(name)
    shop, other = place.project("shop"), place.project("other", listed=False)
    place.project("blog")
    place.run("form-1", "river", shop, "Build the card form", minutes=5)
    place.run("form-2", "stone", other, "Broken")
    place.change(statement)

    data = read(place)

    assert [item.id for item in data.runs or []] == ["form-1"]
    assert [problem.message for problem in data.problems] == ["The record of run form-2 is damaged"]
    assert {item.name: item.under_work for item in data.projects} == {"shop": True, "blog": None}
    assert [guardian.name for guardian in data.guardians] == ["River", "Fern", "Stone"]
    assert "Not known: Fern, Stone" in drawn(report(place))


def test_a_damaged_run_of_another_project_does_not_reach_the_takeover_brief(place: DashboardHome) -> None:
    shop, blog = place.project("shop"), place.project("blog")
    place.run("form-1", "river", shop, "Broken")
    place.run("notes-1", "stone", blog, "Write the notes")
    place.change("UPDATE dispatches SET request = json_set(request, '$.task', 5) WHERE id = 'form-1'")

    warnings: list[str] = []
    assert [item.id for item in dispatch_status(blog, place.home, warnings)] == ["notes-1"]
    assert warnings == []
    assert dispatch_status(shop, place.home, warnings) == []
    assert "is not a readable journal" in warnings[0]


def test_a_start_that_waits_ranks_by_the_time_it_was_asked_for(place: DashboardHome) -> None:
    shop, blog = place.project("shop"), place.project("blog")
    place.run("form-1", "river", shop, "Build the card form", state="starting", minutes=10, claim_seconds=3600)
    place.run("notes-1", "stone", blog, "Write the notes", minutes=1)
    assert [item.name for item in read(place).projects] == ["blog", "shop"]


def test_runs_of_one_worktree_ask_git_once(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop, worktree = place.project("shop"), place.root.resolve() / "worktree"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    calls = fake_git(monkeypatch, worktree, shop)
    for number in range(3):
        place.run(f"form-{number}", "river", worktree, "Build the card form")

    assert {item.project for item in read(place).runs or []} == {shop}
    assert len(calls) == 1


def test_a_damaged_roadmap_stands_at_its_project(place: DashboardHome) -> None:
    shop, blog = place.project("shop", "Open the shop"), place.project("blog", "Release 2")
    place.project("garden", "Water plan")
    (shop / f".legion/state/goals/{GOAL}/goal.json").write_text("{", encoding="utf-8")
    goals = blog / ".legion/state/goals"
    write_json(goals / "order.json", ["outside"])
    shutil.move(goals, place.root / "elsewhere")
    make_link(goals, place.root / "elsewhere")

    lines = drawn(report(place, by="project"), 160).splitlines()

    at = {name: next(index for index, line in enumerate(lines) if line.startswith(name)) for name in ("blog", "garden", "shop")}
    assert lines[at["blog"] + 1].strip() == "goals: links are not followed"
    assert "outside" not in "\n".join(lines)
    assert lines[at["garden"] + 1].strip() == "Water plan"
    assert lines[at["shop"] + 1].strip().startswith(f"goals/{GOAL}/goal.json: Invalid JSON")
    assert f"goals/{GOAL}/goal.json: Invalid JSON" in drawn(report(place, project=shop), 160)


def test_only_the_full_session_list_warns_about_old_damage(place: DashboardHome) -> None:
    place.guardian("River")
    old = place.chat("river", "Yesterday", minutes=1440)
    store = place.stores.sessions
    (store.sessions_folder() / old.id / "session.json").write_text("{", encoding="utf-8")

    assert "Quiet: River" in drawn(report(place), 100)
    warnings = []
    store.list_sessions(warnings.append)
    assert old.id in warnings[0]


def test_a_damaged_session_record_stands_at_its_guardian(place: DashboardHome) -> None:
    place.guardian("River")
    place.guardian("Stone")
    place.guardian("Fern")
    place.project("blog")
    place.chat("river", "Payment page")
    damaged = place.chat("stone", "Release notes")
    unknown = place.chat("stone", "Lost")
    folder = place.stores.sessions.sessions_folder()
    next((folder / damaged.id / "conversations").glob("*.json")).write_text("{", encoding="utf-8")
    (folder / unknown.id / "session.json").write_text("{", encoding="utf-8")

    data = read(place)
    assert [item.under_work for item in data.projects] == [None]
    text = drawn(report(place), 200)

    assert "Quiet" not in text
    assert "Not known: Fern" in text
    top, stone = text.split("\nRiver ─")[0], text.split("\nStone ─")[1]
    assert f"Session {unknown.id} record is unreadable" in top
    assert f"Session {damaged.id} conversation record is unreadable" in stone
    assert "Fix: Check or restore" in stone
    assert re.search(r"No project +Payment page", text)


def test_a_damaged_conversation_of_a_deleted_guardian_is_shown(place: DashboardHome) -> None:
    damaged = place.chat("river", "Payment page")
    next((place.stores.sessions.sessions_folder() / damaged.id / "conversations").glob("*.json")).write_text("{", encoding="utf-8")
    text = drawn(report(place), 200)
    assert f"Session {damaged.id} conversation record is unreadable" in text.split("\nriver ─")[1]
    assert "Nothing is running" not in text


@pytest.mark.parametrize("damage", ["entry", "relative", "generation"])
def test_a_damaged_read_makes_no_project_quiet(place: DashboardHome, damage: str) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    launch = place.launch("river", "Payment page", shop, blog)
    reads = Reads(place.stores.sessions, launch)
    if damage == "generation":
        reads.reset()
        place.read_places(launch, shop, blog)
        (reads.path / "generation").write_text("odd", encoding="utf-8")
    else:
        entry = next(path for path in reads.path.glob("*/*.json") if json.loads(path.read_text(encoding="utf-8"))["key"] == str(shop))
        entry.write_text('{"repository": "shop"}' if damage == "relative" else "{", encoding="utf-8")

    data = read(place)

    assert {item.name: item.under_work for item in data.projects} == {"shop": None, "blog": None if damage == "generation" else True}
    (problem,) = data.problems
    assert (problem.about, problem.id) == ("sessions", "river")
    assert "Repair the session reads file" in problem.message


def test_a_damaged_guardian_record_leaves_the_work_known(place: DashboardHome) -> None:
    place.guardian("River")
    place.guardian("Stone")
    place.project("shop")
    next(place.home.glob(".legion/guardians/stone/*.json")).write_text("{", encoding="utf-8")
    text = drawn(report(place), 200)
    assert "Nothing is running." in text
    assert "Quiet: River" in text
    assert project(read(place), "shop").under_work is False


@pytest.mark.parametrize(
    ("damage", "words"),
    [
        ("bytes", "does not hold the path of its project"),
        ("relative", "does not hold the path of its project"),
        ("other", "does not hold the path of its project"),
        ("folder link", "is or holds a link"),
        ("list link", "is or holds a link"),
    ],
)
def test_a_damaged_entry_of_the_list_is_named_inside_the_home(place: DashboardHome, damage: str, words: str) -> None:
    shop, blog = place.project("shop"), place.project("blog")
    entry = repository_notes_path(place.home, shop).with_name("path.txt")
    contents = {"bytes": b"\xff", "relative": b"shop", "other": str(blog).encode()}
    linked = {"folder link": entry.parent, "list link": entry.parent.parent}.get(damage)
    if linked is None:
        entry.write_bytes(contents[damage])
    else:
        shutil.move(linked, place.root / "elsewhere")
        make_link(linked, place.root / "elsewhere")

    data = read(place)

    (problem,) = data.problems
    where = ".legion/repos" if damage == "list link" else f".legion/repos/{entry.parent.name}"
    assert problem.message.startswith(where)
    assert words in problem.message
    assert problem.fix == "Look at it"
    assert str(place.home) not in problem.message
    assert [item.name for item in data.projects] == ([] if damage == "list link" else ["blog"])


def test_a_run_outlives_its_guardian_and_the_seal_of_its_project(place: DashboardHome) -> None:
    shop = place.root.resolve() / "shop"
    place.run("form-1", "river", shop, "Build the card form")

    assert "river ─" in drawn(report(place))
    lines = drawn(report(place, by="project")).splitlines()
    row = next(index for index, line in enumerate(lines) if line.startswith("shop"))
    assert "Under work  river" in lines[row]
    assert lines[row + 3].strip() == "Folder has no .legion"


def test_a_project_must_be_a_sealed_folder_that_was_read(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ReportError, match="existing folder"):
        report(place, project=place.root / "missing").read()
    with pytest.raises(ReportError, match="No Guardian has read this project yet"):
        report(place, project=place.project("shop", listed=False)).read()
    # An open run lists its folder, also without `.legion`.
    unsealed = place.root.resolve() / "unsealed"
    unsealed.mkdir()
    place.run("form-1", "river", unsealed, "Build the card form")
    fake_git(monkeypatch, unsealed, unsealed)
    with pytest.raises(ReportError, match=r"no usable \.legion setup"):
        report(place, project=unsealed).read()


def keys(value: object) -> object:
    if isinstance(value, dict):
        return {name: keys(part) for name, part in value.items()}
    return [keys(value[0])] if isinstance(value, list) and value else type(value)


def test_json_has_the_fields_of_the_design_and_is_the_same_for_both_views(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = drawn_home(tmp_path)
    block = re.search(r"```json\n(.*?)```", DESIGN.read_text(encoding="utf-8"), re.DOTALL)
    assert block is not None
    expected = json.loads(block[1])
    data = read(place).model_dump(mode="json")
    assert keys({**data, "problems": []}) == keys(expected)
    assert data["runs"][0]["state"] == "running"
    assert (data["runs"][2]["project"], data["runs"][2]["title"]) == (None, "Compare three hosts")
    assert [item["conversations"] for item in data["guardians"][2:]] == [[], []]

    command = ["--home", str(place.home), "dashboard", "--json"]
    answers = []
    for extra in ([], ["--by", "project"], ["--project", str(tmp_path / "shop")]):
        assert run([*command, *extra]) == 0
        answers.append(answer(capsys.readouterr().out))
    for found in answers:
        del found["read_at"]
    assert answers[0] == answers[1]
    details = answers[2].pop("project")
    assert answers[2] == answers[0]
    assert (details["roadmap"]["goals"][0]["title"], details["letters"], details["backlog"]) == ("Open the spring shop", None, 0)


def test_html_is_one_page_that_loads_nothing_and_escapes_values(place: DashboardHome, capsys: pytest.CaptureFixture[str]) -> None:
    place.guardian("River")
    place.run("form-1", "river", None, "<script>alert(1)</script>", "Uses <b>")
    command = ["--home", str(place.home), "dashboard", "--html"]
    assert run(command) == 0
    page = capsys.readouterr().out
    assert page.startswith("<!DOCTYPE html>")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert not re.search(r"<script|<b>|<link|https?:|url\(", page)
    assert "#a79bff" not in page
    assert "#00cadd" in page
    assert run([*command, "--no-color"]) == 0
    assert "#00cadd" not in capsys.readouterr().out


def test_browser_command_explains_how_to_start_the_stopped_service(place: DashboardHome, capsys: pytest.CaptureFixture[str]) -> None:
    command = ["--home", str(place.home), "dashboard", "--browser"]
    assert run(command) == 1
    assert "service register" in capsys.readouterr().err
    for option in ("--html", "--json"):
        assert run([*command, option]) == 2
        assert "--browser cannot be combined" in capsys.readouterr().err


def test_browser_command_passes_the_initial_view_to_the_opener(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = place.project("shop")
    opener = Mock(return_value=True)
    monkeypatch.setattr(webbrowser, "open", opener)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    code, key = "dc-" + "b" * 64, "dv-" + "c" * 64
    monkeypatch.setattr(ServiceFolder, "held", lambda _: True)
    monkeypatch.setattr(ServiceFolder, "read", lambda _: state)

    def grant(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/dashboard/code"
        assert request.headers["Authorization"] == state.authorization
        return httpx.Response(200, json={"code": code, "key": key})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", grant)
    command = ["--home", str(place.home), "dashboard", "--browser"]
    project_id = read(place).projects[0].id
    for options, selection in (
        ([], {"by": ["project"]}),
        (["--by", "guardian"], {"by": ["guardian"]}),
        (["--by", "project"], {"by": ["project"]}),
        (["--project", str(project)], {"by": ["project"], "project": [project_id]}),
    ):
        assert run([*command, *options]) == 0
        url = urlsplit(opener.call_args.args[0])
        assert url.path == "/dashboard"
        assert not url.query
        assert parse_qs(url.fragment) == {"code": [code], **selection}
        assert key not in opener.call_args.args[0]
        assert capsys.readouterr() == ("", "")
    opener.return_value = False
    assert run(command) == 1
    assert "Could not open the default browser." in capsys.readouterr().err


@pytest.mark.integration
def test_the_command_prints_the_dashboard_of_a_home(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop", "Open the spring shop")
    place.chat("river", "Payment page", shop)
    place.run("form-1", "river", shop, "Build the card form", minutes=12)

    def legion(*options: str) -> str:
        command = [sys.executable, "-m", "legion.cli", "--home", str(place.home), "dashboard", *options]
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=60, check=True).stdout

    text = legion("--by", "project", "--width", "72")
    assert "Under work  River" in text
    assert "Letters: Not available, the Legion service is stopped" in text
    # The watching process of this run is the test, which lives.
    assert answer(legion("--json"))["runs"][0]["state"] == "running"
