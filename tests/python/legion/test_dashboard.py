# Dashboard facts, widgets, live navigation and command forms.
import asyncio
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from dataclasses import replace
from datetime import (
    UTC,
    date,
    datetime,
    timedelta,
)
from io import BytesIO, StringIO
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Any, cast, get_args
from unittest.mock import Mock
from urllib.parse import parse_qs, urlencode, urlsplit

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
    ListPiece,
    Renderer,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._box_grid import BoxGrid
from legion.console._page import Page as ConsolePage
from legion.console._page_reload import PageReload
from legion.console._widget_book import WidgetBook
from legion.core import _place
from legion.core import _files
from legion.core._home import dispatch_journal, repo_key, repository_notes_path
from legion.core._run import RunResult, TransferLimitError
from legion.core._strategy_models import MilestoneStage
from legion.host import _text_parts
from legion.host._api_models import FileQuery
from legion.host._dashboard_door import DashboardDoor
from legion.host._health import Health
from legion.host._host_client import HostClient
from legion.host._post_refusal import PostRefusalError
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp._context_view import read_context
from legion.mcp._paging import Page
from legion.reports._dashboard import DashboardGroup, DashboardReport
from legion.reports._dashboard_history import history_lines, history_rows
from legion.reports._dashboard_roadmap import CLOSING_STEPS
from legion.reports._limits_view import DashboardLimits, browser_limits
from legion.reports._report import ReportError
from legion.services.artifacts import _project_docs
from legion.services.artifacts._address import artifact_address
from legion.services.artifacts._packs import Packs
from legion.services.dashboard import _reader as dashboard_reader
from legion.services.dashboard._models import Dashboard, DashboardProject, ProjectDetails
from legion.services.dispatch import read_dispatches
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow
from legion.services.post.letters import (
    InboxListing,
    InboxReason,
    Mailbox,
    PostError,
)
from legion.services.sessions._reads import Reads
from legion.services.strategy._places import Places
from legion.services.strategy._read import closed_list
from legion.services.takeover.brief import takeover_brief
from legion.services.takeover.dispatches import dispatch_status
from prompt_toolkit.application import Application, get_app_session
from prompt_toolkit.input import PipeInput
from pydantic import SecretStr
from pygments.lexer import Lexer
from pygments.lexers import find_lexer_class, get_lexer_by_name
from rich.cells import cell_len
from starlette.requests import Request
from starlette.responses import Response
from strategy_fixtures import (
    SMALL_FOLDER,
    SMALL_GOAL,
    SMALL_MILESTONE,
    item,
    seed_small_request,
    write_json,
    write_tasks,
)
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


def report(place: DashboardHome, *, by: DashboardGroup = "project", project: Path | None = None) -> DashboardReport:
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


def drawn(source: DashboardReport, width: int = 104) -> str:
    return drawn_view(source.view(source.read()), width)


def drawn_view(view: View, width: int = 104) -> str:
    output = StringIO()
    Renderer(width=width, color=True).write(view, output, screen=True)
    return re.sub(r"\x1b\[[0-9;]*m", "", output.getvalue())


def browser_read(place: DashboardHome, address: str = "", *, status: int = 200) -> dict:
    with ThreadPoolExecutor() as worker:
        response = DashboardDoor(place.stores, place.inbox, worker, monotonic, limits_worker=worker, file_worker=worker).render(address)
    assert response.status_code == status
    return json.loads(bytes(response.body)) if status == 200 else {}


def test_history_page_reads_one_list_and_shows_only_the_opened_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    place = drawn_home(tmp_path)
    shop = tmp_path / "shop"
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "goals-2026").mkdir()
    (folder / "goals-2026/d001.md").write_bytes(b"## Old note\n\n<img> https://example.invalid\n")
    modern = "20260314-1553-goal-a.md"
    (folder / modern).write_text(
        '---\nlegion-history: 1\nkind: "goal"\nid: "'
        + GOAL
        + '"\ntitle: "Spring shop"\noutcome: "dropped"\nclosed: "'
        + local_time("2020-03-14T12:00")
        + '"\n---\n## Inside\n### Milestone: Shop\n> Private words\n',
        encoding="utf-8",
    )
    (folder / "goals-2026.md").write_text("| old | goal | Winter shop | - | 2020-01-04 | done | Old result | goals-2026/d001.md |\n", encoding="utf-8")
    real = Path.read_bytes
    opened: list[str] = []

    def read_bytes(path: Path) -> bytes:
        if path.is_relative_to(folder):
            opened.append(path.relative_to(folder).as_posix())
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    key = repo_key(shop)
    for address in (key, f"{key}/goals", f"{key}/backlog"):
        overview = browser_read(place, address)
        assert "history_count" not in overview["data"]["project"]
    assert modern not in opened
    opened.clear()

    address = f"{key}/history"
    listing = browser_read(place, address)
    assert sorted(opened) == [modern, "goals-2026.md"]
    assert listing["data"]["project"]["history_count"] == 2
    assert "Private words" not in json.dumps(listing)
    assert "history" not in listing["data"]["project"]

    book = DashboardPage(report(place), color=False).read(address)
    assert any(entry.id == f"project:{address}" and entry.badge.text == "2" for entry in book.entries)
    page = book.view(f"project:{address}")
    drawing = drawn_view(page)
    for text in ("├─ Saturday 14 March 2020", "├─ Saturday 4 January 2020", "◎ Spring shop", "◎ Winter shop", "removed", "1 milestone"):
        assert text in drawing
    assert drawing.index("Spring shop") < drawing.index("Winter shop")
    assert "Private words" not in drawing
    source = report(place)
    assert "Spring shop" not in drawn_view(source.view(source.read(place=key)))

    entry = f"{address}/goals-2026/d001.md"
    detail = browser_read(place, entry)
    assert "<img>" in json.dumps(detail)
    assert "Private words" not in json.dumps(detail)
    detail_book = DashboardPage(source, color=False).read(entry)
    grid = next(piece for piece in detail_book.view(f"project:{address}").pieces if isinstance(piece, BoxGrid))
    note = next(row.detail for column in grid.columns for box in column for row in box.rows if row.context == entry)
    assert note is not None
    assert "## Old note" in drawn_view(note)
    assert "<img> https://example.invalid" in drawn_view(note)
    assert "This file is no longer in the history." in json.dumps(browser_read(place, f"{address}/invented.md"))
    (folder / modern).write_text("---\nlegion-history: bad\n", encoding="utf-8")
    damaged = browser_read(place, f"{address}/{modern}")
    assert "not a history header" in json.dumps(damaged)
    assert "Winter shop" in json.dumps(damaged)
    (folder / "goals-2026/d001.md").unlink()
    missing = browser_read(place, entry)
    assert "the file is missing" in json.dumps(missing)
    assert "Winter shop" in json.dumps(missing)
    show_missing = DashboardPage(source, color=False).read(entry).view(f"project:{address}")
    assert "This old note cannot be opened here." in drawn_view(show_missing, 160)


def test_history_goal_reads_in_plain_words(place: DashboardHome) -> None:
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    name = "20260719-1000-goal-checkout.md"
    (folder / name).write_text(
        f'---\nlegion-history: 1\nkind: "goal"\nid: "{GOAL}"\ntitle: "Improve checkout"\noutcome: "done"\n'
        'closed: "2026-07-19T10:00:00Z"\nfinished: "2026-07-19T10:00:00Z"\nresult: "Orders get a receipt.\\nCustomers can track it."\n'
        'tracker: {"provider": "github", "id": "142"}\nfromBacklog: "20260101-100000-a001"\n'
        'customField: "Keep this text"\n---\n\n# Improve checkout\n\n'
        "## Owner's words\n> Show the order number.\n\n## Inside\n\n"
        '### Milestone: Receipt delivery\n- id: "20260501-100100-a001"\n- outcome: "done"\n- finished: "2026-07-18T10:20:30Z"\n- result: "The receipt arrives."\n'
        '> Try it on a phone.\n\n#### Task 1: Sign-up field\n- outcome: "done"\n- result: "The field accepts a saved address."\n> not recorded\n\n'
        '### Milestone: Old gallery\n- outcome: "dropped"\n- reason: "The new gallery is ready."\n> not recorded\n',
        encoding="utf-8",
    )
    address = f"{repo_key(shop)}/history"
    reading = browser_read(place, f"{address}/{name}")["display"]["history"]
    lines = reading["opened"]["lines"]
    assert [(line["kind"], line["title"], line["state"], line["notes"]) for line in lines if line.get("kind") in ("milestone", "task")] == [
        ("milestone", "Receipt delivery", "done", ["The receipt arrives."]),
        ("task", "Sign-up field", "done", ["The field accepts a saved address."]),
        ("milestone", "Old gallery", "removed", ["The new gallery is ready."]),
    ]
    assert [line.get("text") for line in lines].count("Result") == 1
    assert "Show the order number." in json.dumps(lines)
    assert "Try it on a phone." not in json.dumps(lines)
    assert "19 July 2026 at " in reading["rows"][0]["meta"]

    book = DashboardPage(report(place), color=False).read(f"{address}/{name}")
    [box] = [box for piece in book.view(f"project:{address}").pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column]
    [row] = box.rows
    assert row.detail is not None
    panel = drawn_view(row.detail)
    for label in (
        "Goal · done · " + datetime(2026, 7, 19, 10, tzinfo=UTC).astimezone().strftime("%H:%M"),
        "Result",
        "Orders get a receipt.",
        "Customers can track it.",
        "GitHub 142",
        "Came from the backlog",
        'customField: "Keep this text"',
        "Your words",
        "Receipt delivery · done",
        "18 July 2026 at 10:20:30 UTC",
        "1 Sign-up field · done",
        "Old gallery · removed",
        "Why it was removed",
        "The new gallery is ready.",
    ):
        assert label in panel
    assert panel.index("Result") < panel.index("Your words") < panel.index("Receipt delivery")
    assert panel.count("Improve checkout") == 1
    assert panel.count("Your words") == 2
    assert all(label not in panel for label in ("---", "legion-history", GOAL, "not recorded", "2026-07-19T10"))


def local_time(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def history_file(folder: Path, number: int, title: str, closed: str, finished: str = "") -> None:
    extra = f'finished: "{finished}"\n' if finished else ""
    header = f'kind: "goal"\nid: "{GOAL}"\ntitle: "{title}"\noutcome: "done"\n{extra}closed: "{closed}"'
    (folder / f"20200101-000{number}-goal-a.md").write_text(f"---\nlegion-history: 1\n{header}\n---\n", encoding="utf-8")


def test_history_days_follow_the_day_the_work_was_finished(tmp_path: Path) -> None:
    folder = tmp_path / ".legion/state/history"
    folder.mkdir(parents=True)
    for number, (title, finished, filed) in enumerate(
        [
            ("Just after midnight", "2020-12-30T00:05", "2021-01-05T12:00"),
            ("Just before midnight", "2020-12-29T23:55", "2020-12-30T10:00"),
            ("No valid finish time", "2020-02-30T12:00:00Z", "2020-12-29T12:00"),
            ("No finish time", "", "2020-12-29T11:00"),
            ("Seventh day", "2020-12-24T12:00", "2020-12-30T12:00"),
            ("Eighth day", "2020-12-23T12:00", "2020-12-30T12:00"),
            ("Filed late", "2020-12-20T12:00", "2020-12-30T12:00"),
            ("Last year", "2019-12-31T12:00", "2020-12-30T12:00"),
        ]
    ):
        history_file(folder, number, title, local_time(filed), local_time(finished) if finished and not finished.endswith("Z") else finished)
    (folder / "goals-2020.md").write_text("| old | goal | Older row | - | 2020-12-29 | done | Shipped | - |\n", encoding="utf-8")

    reading = closed_list(tmp_path)
    assert not reading.problems
    rows = history_rows(ProjectDetails.model_construct(id="shop", history=reading), date(2020, 12, 30), {})
    assert [row.tally for row in rows if row.day == "2020-12-29"] == ["23:55", "", "", ""]
    assert list(dict.fromkeys(row.day for row in rows if "week" in row.tags)) == ["2020-12-30", "2020-12-29", "2020-12-24"]
    assert [(row.group_label, row.title) for row in rows] == [
        ("Today", "Just after midnight"),
        ("Yesterday", "Just before midnight"),
        ("Yesterday", "No valid finish time"),
        ("Yesterday", "No finish time"),
        ("Yesterday", "Older row"),
        ("Thursday", "Seventh day"),
        ("Wednesday", "Eighth day"),
        ("Sunday", "Filed late"),
        ("Tuesday", "Last year"),
    ]


def test_history_week_uses_calendar_days_over_the_spring_clock_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def check() -> None:
        before = local_time("2020-03-29T02:59")
        after = local_time("2020-03-29T04:00")
        if datetime.fromisoformat(after) - datetime.fromisoformat(before) != timedelta(minutes=1):
            pytest.skip("The local clock does not spring forward at 03:00 on 29 March 2020")
        folder = tmp_path / ".legion/state/history"
        folder.mkdir(parents=True)
        history_file(folder, 1, "Before the jump", before, before)
        history_file(folder, 2, "After the jump", after, after)
        history_file(folder, 3, "One day too old", local_time("2020-03-28T23:59"))
        details = ProjectDetails.model_construct(id="shop", history=closed_list(tmp_path))
        after_jump, before_jump, saturday = history_rows(details, date(2020, 4, 4), {})
        assert after_jump.day == before_jump.day == "2020-03-29"
        assert "week" in after_jump.tags
        assert [after_jump.tally, before_jump.tally] == ["04:00", "02:59"]
        assert saturday.day == "2020-03-28"
        assert "week" not in saturday.tags

    tzset = getattr(time, "tzset", None)
    if tzset:
        try:
            with monkeypatch.context() as clock:
                clock.setenv("TZ", "EET-2EEST,M3.5.0/3,M10.5.0/4")
                tzset()
                check()
        finally:
            tzset()
    else:
        check()


def test_history_keeps_the_good_rows_beside_an_impossible_date(place: DashboardHome) -> None:
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    history_file(folder, 1, "Kept goal", local_time("2020-03-14T12:00"))
    history_file(folder, 2, "Impossible goal", "2026-02-30T12:00:00Z")
    (folder / "goals-2025.md").write_text(
        "| a | goal | Impossible row | - | 2025-13-45 | done | No | - |\n| b | goal | Kept row | - | 2020-01-04 | done | Yes | - |\n",
        encoding="utf-8",
    )
    address = f"{repo_key(shop)}/history"
    browser = json.dumps(browser_read(place, address))
    terminal = drawn_view(DashboardPage(report(place), color=False).read(address).view(f"project:{address}"))
    for drawing in (browser, terminal):
        assert "Kept goal" in drawing
        assert "Kept row" in drawing
        assert "Impossible" not in drawing
        assert "20200101-0002-goal-a.md" in drawing
        assert "goals-2025.md: line 1" in drawing


def test_history_text_changed_by_hand_is_still_shown() -> None:
    header = '---\r\nlegion-history: 1\r\nkind: "goal"\r\nresult: 7\r\ndescription: ["keep me"]\r\n---\r'
    assert [cell.text for cell in history_lines(header)] == ["result: 7", 'description: ["keep me"]']


@pytest.mark.integration
def test_live_history_keeps_failed_details_until_the_file_is_deleted(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    file = folder / "20260314-1553-goal-a.md"
    file.write_text(
        '---\nlegion-history: 1\nkind: "goal"\nid: "' + GOAL + '"\ntitle: "Catalogue"\noutcome: "done"\nclosed: "' + local_time("2020-03-14T12:00") + '"\n---\n> Prices are up to date.\n',
        encoding="utf-8",
    )
    (folder / "note.md").write_bytes(b"The same old note.\n")
    (folder / "goals-2026.md").write_text(
        "| end | goal | Receipts | - | 2020-01-04 | done | Signed at the end | - |\n"
        "| first | milestone | Second step | - | 2020-03-13 | done | Two | note.md |\n"
        "| second | milestone | First step | - | 2020-03-13 | done | One | note.md |\n",
        encoding="utf-8",
    )
    page = DashboardPage(report(place), color=False, interval=0.05)
    with terminal(monkeypatch, None, columns=96, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(words: str) -> None:
            def current() -> str:
                return "\n".join(shown(screen.getvalue(), 96, 30))

            try:
                eventually(lambda: words in " ".join(current().split()), words, timeout=10)
            except AssertionError as error:
                raise AssertionError(current()) from error

        def visit() -> None:
            try:
                see("Quiet shop")
                pipe.send_text("\x1b[B\r")
                see("History")
                pipe.send_text("\x1b[D" + "\x1b[B" * 5 + "\r")
                see("[Week 0]")
                pipe.send_text("\x1b[C")
                see("Saturday 14 March 2020")
                pipe.send_text("\r")
                see("Prices are up to date.")
                file.write_text("---\nlegion-history: broken\n", encoding="utf-8")
                see("History 3")
                see("Prices are up to date.")
                file.unlink()
                see("is no longer shown.")
                see("Receipts")
                pipe.send_text("\x1b[B" * 3 + "\r")
                see("Signed at the end")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def goal_panel(place: DashboardHome, shop: Path, goal: str = GOAL) -> View:
    book = DashboardPage(report(place), color=True).read(repo_key(shop))
    for piece in book.view(f"project:{repo_key(shop)}").pieces:
        if isinstance(piece, BoxGrid):
            for column in piece.columns:
                for box in column:
                    if box.id == f"goal:{goal}" and box.detail:
                        return box.detail
    return goals_preview(place, shop, f"goal:{goal}")


def goals_preview(place: DashboardHome, shop: Path, target: str, *, root: str = "") -> View:
    address = f"{repo_key(shop)}/goals"
    book = DashboardPage(report(place), color=False).read(f"{address}/{target}")
    for piece in book.view(f"project:{address}").pieces:
        if isinstance(piece, BoxGrid):
            for row in piece.columns[0][0].rows:
                if row.id == (root or target) and row.detail:
                    return row.detail
    raise AssertionError("Goal panel missing")


def test_dashboard_places_distinguish_an_unavailable_project_from_a_read_error(place: DashboardHome) -> None:
    shop = place.project("shop")
    key = repo_key(shop)

    def unavailable() -> InboxListing:
        raise OSError("Fixture reading failed")

    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(place.stores, unavailable, worker, monotonic, limits_worker=worker, file_worker=worker)
        assert door.render(f"{key}/goals").status_code == 500
        assert door.render(f"{key}/goals/extra").status_code == 404
        assert door.render(f"{key}/backlog/extra").status_code == 404

    place.run("shop-work", "river", shop, "Shop work")
    shop.rename(shop.with_name("moved-shop"))
    browser_read(place, key, status=404)
    book = DashboardPage(report(place), color=False).read(key)
    assert book.context == key
    assert all(entry.id != f"project:{key}" for entry in book.entries)
    place.change("UPDATE dispatches SET request = '{}' WHERE id = 'shop-work'")
    browser_read(place, f"{key}/goals", status=404)


@pytest.mark.parametrize("amount", [1, 3, 10])
def test_every_active_goal_is_visible(place: DashboardHome, amount: int) -> None:
    shop = place.project("shop")
    for number in range(amount):
        goal = f"20260501-100000-{number:04x}"
        milestone = f"20260501-100100-{number:04x}"
        folder = shop / ".legion/state/goals" / goal
        write_json(folder / "goal.json", item(goal, f"Goal {number}", "active"))
        write_json(folder / "milestones" / milestone / "milestone.json", item(milestone, f"Step {number}", "active", goalId=goal))

    printed = drawn(report(place, project=shop))
    assert all(f"Goal {number}" in printed and f"Step {number}" in printed for number in range(amount))
    assert [printed.index(f"Goal {number}") for number in range(amount)] == sorted(printed.index(f"Goal {number}") for number in range(amount))
    assert ("Also in work" in printed) is (amount > 3)


def test_goal_order_uses_owner_order_for_work_and_newest_pause_for_the_goals_page(place: DashboardHome) -> None:
    shop = place.project("shop")
    folder = shop / ".legion/state/goals"
    records = [
        ("First idea", "planned", {}),
        ("Older pause", "paused", {"pausedAt": "2026-05-01T10:00:00Z"}),
        ("Waiting goal", "waiting", {"waitingOn": "Review the layout."}),
        ("First active", "active", {}),
        ("Second active", "active", {}),
        ("Newer pause", "paused", {"pausedAt": "2026-05-02T10:00:00Z"}),
    ]
    ids = [f"20260501-100000-{n:04x}" for n in range(len(records))]
    for identifier, (title, state, extra) in zip(ids, records, strict=True):
        write_json(folder / identifier / "goal.json", item(identifier, title, state, **extra))
    write_json(folder / "order.json", [ids[4], *ids[:4], ids[-1]])

    address = f"{repo_key(shop)}/goals"
    data = report(place).read(place=address).data.project
    assert data is not None
    assert data.goals_in_work == [ids[4], ids[3], ids[2]]
    book = DashboardPage(report(place), color=False).read(address)
    goals = drawn_view(book.view(f"project:{address}"))
    assert re.findall(r"Second active|First active|Waiting goal|Newer pause|Older pause|First idea", goals) == [
        "Second active",
        "First active",
        "Waiting goal",
        "Newer pause",
        "Older pause",
        "First idea",
    ]
    assert "Review the layout." in goals

    for identifier in ids[2:5]:
        write_json(folder / identifier / "goal.json", item(identifier, "Finished work", "done"))
    fallback = drawn(report(place, project=shop))
    assert "No goal in work · 2 paused · 1 planned" in fallback
    assert "First idea" not in fallback
    assert "Also paused" not in fallback
    assert "more goal" not in fallback


def test_dashboard_prints_widgets_for_project_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = drawn_home(tmp_path)
    shop = tmp_path / "shop"
    place.launch("river", "Waiting for tests", shop, minutes=14 * 60, pid=os.getppid())
    place.run("untitled-run", "river", shop, None, state="lost")
    place.run("failed-run", "river", None, "Check the server", state="failed")
    place.letter(shop, "An unassigned project")
    place.letters[-1].destination = Mailbox(guardian="river")

    text = drawn(report(place, by="project"), 104)

    for word in ("active 14 hours ago", "Untitled run", "No project", "needs you", "Letter", "Waiting for tests", "Payment page"):
        assert word in text
    guardian_page = drawn_view(DashboardPage(report(place), color=True).read("").view("guardian:river"))
    assert guardian_page.count("River · Waiting for tests") == 1
    assert "Open chat" not in guardian_page
    assert "Open chat with" not in text


def test_the_page_of_one_project_shows_its_parts_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = drawn_home(tmp_path)
    shop = tmp_path / "shop"
    goal = shop / f".legion/state/goals/{GOAL}"
    milestone = goal / f"milestones/{MILESTONE}"
    write_json(goal / "goal.json", item(GOAL, "Open the spring shop", "active", description="Customers order online from March."))
    write_json(milestone / "milestone.json", item(MILESTONE, "Payment", "waiting", goalId=GOAL, description="Customers can pay by card.", waitingOn="Bank approval"))
    write_tasks(
        milestone,
        GOAL,
        MILESTONE,
        [
            ("1", "Card form", "active", None),
            ("2", "Receipts", "planned", None),
            ("11", "Old checkout", "dropped", None),
            ("3", "Prices", "done", None),
            ("4", "Refunds", "waiting", "Approval"),
            *((str(n), f"Planned {n}", "planned", None) for n in range(5, 11)),
        ],
    )
    description = "The page where a customer enters a card. " * 4 + "The end of the description."
    write_json(milestone / "tasks/1.json", item("1", "Card form", "active", goalId=GOAL, milestoneId=MILESTONE, description=description))
    other = "20260601-100200-a001"
    other_goal = shop / f".legion/state/goals/{other}"
    write_json(other_goal / "goal.json", item(other, "Second goal", "planned"))
    pickup = "20260601-100200-b001"
    other_milestone = other_goal / f"milestones/{pickup}"
    write_json(other_milestone / "milestone.json", item(pickup, "Pickup", "planned", goalId=other))
    write_tasks(other_milestone, other, pickup, [("1", "Pickup desk", "planned", None)])
    write_json(shop / ".legion/state/backlog/20260501-100200-c001.json", item("20260501-100200-c001", "Gift cards", "open", origin="owner", reason="later"))
    write_json(shop / ".legion/state/backlog/20260501-100200-c002.json", item("20260501-100200-c002", "Coupons", "planned", origin="owner", reason="next"))
    place.run("form-2", "stone", shop, None, state="failed", task_key=f"{MILESTONE}/1")

    source = report(place, project=shop)
    for n in range(3, 8):
        identifier = f"2026050{n}-100200-c001"
        write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, f"Backlog item {n}", "open", origin="owner", reason="later"))
    write_json(shop / ".legion/state/backlog/order.json", ["20260501-100200-c002", "20260501-100200-c001"])
    text = drawn(source, 72)

    for title in ("Needs you", "Now", "Payment", "Failed", "Card form", "Receipts"):
        assert title in text
    assert text.index("Needs you") < text.index("Now")
    assert text.index("Now") < text.index("Backlog")
    assert re.findall(r"Backlog item \d+", text) == ["Backlog item 7", "Backlog item 6", "Backlog item 5"]
    html = Renderer(width=100, color=True).html(source.view(source.read()))
    assert re.findall(r"Backlog item \d+", html) == ["Backlog item 7", "Backlog item 6", "Backlog item 5"]
    assert "Backlog item 4" not in html
    assert text.index("Milestone in work") < text.index("╭─ Goal")
    assert "Milestone in work" in text
    assert "Next milestones" not in text
    assert "Customers order online from March." in text
    assert "Customers can pay by card." not in text
    assert "1 of 10" in text
    assert "waiting · 1 of 10" in text
    assert "1 of 10 done · 1 active · 1 waiting" in text
    assert "○ Refunds" in text
    assert text.count("4 more") == 2
    assert "● Prices" in text
    for hidden in ("Planned 7", "Backlog item 4", "Old checkout"):
        assert hidden not in text
    assert "The page where a customer enters a card." in text
    assert "The end of the description." not in text
    assert "Compare three hosts" not in text
    assert "1 more goal" in text
    assert browser_read(place, repo_key(shop))["display"]["project"]["top"][-1]["footer"]["label"]["text"] == "7 backlog items · 1 more goal"
    reading = source.read()
    book = DashboardPage(report(place), color=False).read(repo_key(shop))
    assert "7 backlog items · 1 more goal" in drawn_view(book.view(f"project:{repo_key(shop)}"), 72)
    panels = {
        box.title.text: drawn_view(box.detail, 46) for piece in book.view(f"project:{repo_key(shop)}").pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column if box.detail
    }
    assert "Which card brands do we accept?" in panels["Inbox"]
    assert "Waiting 2 days" in panels["Inbox"]
    assert re.search(r"^Goal +0 of 1 milestones done$", panels["Goal"], re.MULTILINE)
    assert description in " ".join(panels["Milestone in work"].split())
    assert "3 Prices" in panels["Milestone in work"]
    assert "11 Old checkout" in panels["Milestone in work"]
    assert "Bank approval" in panels["Milestone in work"]
    assert "10 Planned 10" in panels["Milestone in work"]
    details = reading.data.project
    assert details is not None
    assert details.backlog == 7
    assert [entry.model_dump() for entry in details.backlog_items[:2]] == [
        {"id": "20260501-100200-c002", "title": "Coupons", "status": "planned", "reason": "next"},
        {"id": "20260501-100200-c001", "title": "Gift cards", "status": "open", "reason": "later"},
    ]
    assert details.milestone_history[GOAL].done == []
    assert [letter.first_line for letter in details.letters or []] == ["Which card brands do we accept?"]


def test_widget_borders_fit_long_and_wide_text(place: DashboardHome) -> None:
    shop = place.project("商店🐈" * 12, "Long names", "A wide milestone " + "商店🐈" * 11)
    later = "20260601-100200-b001"
    write_json(shop / f".legion/state/goals/{GOAL}/milestones/{later}/milestone.json", item(later, "Another wide milestone " + "商店🐈" * 11, "planned", goalId=GOAL))
    place.run("wide", "river", shop, "會議🐈👩‍💻" * 25, "稍後再見 " * 25)
    source = report(place, project=shop)
    for width in (160, 104, 90, 72, 50):
        text = drawn(source, width)
        assert all(cell_len(line) <= width for line in text.splitlines())
        assert text.count("╭") == text.count("╮") == text.count("╰") == text.count("╯")
        assert "會議🐈👩💻" in text
        if width <= 72:
            current = next(line for line in text.splitlines() if "A wide milestone" in line and "now" in line)
            upcoming = next(line for line in text.splitlines() if "Another wide milestone" in line)
            assert "…" in current
            assert "…" in upcoming
            assert "next" in upcoming


def test_dashboard_html_keeps_work_titles_bright_inside_borders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    source = report(drawn_home(tmp_path), project=tmp_path / "shop")
    page = Renderer(width=104, color=True).html(source.view(source.read()))
    title = re.search(r'<span class="(\w+)">Build the card form</span>', page)
    assert title is not None
    style = re.search(rf"\.{title[1]} \{{([^}}]+)\}}", page)
    assert style is not None
    assert "#e8eef6" in style[1]
    assert "font-weight: bold" in style[1]


def test_live_dashboard_reaches_goal_and_milestone_panels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = drawn_home(tmp_path)
    milestone = tmp_path / f"shop/.legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_tasks(milestone, GOAL, MILESTONE, [("1", "Prices", "done", None), ("2", "Card form", "active", None)])
    (milestone / "tasks/2.md").write_text("Keep <card> labels.\n\n**Show errors here.**", encoding="utf-8")
    write_json(
        milestone / "tasks/2.json",
        item("2", "Card form", "active", goalId=GOAL, milestoneId=MILESTONE, description="The page where a customer enters their card details."),
    )
    later = "20260601-100200-b001"
    write_json(tmp_path / f"shop/.legion/state/goals/{GOAL}/milestones/{later}/milestone.json", item(later, "Shipping", "planned", goalId=GOAL))
    page = DashboardPage(report(place), color=False, interval=0.1)
    with terminal(monkeypatch, None, columns=104, rows=34) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def current() -> list[str]:
            return shown(screen.getvalue(), 104, 34)

        def see(word: str) -> None:
            try:
                eventually(lambda: word in "\n".join(current()), word, timeout=5)
            except AssertionError:
                raise AssertionError("\n".join(current())) from None

        def visit() -> None:
            try:
                see("Build the card form")
                pipe.send_text("\x1b[B\r")
                see("1 of 2")
                pipe.send_text("\x1b[B" * 4)
                see("❯ Goal")
                board = current()
                pipe.send_text("\r")
                see("┃ Goal")
                see("card details.")
                assert any("┃ │" in line and "card details." in line for line in current())
                pipe.send_text("\x1b[B\x1b[B\x1b[B\r")
                see("┃ Task")
                see("**Show errors here.**")
                pipe.send_text("\x1b")
                see("┃ Goal")
                pipe.send_text("\x1b")
                see("❯ Goal")
                pipe.send_text("\x1b[C")
                see("❯ Payment")
                pipe.send_text("\x1b[C\r")
                see("┃ Shipping")
                pipe.send_text("\x1b\x1b[D\x1b[D")
                see("❯ Goal")
                pipe.send_text("\x1b[A\r")
                see("┃ Milestone")
                see("Goal · Open the spring shop")
                see("1 Prices")
                pipe.send_text("\x1b\x1b[A\x1b[A")
                see("❯ Now")
                pipe.send_text("\x1b[C")
                see("❯River · Payment page")  # The window stands above the runs, and the line between them is skipped.
                pipe.send_text("\x1b[B")
                see("❯■ Build the card form")
                before = current()
                assert next(line.index("Build the card form") for line in board if "Build the card form" in line) == next(
                    line.index("Build the card form") for line in before if "Build the card form" in line
                )
                assert "\n".join(before).count("❯") == 1
                pipe.send_text("\r")
                see("Given to codex-a")
                opened = current()
                edge = next(line.index("┃") for line in opened if "┃" in line)
                assert [line[:edge].replace("❯", " ").rstrip() for line in before[:-2]] == [line[:edge].rstrip() for line in opened[:-2]]
                pipe.send_text("\x1b")
                see("❯■ Build the card form")
                pipe.send_text("\x1b[C\r")
                see("┃ Task")
                pipe.send_text("\x1b")
                see("❯● Prices")
                pipe.send_text("\x1b[B")
                see("❯● Card form")
                pipe.send_text("\x1b[D\x1b[B")
                see("❯■ Build the card form")
                pipe.send_text("\x1b[B")
                see("❯⬡ Check the login fix")
                pipe.send_text("\x1b[C")
                see("❯● Prices")
                pipe.send_text("\x1b[B")
                see("❯● Card form")
                pipe.send_text("\r")
                see("┃ Task")
                # Saved in one step, as Legion does. A reading of a half-written file would close the details.
                _files.write_bytes(milestone / "tasks/2.json", json.dumps(item("2", "Card form", "done", goalId=GOAL, milestoneId=MILESTONE)).encode())
                eventually(lambda: any("done" in line.split("┃")[-1] for line in current() if "┃" in line), "the finished task", timeout=5)
                pipe.send_text("\x1b")
                see("❯● Card form")
                pipe.send_text("\x1b[D\x1b[D\x1b[B\x1b[B")
                see("❯ Milestone in work")
                pipe.send_text("\r")
                see("2 of 2")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def moving_goals(place: DashboardHome) -> tuple[Path, str]:
    shop = place.project("shop", "First goal")
    first = "20260501-110100-0001"
    write_json(shop / f".legion/state/goals/{GOAL}/milestones/{first}/milestone.json", item(first, "Catalogue", "active", goalId=GOAL))
    for number, title in enumerate(("Second goal", "Third goal", "Fourth goal"), 2):
        identifier = f"20260501-110000-{number:04x}"
        folder = shop / ".legion/state/goals" / identifier
        write_json(folder / "goal.json", item(identifier, title, "active"))
        if number == 4:
            milestone = folder / "milestones" / MILESTONE
            write_json(milestone / "milestone.json", item(MILESTONE, "Payment", "active", goalId=identifier))
            write_tasks(milestone, identifier, MILESTONE, [("1", "Card form", "active", None)])
    return shop, "20260501-110000-0003"


@pytest.mark.parametrize("nested", ["", "goal", "milestone"])
def test_an_open_goal_follows_its_place_on_the_terminal_page(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, nested: str) -> None:
    shop, goal = moving_goals(place)
    if nested:
        identifier = "20260501-100200-b002"
        folder = shop / f".legion/state/goals/{goal}/milestones/{identifier}"
        write_json(folder / "milestone.json", item(identifier, "Payment", "active", goalId=goal))
        write_tasks(folder, goal, identifier, [("1", "Refund form", "active", None)])
    page = DashboardPage(report(place), color=False, interval=0.05)
    with terminal(monkeypatch, None, columns=116, rows=36) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def current() -> str:
            return "\n".join(shown(screen.getvalue(), 116, 36))

        def see(word: str) -> None:
            eventually(lambda: word in current(), word, timeout=5)

        def visit() -> None:
            try:
                see("Quiet  shop")
                pipe.send_text("\x1b[B\r")
                see("Also in work")
                pipe.send_text("\x1b[B" * 4)
                if nested == "milestone":
                    pipe.send_text("\x1b[C\r")
                    see("┃ Milestone")
                    pipe.send_text("\x1b[B\r")
                else:
                    pipe.send_text("\r")
                    see("┃ Third goal")
                    if nested:
                        pipe.send_text("\x1b[B\x1b[B\r")
                title = "┃ Refund form" if nested else "┃ Third goal"
                see(title)
                place.run("form", "river", shop, "Build form", task_key=f"{MILESTONE}/1")
                eventually(lambda: re.search(r"│ +Third goal", current()) is not None, "Third goal moves to its row", timeout=5)
                assert title in current()
                place.change("DELETE FROM dispatches WHERE id = ?", "form")
                eventually(lambda: re.search(r"╭─ +Third goal", current()) is not None, "Third goal returns to its box", timeout=5)
                assert title in current()
                assert "no longer shown" not in current()
                if not nested:
                    pipe.send_text("\x1b")
                    see("❯ Third goal")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


@pytest.mark.parametrize("gone", ["task", "milestone", "goal"])
@pytest.mark.parametrize("via_milestone", [False, True])
def test_terminal_returns_to_the_remaining_panel_when_a_nested_task_disappears(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, gone: str, via_milestone: bool) -> None:
    shop = place.project("shop", "Spring shop", "Payment")
    goal = shop / f".legion/state/goals/{GOAL}"
    milestone = goal / f"milestones/{MILESTONE}"
    write_tasks(milestone, GOAL, MILESTONE, [("1", "Refund form", "active", None), ("2", "Other task", "active", None)])
    page = DashboardPage(report(place), color=False, interval=0.1)
    with terminal(monkeypatch, None, columns=116, rows=36) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def current() -> str:
            return "\n".join(shown(screen.getvalue(), 116, 36))

        def see(word: str) -> None:
            eventually(lambda: word in current(), word, timeout=5)

        def visit() -> None:
            try:
                see("Quiet  shop")
                pipe.send_text("\x1b[B\r")
                see("❯ Now")
                see("Refund form")
                pipe.send_text("\x1b[B" * 2)
                see("❯ Goal")
                see("Payment")
                pipe.send_text("\r")
                see("┃ Spring shop")
                if via_milestone:
                    pipe.send_text("\x1b[B\r")
                    see("┃ Milestone")
                else:
                    pipe.send_text("\x1b[B")
                pipe.send_text("\x1b[B\r")
                see("┃ Refund form")
                see("┃ Task 1 · Payment")
                if gone == "task":
                    _files.delete_file(milestone / "tasks/1.json")
                elif gone == "milestone":
                    write_json(milestone / "milestone.json", item(MILESTONE, "Payment", "dropped", goalId=GOAL))
                else:
                    write_json(goal / "goal.json", item(GOAL, "Spring shop", "done"))
                see("is no longer shown.")
                if gone == "goal":
                    assert "┃" not in current()
                elif via_milestone and gone == "task":
                    see("┃ Milestone")
                else:
                    see("┃ Spring shop")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def test_the_goal_footer_opens_the_goals_page(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop", "Open the spring shop", "Payment")
    assert "more goal" not in drawn(report(place, project=shop))
    assert browser_read(place, repo_key(shop))["display"]["project"]["top"][-1]["footer"]["target"] == f"project:{repo_key(shop)}/goals"
    other = "20260601-100200-a001"
    write_json(shop / f".legion/state/goals/{other}/goal.json", item(other, "Second goal", "planned"))
    page = DashboardPage(report(place), color=False, interval=0.1)
    with terminal(monkeypatch, None, columns=104, rows=34) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(word: str) -> None:
            eventually(lambda: word in "\n".join(shown(screen.getvalue(), 104, 34)), word, timeout=5)

        def visit() -> None:
            try:
                see("Quiet  shop")
                pipe.send_text("\x1b[B\r")
                see("1 more goal")  # The roadmap is read, not its placeholder.
                pipe.send_text("\x1b[B" * 2)
                pipe.send_text("\x1b[C")
                see("❯ Payment")
                pipe.send_text("\x1b[C")
                see("❯1 more goal")
                pipe.send_text("\r")
                see("[All 2]")
                pipe.send_text("\x1b[B\r")
                see("╭─ Second goal")
                pipe.send_text("\x1b")
                see("❯○ Second goal")
                pipe.send_text("\x1b")
                see("❯ shop")
                pipe.send_text("\x1b")
                see("❯ All work")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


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


@pytest.mark.parametrize(("status", "closed"), [("active", False), ("paused", True), ("planned", True)])
def test_earlier_milestones_need_a_unique_goal_title(tmp_path: Path, status: str, closed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    shop = tmp_path / "shop"
    source = report(drawn_home(tmp_path), project=shop)
    write_json(shop / f".legion/state/goals/{GOAL}/goal.json", item(GOAL, "Open the spring shop", status))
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
    assert details.milestone_history[GOAL].done == ["Catalogue"]
    assert "private" not in details.model_dump_json()
    assert "line 4" in details.milestone_history[GOAL].problems[0]
    second = "20260501-100300-a002"
    if closed:
        (history / "goals-2025.md").write_text("| c | goal | Open the spring shop | - | 2025-12-01 | done | private | - |\n", encoding="utf-8")
    else:
        write_json(shop / f".legion/state/goals/{second}/goal.json", item(second, "Open the spring shop", "planned"))
    ambiguous = source.read().data.project
    assert ambiguous is not None
    assert ambiguous.milestone_history[GOAL].done == []
    assert "not known" in ambiguous.milestone_history[GOAL].problems[0]


@pytest.mark.parametrize("damaged", [False, True])
def test_goal_panel_reads_history_for_archived_and_empty_goals(place: DashboardHome, damaged: bool, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop", "Shop goal", "Payment")
    state = shop / ".legion/state"
    archived, empty = "20260501-110000-a001", "20260501-120000-a002"
    write_json(state / f"goals/{archived}/goal.json", item(archived, "Simplify the shop", "paused"))
    write_json(state / f"goals/{empty}/goal.json", item(empty, "Open another shop", "planned"))
    history = state / "history/goals-2026.md"
    history.parent.mkdir()
    history.write_text(
        "| a | milestone | Simplify checkout | Simplify the shop | 2026-01-01 | done | shipped | - |\n"
        "| b | milestone | One order form | Simplify the shop | 2026-01-02 | done | shipped | - |\n" + ("| damaged |\n" if damaged else ""),
        encoding="utf-8",
    )
    notice = "Earlier milestones · Not known" if damaged else "No milestones yet"
    reads = []
    for name in ("read_text", "read_bytes"):

        def watch_read(path: Path, *args: Any, read: Any = getattr(Path, name), **options: Any) -> Any:
            if path == history:
                reads.append(path)
            return read(path, *args, **options)

        monkeypatch.setattr(Path, name, watch_read)
    panel = drawn_view(goals_preview(place, shop, f"goal:{archived}"), 70)
    assert reads == [history]
    assert all(name in panel for name in ("Simplify the shop", "Simplify checkout", "One order form"))
    assert notice in drawn_view(goal_panel(place, shop, empty), 70)
    browser = browser_read(place, repo_key(shop))
    goals = browser["display"]["project"]["goals"]
    assert [step["label"]["text"] for step in goals[archived]["steps"]] == ["Simplify checkout", "One order form"]
    empty_view = goals[empty]
    assert notice in [empty_view.get("badge", {}).get("text"), *(note["text"] for note in empty_view.get("notes", []))]
    assert "Earlier milestones are found" not in panel
    assert "Earlier milestones are found" not in json.dumps(goals)
    assert "goal" not in goals[archived]
    assert "detail" not in goals[archived]["steps"][0]
    cli = ["--home", str(place.home), "dashboard", "--json", "--project", str(shop)]
    assert run(cli) == 0
    found = answer(capsys.readouterr().out)["project"]["milestone_history"]
    assert found == browser["data"]["project"]["milestone_history"]
    assert found[archived]["done"] == ["Simplify checkout", "One order form"]
    assert found[empty]["done"] == []
    assert bool(found[empty]["problems"]) is damaged


@pytest.mark.parametrize("width", [32, 66])
@pytest.mark.parametrize("last_is_current", [False, True])
def test_goal_panel_timeline_connects_wrapped_rows(place: DashboardHome, width: int, last_is_current: bool) -> None:
    shop = place.project("shop", "Shop goal", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones"
    description = "Customers can pay by card and receive their receipt right away."
    write_json(folder / MILESTONE / "milestone.json", item(MILESTONE, "Payment", "done" if last_is_current else "active", goalId=GOAL, description=description))
    write_json(
        folder / MILESTONE / "tasks/1.json",
        item("1", "Card form", "active", goalId=GOAL, milestoneId=MILESTONE, description="Enter the card details and confirm the order before leaving the page."),
    )
    later = "20260501-110100-b002"
    shipping = "Show the delivery options and let the customer choose a time."
    write_json(folder / later / "milestone.json", item(later, "Shipping", "active" if last_is_current else "planned", goalId=GOAL, description=shipping))
    write_tasks(folder / later, GOAL, later, [("1", "Delivery time", "active", None)])
    lines = Renderer(width=width, color=True).screen_lines(goal_panel(place, shop))
    start = next(i for i, line in enumerate(lines) if "Payment" in line.plain)
    end = next(i for i, line in enumerate(lines) if "Shipping" in line.plain)
    between = lines[start + 1 : end]
    assert " ".join(line.plain[1:].strip() for line in between).startswith(description)
    assert between[0].plain.startswith("│  Customers")
    assert any(line.plain == "│" for line in between)
    assert all(line.plain.startswith("│") and any(span.start == 0 and span.style == "line" for span in line.spans) for line in between)
    assert any(re.search(r"^│ +1 Card form +active$", line.plain) for line in between)
    after = lines[end + 1 :]
    assert " ".join(line.plain.strip() for line in after).startswith(shipping)
    assert any(re.search(r"^ +1 Delivery time +active$", line.plain) for line in after)
    assert all(line.plain.strip() and not line.plain.startswith("│") for line in after)
    assert max(line.cell_len for line in lines) <= width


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


def test_live_dashboard_reaches_the_last_project_and_its_widgets(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    for number in range(40):
        shop = place.project(f"shop-{number:02}")
        place.run(f"run-{number}", "river", shop, "會議🐈❤️" * 18, minutes=number)
    release = Event()

    def inbox() -> InboxListing:
        eventually(release.is_set, "the driver saw the loading screen", timeout=5)
        return place.inbox()

    page = DashboardPage(DashboardReport(place.stores, inbox), color=False, interval=30)
    with terminal(monkeypatch, None, columns=50, rows=20) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(text: str) -> None:
            eventually(lambda: text in "\n".join(shown(screen.getvalue(), 50, 20)), text, timeout=5)

        def visit() -> None:
            try:
                see("Loading…")
                assert "All work" not in screen.getvalue()
                assert "[Enter] Open" not in screen.getvalue()
                release.set()
                see("❯ All work")
                pipe.send_text("\x1b[6~" * 4)
                see("❯ River")
                pipe.send_text("\x1b[A\r")
                see("╭─ ❯ Now")
                see("  shop-39")
                pipe.send_text("\x1b[C\r")
                see("Given to codex-a")
                see("會議🐈??")
                pipe.send_text("\x1b")
                see("❯■")
                pipe.send_text("\x1b")
                see("❯ All work")
            finally:
                release.set()
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def test_live_dashboard_refreshes_and_reports_partial_failures(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    shop = place.project("shop")
    first = place.launch("river", "Payment page", shop)
    question = place.chat("river", "Release page", shop, minutes=2)
    place.handoff(question.id, "- shop: Which cards should we accept?")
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
        with terminal(monkeypatch, None, columns=100, rows=34) as screen, ThreadPoolExecutor(max_workers=1) as driver:
            pipe = cast(PipeInput, get_app_session().input)

            def current() -> str:
                return "\n".join(shown(screen.getvalue(), 100, 34))

            def visit() -> None:
                try:
                    eventually(lambda: "╭─ shop" in current(), "All work with shop", timeout=5)
                    pipe.send_text("\x1b[B\r\x1b[B")
                    eventually(lambda: "╭─ ❯ Now" in current() and "No goal in work" in current(), "project loaded", timeout=5)
                    pipe.send_text("\x1b[C\r")
                    eventually(lambda: "Conversation" in current() and "Last activity" in current(), "first conversation open", timeout=5)
                    output = len(screen.getvalue())
                    count = len(calls)
                    # The page pauses ten times as long as its last read took, so three reads need the full wait.
                    eventually(lambda: len(calls) >= count + 3, "repeated unchanged reads")
                    assert not re.sub(r"\x1b\[[?0-9;]*[A-Za-z]", "", screen.getvalue()[output:]).strip()
                    assert "Conversation" in current()
                    assert "Payment page" in current()
                    place.stores.sessions.delete(first.session_id)
                    eventually(lambda: "is no longer shown." in current() and "Last activity" not in current(), "removed conversation panel closed", timeout=5)
                    pipe.send_text("x")
                    eventually(lambda: "is no longer shown." not in current(), "notice clears on the next key", timeout=5)
                    unavailable.set()
                    eventually(lambda: "Fixture Inbox unavailable" in current() and "1 needs you" in current(), "partial failure", timeout=5)
                    assert "Read failed." not in current()
                    unavailable.clear()
                    eventually(lambda: "1 needs you" in current() and "Fixture Inbox unavailable" not in current(), "Inbox recovered", timeout=5)
                    failed.set()
                    eventually(lambda: "Read failed." in current(), "whole read failed", timeout=5)
                    assert "Letter in shop" in current()
                    failed.clear()
                    eventually(lambda: "Read failed." not in current(), "whole read recovered", timeout=5)
                    closing.set()
                    eventually(started.is_set, "read blocked in Inbox", timeout=5)
                    pipe.send_text("\x1b")
                    eventually(lambda: "❯ All work" in current(), "back during a read", timeout=5)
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


def test_live_dashboard_keeps_read_failure_above_scrolled_work_and_details(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    shop = place.project("shop")
    for number in range(24):
        place.run(f"run-{number}", "river", shop, f"Long board entry {number:02}", minutes=number)
    failing = Event()

    def inbox() -> InboxListing:
        if failing.is_set():
            raise OSError("Fixture report failed")
        return place.inbox()

    size = [80, 24]
    page = DashboardPage(DashboardReport(place.stores, inbox), color=False, interval=0.05)
    with terminal(monkeypatch, None, size=size) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def current() -> list[str]:
            return shown(screen.getvalue(), *size)

        def see(word: str) -> None:
            eventually(lambda: word in "\n".join(current()), word, timeout=5)

        def visit() -> None:
            try:
                see("Now")
                assert "to close" not in "\n".join(current())
                pipe.send_text("\x1b[B\r")
                see("❯ Now")
                pipe.send_text("\x1b[C" + "\x1b[B" * 19)
                see("❯■ Long board entry 04")
                assert "Long board entry 23" not in "\n".join(current())
                failing.set()
                see("Read failed.")
                pipe.send_text("\r")
                see("Given to codex-a")
                size[0] = 72
                pipe.send_text("\x1b[B")
                see("[Esc] Close")
                eventually(lambda: any(line.startswith("Read failed.") for line in current()), "notice above narrow details", timeout=5)
                assert "Long board entry 04" in "\n".join(current())
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


@pytest.mark.parametrize("child_page", [False, True])
def test_live_dashboard_reopens_a_quiet_project_during_an_overview_read(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, child_page: bool) -> None:
    place.guardian("River")
    garden = place.project("garden", "Grow a garden", "Sensors")
    milestone = garden / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}/milestone.json"
    write_json(milestone, item(MILESTONE, "Sensors", "waiting", goalId=GOAL, waitingOn="Parts"))
    block = Event()
    started = Event()
    release = Event()
    finished = Event()

    page = DashboardPage(report(place), color=False, interval=0.1)
    read_book = page.read

    def hold_overview(project_id: str = "") -> WidgetBook:
        if not project_id and block.is_set():
            started.set()
            assert release.wait(timeout=5)
            finished.set()
        return read_book(project_id)

    monkeypatch.setattr(page, "read", hold_overview)
    with terminal(monkeypatch, None, columns=72, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def current() -> str:
            return "\n".join(shown(screen.getvalue(), 72, 24))

        def see(word: str) -> None:
            eventually(lambda: word in current(), word, timeout=5)

        def visit() -> None:
            try:
                see("Quiet  garden")
                pipe.send_text("\x1b[B\r")
                see("Parts")
                pipe.send_text("\x1b[B\x1b[B\r")
                see("◉  Sensors")
                pipe.send_text("\x1b")
                see("❯ Goal")
                pipe.send_text("\x1b[D" + "\x1b[B" * 6 + "\r")  # Goals, Backlog, Documents, Artifacts, History, then River.
                see("Accounts at work")
                # Block the overview read after the project has loaded, then reopen the same project.
                pipe.send_text("\x1b")
                see("❯ All work")
                pipe.send_text("\x1b[B\r")
                see("Parts")
                block.set()
                pipe.send_text("\x1b")
                eventually(started.is_set, "read held in Inbox", timeout=5)
                see("❯ All work")
                pipe.send_text("\x1b[B\r")
                if child_page:
                    pipe.send_text("\x1b[D\x1b[B\r")
                    see("garden › Goals")
                else:
                    pipe.send_text("\x1b[B\x1b[B\r")
                    see("[Esc] Close")
                block.clear()
                next_id = "20260601-100100-b001"
                write_json(milestone, item(MILESTONE, "Sensors", "done", goalId=GOAL))
                write_json(milestone.parents[1] / next_id / "milestone.json", item(next_id, "Sensors fitted", "active", goalId=GOAL))
                release.set()
                eventually(finished.is_set, "held read returned", timeout=5)
                if child_page:
                    see("1 of 2 milestones")
                    pipe.send_text("\r")
                    see("Sensors fitted")
                else:
                    see("1 of 2 milestones done")
                    # The completed milestone's five steps fill the first screen.
                    pipe.send_text("\x1b[6~")
                    see("◉  Sensors fitted")
            finally:
                release.set()
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def test_only_a_matching_goals_read_closes_a_finished_goal_panel(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop", "Spring shop", "Payment")
    key = repo_key(shop)
    page = DashboardPage(report(place), color=False, interval=0.05)
    read_book = page.read
    arm, started, released, matching, continue_read = (Event() for _ in range(5))

    def hold(address: str) -> WidgetBook:
        if address == key and arm.is_set():
            started.set()
            assert released.wait(timeout=5)
        if address == f"{key}/goals/goal:{GOAL}":
            matching.set()
            assert continue_read.wait(timeout=5)
        return read_book(address)

    monkeypatch.setattr(page, "read", hold)
    with terminal(monkeypatch, None, columns=104, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def current() -> str:
            return "\n".join(shown(screen.getvalue(), 104, 30))

        def see(word: str) -> None:
            eventually(lambda: word in current(), word, timeout=5)

        def visit() -> None:
            try:
                see("Quiet  shop")
                pipe.send_text("\x1b[B\r")
                see("Milestone in work")
                arm.set()
                eventually(started.is_set, "project read held", timeout=5)
                write_json(shop / f".legion/state/goals/{GOAL}/goal.json", item(GOAL, "Spring shop", "done"))
                pipe.send_text("\x1b[B\x1b[B\x1b[C\x1b[C\r")
                see("[All 1]")
                pipe.send_text("\r")
                see("╭─ Spring shop")
                released.set()
                eventually(matching.is_set, "Goals read requested", timeout=5)
                assert "╭─ Spring shop" in current()
                assert "no longer shown" not in current()
                continue_read.set()
                see("No open goals")
                see('"Spring shop" is no longer shown.')
                assert "shop › Goals" in current()
            finally:
                released.set()
                continue_read.set()
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def test_live_dashboard_waits_for_a_busy_journal_with_run_details_open(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("form-1", "river", shop, "Build the card form")
    watch_read = Event()
    started = Event()
    finished = Event()
    failures: list[Exception] = []

    def read_journal(*args, **kwargs):
        if not watch_read.is_set():
            return read_dispatches(*args, **kwargs)
        started.set()
        try:
            return read_dispatches(*args, **kwargs)
        except Exception as error:
            failures.append(error)
            raise
        finally:
            finished.set()

    monkeypatch.setattr(dashboard_reader, "read_dispatches", read_journal)
    page = DashboardPage(DashboardReport(place.stores, place.inbox), color=False, interval=0.05)
    with terminal(monkeypatch, None, columns=104, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(word: str) -> None:
            eventually(lambda: word in "\n".join(shown(screen.getvalue(), 104, 24)), word, timeout=5)

        def visit() -> None:
            try:
                see("╭─ shop")
                pipe.send_text("\x1b[B\r")
                see("No goal in work")
                pipe.send_text("\x1b[C\r")
                see("Given to codex-a")
                with closing(sqlite3.connect(dispatch_journal(place.home))) as connection:
                    connection.execute("BEGIN EXCLUSIVE")
                    watch_read.set()
                    # A read just before the lock can spend a second waiting, then delay the next one by ten times its duration.
                    eventually(started.is_set, "a read started while the journal was held", timeout=20)
                    assert not finished.wait(timeout=0.25), failures  # wait-ok: hold the journal across a scheduled read, within its one-second limit
                    watch_read.clear()
                    connection.rollback()
                eventually(finished.is_set, "read finished after the journal was released", timeout=5)
                assert not failures
                see("Given to codex-a")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


@pytest.mark.parametrize(("goal", "backlog"), [("", "No open items"), ("Open the shop", "No open items"), ("", "Not known")])
def test_empty_project_widgets_say_they_are_empty(place: DashboardHome, goal: str, backlog: str) -> None:
    shop = place.project("shop", goal)
    if backlog == "Not known":
        write_json(shop / ".legion/state/backlog/20260501-100200-c001.json", {})
    text = drawn(report(place, project=shop))
    assert "No work" in text
    assert "Nothing needs you" in text
    address = f"{repo_key(shop)}/backlog"
    book = DashboardPage(report(place), color=False).read(address)
    assert backlog in drawn_view(book.view(f"project:{address}"))
    assert "Goal" in text
    assert "Milestone in work" in text
    assert "0 of 0 milestones done" not in text
    assert re.search(r"│ None +│", text)
    assert (goal in text) if goal else "No goal in work · 0 paused · 0 planned" in text


def test_plan_can_review_a_commit(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("plan-1", "river", shop, "Decide how filters work", mode="review", kind="plan")
    place.run("old-1", "river", shop, "Existing work")
    place.run("old-2", "river", shop, "Unused title")
    place.run("old-3", "river", shop, "Overdue work", minutes=12, expected=10)
    place.change("UPDATE dispatches SET request = json_remove(request, '$.kind') WHERE id LIKE 'old-%'")
    place.change("UPDATE dispatches SET request = json_remove(request, '$.task') WHERE id = 'old-2'")

    text = drawn(report(place, project=shop))
    assert any("Decide how filters work" in line and "Plan" in line for line in text.splitlines())
    assert any("Existing work" in line and "Work" in line for line in text.splitlines())
    assert any("Untitled run" in line and "Work" in line for line in text.splitlines())
    assert "In progress" not in text
    overdue = browser_read(place, repo_key(shop))["display"]["work"]["run:old-3"]
    assert (overdue["kindNote"], overdue["kindColor"]) == ("Work", "muted")
    assert (overdue["label"], overdue["color"]) == ("12 min, planned 10 !", "low")


@pytest.mark.parametrize(
    ("words", "under_work", "options"),
    [
        ("Starting", True, {"state": "starting"}),
        ("Build 12 min", True, {"minutes": 12}),
        ("Check 12 min", True, {"minutes": 12, "mode": "review", "kind": "check"}),
        ("Build 12 min", True, {"minutes": 12, "expected": 30}),
        ("Build 12 min, planned 10", True, {"minutes": 12, "expected": 10}),
        ("Check 12 min, planned 10", True, {"minutes": 12, "expected": 10, "mode": "review", "kind": "check"}),
        ("Build 26 min, planned 25", True, {"minutes": 25.01, "expected": 25}),
        ("Starting 12 min, planned 10", True, {"state": "starting", "minutes": 12, "expected": 10, "claim_seconds": 3600}),
        ("Did not start", False, {"state": "starting", "minutes": 12}),
        ("No watcher", False, {"watched": False}),
        ("Finished", False, {"state": "done"}),
        ("Failed", False, {"state": "failed"}),
        ("Stopped", False, {"state": "stopped"}),
        ("Lost", False, {"state": "lost"}),
    ],
)
def test_the_words_of_a_run_and_whether_it_counts(place: DashboardHome, words: str, under_work: bool, options: dict) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("form-1", "river", shop, "Build the card form", **options)
    before = dispatch_journal(place.home).read_bytes()

    assert project(read(place), "shop").under_work is under_work
    ended = options.get("state")
    card_state = ended if ended in ("failed", "stopped", "lost") else words
    for by in VIEWS:
        text = drawn(report(place, by=by))
        assert "Build the card form" in text
        assert card_state in text
        assert "not closed" not in text
    project_text = drawn(report(place, project=shop))
    assert words in project_text
    assert "not closed" not in project_text
    assert dispatch_journal(place.home).read_bytes() == before


def test_a_long_run_shows_its_plan_on_narrow_cards_and_in_the_browser(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("form-1", "river", shop, "Build the card form", minutes=31, expected=25)

    narrow = drawn(report(place), 36)
    assert "Build 31 min, planned 25" in narrow
    shown = browser_read(place)
    label = shown["display"]["work"]["run:form-1"]
    assert (label["label"], label["color"], label["state"]) == ("Build 31 min, planned 25 !", "low", "Build")
    assert shown["data"]["runs"][0]["state"] == "overdue"
    place.run("form-2", "river", shop, "Receipts", minutes=15001, expected=15000)
    lines = drawn(report(place), 28).splitlines()
    assert "Build 15001 min, planned 15000" in " ".join(line.strip("│ ") for line in lines)
    assert any("■ Receipts" in line for line in lines)


@pytest.mark.parametrize(
    ("run_state", "badge", "model", "effort", "label"),
    [
        ("running", "Running", "fixture-5.6", None, "fixture-5.6"),
        ("done", "Finished", "fixture-5.6", "high", "fixture-5.6, high"),
        ("failed", "Failed", None, "medium", "Default of the account, medium"),
    ],
)
def test_terminal_run_detail_puts_description_first_and_shows_lifecycle(place: DashboardHome, run_state: str, badge: str, model: str | None, effort: str | None, label: str) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("form", "river", shop, "Build the form", state=run_state, model=model, effort=effort, expected=5)
    if effort is None:
        place.change("UPDATE dispatches SET request = json_remove(request, '$.effort') WHERE id = 'form'")
    if run_state == "failed":
        place.change("UPDATE dispatches SET started_at = NULL WHERE id = 'form'")
    source = report(place, project=shop)
    view = source.view(source.read())
    row = next(row for piece in view.pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column for row in box.rows if row.id == "run:form")
    assert row.detail is not None
    panel = drawn_view(row.detail)
    words = [f" · {label} · {badge}", "Build the form", "Customers need it.", "Progress", "Given to codex-a", "Guardian", "Belongs to"]
    positions = [panel.index(word) for word in words]
    assert positions == sorted(positions)
    if run_state != "running":
        assert "Took " in panel
        assert " · 5 expected" in panel
        assert ("River reads the result · next" in panel) is (run_state == "done")
        assert "Expected end" not in panel
    else:
        assert "Running since" in panel
        assert "Expected end" in panel


def test_a_conversation_that_read_two_projects_marks_both(place: DashboardHome) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    place.project("garden")
    place.launch("river", "Fitting the form", shop, blog)

    data = read(place)

    assert {item.name: item.under_work for item in data.projects} == {"shop": True, "blog": True, "garden": False}
    text = drawn(report(place))
    assert "╭─ blog" in text
    assert "╭─ shop" in text
    assert text.count("Fitting the form") == 2


@pytest.mark.parametrize("first_closed", [False, True])
def test_a_new_conversation_of_an_old_session_has_only_its_own_projects(place: DashboardHome, first_closed: bool) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    session = place.chat("river", "Payment page", shop, minutes=70 if first_closed else 5)
    place.chat("river", "Payment page", blog, session=session)
    place.handoff(session.id, "- Which cards should we accept?")

    data = read(place)

    assert {tuple(chat.projects) for chat in data.guardians[0].conversations} == ({(blog,)} if first_closed else {(shop,), (blog,)})
    assert [project(data, name).under_work for name in ("shop", "blog")] == [False, False]
    (need,) = data.needs
    assert (need.text, need.project) == ("Which cards should we accept?", repo_key(blog) if first_closed else None)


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
    assert "Quiet  Stone" in text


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


def test_overview_and_project_use_the_same_roadmap_order(place: DashboardHome) -> None:
    shop = place.project("shop", "Second", "Payment")
    first = "20260101-100000-a000"
    folder = shop / ".legion/state/goals"
    write_json(folder / first / "goal.json", item(first, "First", "waiting", waitingOn="owner"))
    first_milestone = folder / first / "milestones" / MILESTONE / "milestone.json"
    write_json(first_milestone, item(MILESTONE, "Catalogue", "waiting", goalId=first, waitingOn="owner"))
    overview = project(read(place), "shop")
    box = browser_read(place, repo_key(shop))["display"]["project"]["milestone"]
    assert (overview.goal, overview.milestone) == ("First", "Catalogue")
    assert [row["label"]["text"] for row in box["rows"]] == ["Catalogue", "Payment"]
    write_json(first_milestone, item(MILESTONE, "Catalogue", "planned", goalId=first))
    write_json(folder / GOAL / "goal.json", item(GOAL, "Second", "planned"))
    assert (project(read(place), "shop").goal, project(read(place), "shop").milestone) == ("Second", "Payment")
    write_json(folder / GOAL / "milestones" / MILESTONE / "milestone.json", item(MILESTONE, "Payment", "planned", goalId=GOAL))
    assert (project(read(place), "shop").goal, project(read(place), "shop").milestone) == ("First", None)


def test_the_takeover_goal_leads_without_a_linked_member(place: DashboardHome) -> None:
    shop = place.project("shop", "First idea")
    second = "20260501-110000-a002"
    folder = shop / ".legion/state/goals" / second
    write_json(folder / "goal.json", item(second, "Actionable", "active"))
    write_json(folder / "milestones" / MILESTONE / "milestone.json", item(MILESTONE, "Payment", "active", goalId=second))

    overview = project(read(place), "shop")
    assert (overview.goal, overview.milestone) == ("Actionable", "Payment")
    details = report(place, project=shop).read().data.project
    assert details is not None
    assert details.goals_in_work == [second, GOAL]


def test_each_goal_uses_its_newest_linked_run(place: DashboardHome) -> None:
    shop = place.project("shop", "Lead goal", "Payment")
    second = "20260501-110000-a002"
    folder = shop / ".legion/state/goals" / second
    write_json(folder / "goal.json", item(second, "Second goal", "active"))
    for identifier, title, status in [("20260501-110100-a002", "Older task", "active"), ("20260501-110200-a002", "Newest task", "planned")]:
        parent = folder / "milestones" / identifier
        write_json(parent / "milestone.json", item(identifier, title, status, goalId=second))
        write_tasks(parent, second, identifier, [("1", title, "done" if status == "planned" else "active", None)])
    lead = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_tasks(lead, GOAL, MILESTONE, [("1", "Leading task", "active", None)])
    place.run("old", "river", shop, "Older task", minutes=5, task_key="20260501-110100-a002/1")
    place.run("next", "river", shop, "Newest task", minutes=3, task_key="20260501-110200-a002/1")
    place.run("lead", "river", shop, "Leading task", minutes=1, task_key=f"{MILESTONE}/1")

    shown = browser_read(place, repo_key(shop))["display"]["project"]
    assert list(shown["goals"]) == [GOAL, second]
    assert [step["label"]["text"] for step in shown["goals"][second]["steps"] if step.get("stage") == "current"] == ["Newest task"]


@pytest.mark.parametrize("newest", [None, "planned", "done", "missing", "missing task"])
def test_current_work_agrees_across_dashboard_forms(place: DashboardHome, newest: str | None, capsys: pytest.CaptureFixture[str]) -> None:
    shop = place.project("shop", "Unstaffed goal")
    write_json(shop / f".legion/state/goals/{GOAL}/goal.json", item(GOAL, "Unstaffed goal", "planned"))
    place.guardian("River")
    fallback_goal, fallback_milestone = "20260501-110000-a001", "20260501-110100-b001"
    run_goal, run_milestone = "20260501-120000-a001", "20260501-120100-b001"
    goals = shop / ".legion/state/goals"
    write_json(goals / fallback_goal / "goal.json", item(fallback_goal, "Shop goal", "active"))
    fallback = goals / fallback_goal / "milestones" / fallback_milestone
    write_json(fallback / "milestone.json", item(fallback_milestone, "Payment", "active", goalId=fallback_goal))
    write_tasks(fallback, fallback_goal, fallback_milestone, [("1", "Old task", "active", None)])
    write_json(goals / run_goal / "goal.json", item(run_goal, "Repair goal", "active"))
    target = goals / run_goal / "milestones" / run_milestone
    if newest is not None:
        place.run("old", "river", shop, "Old task", minutes=5, task_key=f"{fallback_milestone}/1")
        place.run("new", "river", shop, "New task", minutes=1, task_key=f"{run_milestone}/1")
    if newest not in (None, "missing"):
        write_json(target / "milestone.json", item(run_milestone, "Self repair", "done" if newest == "done" else "planned", goalId=run_goal))
        if newest != "missing task":
            write_tasks(target, run_goal, run_milestone, [("1", "New task", "active", None)])
    expected = ("Repair goal", "Self repair") if newest == "planned" else ("Shop goal", "Payment")
    if newest == "planned":
        (shop / ".legion/state/history").mkdir()
        (shop / ".legion/state/history/goals-2026.md").write_text("| a | milestone | Earlier repair | Repair goal | 2026-01-01 | done | shipped | - |\n", encoding="utf-8")

    overview = project(read(place), "shop")
    assert (overview.goal, overview.milestone) == expected
    book = DashboardPage(report(place), color=False).read(repo_key(shop))
    terminal_view = drawn_view(book.view(f"project:{repo_key(shop)}"))
    assert all(word in terminal_view for word in expected)
    browser = browser_read(place, repo_key(shop))
    card = browser["data"]["projects"][0]
    shown = browser["display"]["project"]
    assert (card["goal"], card["milestone"]) == expected
    shown_goal = next(goal for goal in browser["data"]["project"]["roadmap"]["goals"] if f"goal:{goal['id']}" == shown["top"][0]["id"])
    assert shown_goal["title"] == expected[0]
    if newest == "planned":
        assert [row["label"]["text"] for row in shown["milestone"]["rows"]] == ["Self repair", "Payment"]
        assert list(shown["goals"]) == [run_goal, fallback_goal, GOAL]
        assert shown["goals"][run_goal]["steps"][0]["label"]["text"] == "Earlier repair"
        assert shown["goals"][run_goal]["steps"][1]["value"]["text"].startswith("now")
    else:
        assert shown["milestone"]["intro"][0]["text"] == "Payment"

    command = ["--home", str(place.home), "dashboard", "--project", str(shop)]
    assert run([*command, "--text"]) == 0
    output = capsys.readouterr().out
    assert all(word in output for word in expected)
    assert run([*command, "--json"]) == 0
    card = answer(capsys.readouterr().out)["projects"][0]
    assert (card["goal"], card["milestone"]) == expected

    brief = takeover_brief(shop, place.stores.sessions, place.launch("river", "Take over", shop))
    assert (brief.strategy.goal, brief.strategy.milestone, brief.strategy.tasks) == ("Shop goal", "Payment", ["1"])


@pytest.mark.parametrize("has_goal", [False, True])
def test_dashboard_shows_small_requests(place: DashboardHome, has_goal: bool) -> None:
    shop = place.project("shop", "Shop goal" if has_goal else "")
    state = seed_small_request(shop, status="planned")
    folder = (state / SMALL_FOLDER).parent / MILESTONE
    write_json(folder / "milestone.json", item(MILESTONE, "Publish the guide", "waiting", goalId=SMALL_GOAL, waitingOn="Confirm the examples."))
    footer = "Without a goal · 2 open"
    source = report(place)
    book = DashboardPage(source, color=False).read(repo_key(shop))
    view = book.view(f"project:{repo_key(shop)}")
    assert "Publish the guide" in drawn_view(view)
    assert footer in drawn_view(view)
    goals = drawn_view(book.view(f"project:{repo_key(shop)}/goals"))
    assert "Without a goal" in goals
    assert "Publish the guide" in goals
    assert "Fix the links" not in goals
    assert "Confirm the examples." in goals
    display = browser_read(place, repo_key(shop))["display"]["project"]
    first = display["top"][0]
    assert (first.get("intro") or [first["rows"][0]["label"]])[0]["text"] == ("Shop goal" if has_goal else "No goal in work · 0 paused · 0 planned")
    assert first["footer"]["label"]["text"] == footer
    assert display["milestone"]["id"] == f"milestone:{SMALL_GOAL}/{MILESTONE}"
    assert {"text": "Confirm the examples.", "role": "low"} in display["milestone"]["intro"]
    heading = project(read(place), "shop")
    assert (heading.goal, heading.milestone) == (None, "Publish the guide")
    current = next(box for grid in view.pieces if isinstance(grid, BoxGrid) for column in grid.columns for box in column if box.title.text == "Milestone in work")
    assert current.detail is not None
    assert "Without a goal" in drawn_view(current.detail)
    small = browser_read(place, f"{repo_key(shop)}/goals/task:{SMALL_GOAL}/{SMALL_MILESTONE}/7")["display"]["project"]["goals_page"]
    assert small["preview"]["title"] == "Fix the links"
    assert small["preview"]["kind"] == "Small request 7"
    assert all(row["title"] != "Fix the links" for row in small["rows"])


@pytest.mark.parametrize("state", [None, "running", "done", "closed"])
@pytest.mark.parametrize("active_goal", [False, True])
def test_project_milestones_use_run_activity_then_roadmap_order(place: DashboardHome, state: str | None, active_goal: bool) -> None:
    shop = place.project("shop", "Shop goal", "Payment" if active_goal else "")
    if not active_goal:
        goals = shop / ".legion/state/goals"
        write_json(goals / GOAL / "goal.json", item(GOAL, "Shop goal", "paused", pauseNote="Return to rollout."))
        planned = "20260501-110000-a004"
        write_json(goals / planned / "goal.json", item(planned, "Later goal", "planned"))
    separate = "20260501-110000-a003"
    roadmap = seed_small_request(shop, status="planned")
    folder = (roadmap / SMALL_FOLDER).parent / separate
    write_json(folder / "milestone.json", item(separate, "Publish the guide", "active", goalId=SMALL_GOAL))
    write_tasks(folder, SMALL_GOAL, separate, [("1", "Check the guide", "active", None)])
    place.guardian("River")
    if state:
        if active_goal:
            write_tasks(shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}", GOAL, MILESTONE, [("1", "Payment form", "active", None)])
            place.run("payment", "river", shop, "Payment form", minutes=5, state="done", task_key=f"{MILESTONE}/1")
        place.run("guide", "river", shop, "Check the guide", minutes=10, task_key=f"{separate}/1", state="done" if state == "closed" else state)
        if state in ("done", "closed"):
            place.change("UPDATE dispatches SET ended_at = started_at + 600 WHERE id = ?", "guide")
        if state == "closed":
            place.change("UPDATE dispatches SET closed_at = ended_at WHERE id = ?", "guide")
    else:
        place.launch("river", "Check progress", shop)

    title = "Payment" if active_goal and state is None else "Publish the guide"
    goal = "Shop goal" if title == "Payment" else None
    overview = browser_read(place)["data"]["projects"][0]
    selected = browser_read(place, repo_key(shop))
    assert ("run:guide" in selected["display"].get("work", {})) is (state in ("running", "done"))
    card = selected["data"]["projects"][0]
    assert (overview.get("goal"), overview.get("milestone")) == (card.get("goal"), card.get("milestone")) == (goal, title)
    all_work = drawn(report(place))
    if state == "closed" and not active_goal:
        assert "Quiet  shop" in all_work
    else:
        assert title in all_work
    assert ("Shop goal" in all_work) == (goal is not None)
    display = selected["display"]["project"]
    box = display["milestone"]
    if active_goal:
        assert box["title"]["text"] == "Milestones in work"
        assert box["badge"]["text"] == "2"
        expected = ["Payment", "Publish the guide"] if state is None else ["Publish the guide", "Payment"]
        assert [row["label"]["text"] for row in box["rows"]] == expected
        assert [row["mark"]["text"].strip() for row in box["rows"]] == ["●" if state == "running" else "○", "○"]
    else:
        assert box["title"]["text"] == "Milestone in work"
        assert box["intro"][0]["text"] == title
    top = display["top"][0]
    assert (top.get("intro") or [top["rows"][0]["label"]])[0]["text"] == ("Shop goal" if active_goal else "No goal in work · 1 paused · 1 planned")
    terminal = drawn(report(place, project=shop))
    assert title in terminal
    assert ("Milestones in work" in terminal) == active_goal


@pytest.mark.parametrize("size", [1, 3, 7])
def test_project_milestone_rows_share_progress_and_links(place: DashboardHome, size: int) -> None:
    shop = place.project("shop", "Shop goal")
    root = shop / f".legion/state/goals/{GOAL}/milestones"
    keys = [f"20260501-11000{n}-a003" for n in range(size)]
    for n, key in enumerate(keys):
        folder = root / key
        wait = {"waitingOn": "Review the examples."} if n == 2 else {}
        write_json(folder / "milestone.json", item(key, f"Release {n}", "waiting" if wait else "active", goalId=GOAL, **wait))
        if n < 2:
            tasks: list[tuple[str, str, str, str | None]] = [("1", "Examples", "done", None)]
            if not n:
                tasks += [("2", "Check the guide", "active", None), ("3", "Publish", "active", None)]
            if size == 1:
                tasks += [(str(i + 3), f"Finished {i}", "done", None) for i in range(1, 30)]
            write_tasks(folder, GOAL, key, tasks)
    place.guardian("River")
    place.run("guide", "river", shop, "Check the guide", task_key=f"{keys[0]}/2")

    key = repo_key(shop)
    box = browser_read(place, key)["display"]["project"]["milestone"]
    book = DashboardPage(report(place), color=False).read(key)
    view = book.view(f"project:{key}")
    terminal = drawn_view(view, 150)
    if size == 1:
        assert box["title"]["text"] == "Milestone in work"
        assert [row["label"]["text"] for row in box["rows"][:5]] == ["27 more done", "Finished 27", "Finished 28", "Finished 29", "Check the guide"]
        done = box["rows"][1]
        assert done["mark"]["text"] == "● "
        assert done["mark"]["role"] == "done"
        assert "27 more done" in terminal
        assert "● Finished 27" in terminal
        assert "● Finished 26" not in terminal
        return

    rows = box["rows"]
    assert box["badge"]["text"] == str(size)
    assert [row["label"]["text"] for row in rows] == [f"Release {n}" for n in range(min(size, 5))]
    for row, message in zip(rows[:3], ["1 of 3 tasks · now: Check the guide", "1 of 1 tasks · last checks", "Review the examples."], strict=True):
        assert row["notes"][0]["text"].strip() == message
        assert message in terminal
    assert rows[2]["notes"][0]["role"] == "low"
    assert rows[0]["context"] == f"{key}/goals/milestone:{GOAL}/{keys[0]}"
    card = next(box for grid in view.pieces if isinstance(grid, BoxGrid) for column in grid.columns for box in column if box.title.text == "Milestones in work")
    assert card.rows[0].detail is not None
    assert "Check the guide" in drawn_view(card.rows[0].detail)
    if size > 5:
        assert all(not row.get("notes") for row in rows[3:])
        assert box["footer"]["target"] == f"project:{key}/goals"
        assert box["footer"]["label"]["text"] == "2 more in Goals"
        assert "2 more in Goals" in terminal


def test_terminal_keeps_the_selected_milestone_as_the_count_changes(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop", "Shop goal", "Alpha")
    folders = shop / f".legion/state/goals/{GOAL}/milestones"
    write_tasks(folders / MILESTONE, GOAL, MILESTONE, [("1", "Work", "active", None)])
    beta = "20260501-110000-a003"
    page = DashboardPage(report(place), color=False, interval=0.1)
    with terminal(monkeypatch, None, columns=116, rows=35) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def current() -> str:
            return "\n".join(shown(screen.getvalue(), 116, 35))

        def see(word: str) -> None:
            eventually(lambda: word in current(), word)

        def visit() -> None:
            try:
                see("Quiet  shop")
                pipe.send_text("\x1b[B\r")
                see("❯ Now")
                see("● Work")
                pipe.send_text("\x1b[B\x1b[C")
                see("❯● Work")
                write_json(folders / beta / "milestone.json", item(beta, "Beta", "active", goalId=GOAL))
                see("❯○ Alpha")
                assert "no longer shown" not in current()
                write_json(folders / beta / "milestone.json", item(beta, "Beta", "planned", goalId=GOAL))
                see("❯ Milestone in work")
                assert "no longer shown" not in current()
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


def test_current_milestone_uses_only_the_newest_hundred_closed_runs(place: DashboardHome) -> None:
    shop = place.project("shop", "Shop goal", "Payment")
    milestone = "20260501-110000-a003"
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{milestone}"
    write_json(folder / "milestone.json", item(milestone, "Publish the guide", "active", goalId=GOAL))
    write_tasks(folder, GOAL, milestone, [("1", "Check the guide", "active", None)])
    place.run("guide", "river", shop, "Check the guide", minutes=3 * 24 * 60, state="done", task_key=f"{milestone}/1")
    for index in range(99):
        place.run(f"other-{index}", "river", shop, "Other work", state="done")
    place.change("UPDATE dispatches SET closed_at = ended_at")
    assert project(read(place), "shop").milestone == "Publish the guide"

    place.run("latest", "river", shop, "Latest work", state="done")
    place.change("UPDATE dispatches SET closed_at = ended_at WHERE id = 'latest'")
    assert project(read(place), "shop").milestone == "Payment"


@pytest.mark.parametrize("other_milestone", [False, True])
@pytest.mark.parametrize("running", [False, True])
def test_milestone_under_a_paused_goal_requires_a_running_task(place: DashboardHome, other_milestone: bool, running: bool) -> None:
    shop = place.project("shop", "Spring shop", "Payment")
    goals = shop / ".legion/state/goals"
    write_json(goals / GOAL / "goal.json", item(GOAL, "Spring shop", "paused", pauseNote="Return to rollout."))
    if other_milestone:
        other = "20260501-110000-a002"
        alternate = "20260501-110100-a002"
        write_json(goals / other / "goal.json", item(other, "Release goal", "active"))
        write_json(goals / other / "milestones" / alternate / "milestone.json", item(alternate, "Packaging", "active", goalId=other))
    if running:
        write_tasks(goals / GOAL / "milestones" / MILESTONE, GOAL, MILESTONE, [("1", "Check refunds", "active", None)])
        place.guardian("River")
        place.run("refunds", "river", shop, "Check refunds", task_key=f"{MILESTONE}/1")

    browser = browser_read(place, repo_key(shop))
    box = browser["display"]["project"]["milestone"]
    title = "Payment" if running else "Packaging" if other_milestone else None
    if running and other_milestone:
        assert [row["label"]["text"] for row in box["rows"]] == ["Payment", "Packaging"]
        assert box["rows"][0]["mark"]["text"].strip() == "●"
    else:
        assert (box["intro"][0]["text"] if box.get("intro") else None) == title
    goal = "Spring shop" if running else "Release goal" if other_milestone else None
    overview = project(read(place), "shop")
    assert (overview.goal, overview.milestone) == (goal, title)


def test_dashboard_shows_a_paused_task(place: DashboardHome) -> None:
    shop = place.project("shop", "Shop goal")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_json(folder.parents[1] / "goal.json", item(GOAL, "Shop goal", "paused", pauseNote="Return to rollout."))
    write_json(folder / "milestone.json", item(MILESTONE, "Payment", "paused", goalId=GOAL, pauseNote="Check the payment form."))
    write_json(folder / "tasks/1.json", item("1", "Check refunds", "paused", goalId=GOAL, milestoneId=MILESTONE, description="Check the total.", pauseNote="Review the receipt."))
    write_json(folder / "tasks/order.json", ["1"])
    other = folder.parents[2] / "20261102-090000-c001"
    write_json(other / "goal.json", item(other.name, "Poland", "paused", pauseNote="Resume the translation."))
    write_json(other / f"milestones/{MILESTONE}/milestone.json", item(MILESTONE, "Mail", "planned", goalId=other.name))
    view = DashboardPage(report(place), color=False).read(repo_key(shop)).view(f"project:{repo_key(shop)}")
    terminal = drawn_view(view)
    assert "No goal in work · 2 paused · 0 planned" in terminal
    panel = drawn_view(goal_panel(place, shop))
    assert all(line in panel for line in ("paused", "Return to rollout.", "Check the payment form."))
    assert "Check the total." not in panel
    linked_task = drawn_view(goals_preview(place, shop, f"task:{GOAL}/{MILESTONE}/1", root=f"goal:{GOAL}"))
    assert "Check the total." in linked_task
    assert "Review the receipt." in linked_task
    detail = next(box.detail for group in view.pieces if isinstance(group, BoxGrid) for column in group.columns for box in column if box.title.text == "Milestone in work")
    assert detail is None
    browser = browser_read(place, repo_key(shop))
    project_view = browser["display"]["project"]
    assert project_view["milestone"]["rows"][0]["label"]["text"] == "None"
    [closing] = project_view["closing"][f"milestone:{GOAL}/{MILESTONE}"]
    assert closing["value"]["text"] == "after the tasks"
    goals = browser["data"]["project"]["roadmap"]["goals"]
    assert next(goal["pauseNote"] for goal in goals if goal["id"] == other.name) == "Resume the translation."


@pytest.mark.parametrize("closed", [False, True])
def test_dashboard_names_a_small_request_run(place: DashboardHome, closed: bool) -> None:
    shop = place.project("shop")
    state = seed_small_request(shop)
    if closed:
        (state / SMALL_FOLDER / "tasks/7.json").unlink()
        write_json(state / SMALL_FOLDER / "tasks/order.json", [])
    place.guardian("River")
    place.run("links", "river", shop, "Repair", task_key=f"{SMALL_MILESTONE}/7")
    label = "Small request 7" if closed else "Small request 7 · Fix the links"
    work = browser_read(place, repo_key(shop))["display"]["work"]["run:links"]
    assert work["taskLabel"] == label
    assert "taskMilestone" not in work


def test_nothing_runs_and_no_projects(place: DashboardHome) -> None:
    assert "Nothing is running." in drawn(report(place))
    place.guardian("River")
    text = drawn(report(place))
    assert "Nothing is running." in text
    assert "Quiet  River" in text
    assert "No projects yet. A project appears when a Guardian has read its whole context or works on it." in " ".join(drawn(report(place, by="project")).split())
    place.project("shop")
    assert "Quiet  shop · River" in drawn(report(place))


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
    text = drawn(page)
    assert "╭─ Inbox" in text
    assert "Nothing needs you" in text
    assert "Not known" in text
    assert words in text
    data = page.read().data
    assert data.projects[0].letters is None
    assert data.letters is None
    assert (START_HINT in str(data.problems[0].fix)) == (words == "Not available, the Legion service is stopped")


def test_an_unreadable_journal_calls_nothing_quiet(place: DashboardHome) -> None:
    place.guardian("River")
    place.guardian("Stone")
    shop = place.project("shop")
    place.project("blog")
    place.launch("river", "Fitting the form", shop)
    dispatch_journal(place.home).write_text("not a journal", encoding="utf-8")

    data = read(place)
    assert data.runs is None
    assert [project(data, name).under_work for name in ("shop", "blog")] == [True, None]
    for by in VIEWS:
        # A long path wraps the line.
        text = " ".join(drawn(report(place, by=by), 200).split())
        assert text.index("is not a readable journal") < text.index("Fitting the form")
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
    text = drawn(report(place))
    assert "Not known" in text
    assert "Quiet" not in text
    assert "1 running" in text


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE dispatches SET closed_at = ended_at, request = '{}' WHERE id = 'broken'",
        "UPDATE dispatches SET closed_at = ended_at, request = json_set(request, '$.expected_minutes', 'ten') WHERE id = 'broken'",
    ],
)
def test_a_damaged_closed_run_leaves_the_project_quiet(place: DashboardHome, statement: str) -> None:
    shop = place.project("shop")
    place.run("broken", "river", shop, "Old work", state="done", task_key=f"{MILESTONE}/1")
    place.change(statement)
    data = read(place)

    assert data.runs == []
    assert data.problems == []
    assert project(data, "shop").under_work is False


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


def test_browser_keeps_run_damage_above_the_work(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("broken", "river", shop, "Lost work")
    place.change("UPDATE dispatches SET request = '{}' WHERE id = 'broken'")

    page = browser_read(place)
    assert "under_work" not in page["data"]["projects"][0]
    assert page["data"]["problems"][0]["message"] == "The record of run broken is damaged"
    assert page["display"]["known"] is False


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


ROADMAP_DAMAGE_CASES = [(1, False), (3, False), (2, True)]


def damaged_roadmap(place: DashboardHome, amount: int, mixed: bool) -> tuple[Path, list[str]]:
    shop = place.project("shop", "Open the shop", "Payment")
    place.project("garden", "Water plan")
    broken_ids = [f"20260501-110000-{number:04x}" for number in range(amount)]
    files = [f"goals/{identifier}/goal.json" for identifier in broken_ids]
    state = shop / ".legion/state"
    if mixed:
        files.append("backlog/20260502-120000-0000.json")
        tasks = f"goals/{GOAL}/milestones/{MILESTONE}/tasks"
        files.append(f"{tasks}/order.json")
        write_json(state / f"{tasks}/1.json", item("1", "Card form", "planned", goalId=GOAL, milestoneId=MILESTONE))
        broken_ids.append("20260502-110000-0000")
        history = state / "history/20260502-1100-goal-old.md"
        history.parent.mkdir()
        history.write_text("---\nlegion-history: bad\n", encoding="utf-8")
        write_json(state / "goals/order.json", broken_ids)
    for name in files:
        write_json(state / name, {})
    if mixed:
        write_json(state / files[1], item(GOAL, "A mismatched goal", "planned"))
    return shop, files


@pytest.mark.parametrize(("amount", "mixed"), ROADMAP_DAMAGE_CASES, ids=["one", "several", "mixed"])
def test_dashboard_summarizes_damaged_roadmaps(place: DashboardHome, amount: int, mixed: bool, capsys: pytest.CaptureFixture[str]) -> None:
    shop, files = damaged_roadmap(place, amount, mixed)
    key = repo_key(shop)
    stale = "goals/order.json: the order names 20260502-110000-0000, which is not an open item"
    history = "history/20260502-1100-goal-old.md: not a history header"
    summary = "shop · The roadmap has damaged files. Ask your Guardian."
    for address in ("", key, f"{key}/goals", f"{key}/backlog", f"{key}/history"):
        book = DashboardPage(report(place), color=False).read(address)
        text = drawn_view(book.view(f"project:{address}" if address else "all"), 180)
        assert text.count(summary) == 1
        if address.endswith("/goals"):
            assert all(name in text for name in files if name.startswith("goals/"))
            continue
        assert all(name not in text for name in files)
        assert all(f"the order names {Path(name).parent.name}" not in text for name in files if name.endswith("/goal.json"))
        assert stale not in text
        assert (history in text) is (mixed and address.endswith("/history"))

    command = ["--home", str(place.home), "dashboard", "--project", str(shop)]
    for form in ("--text", "--html"):
        assert run([*command, form, "--width", "180"]) == 0
        printed = capsys.readouterr().out
        assert printed.count(summary) == 1
        assert all(name not in printed for name in files)
        assert stale not in printed
    assert run([*command, "--json"]) == 0
    raw = answer(capsys.readouterr().out)
    for name in files:
        assert any(problem["message"].startswith(f"{name}: ") for problem in raw["problems"])
    assert any(problem["message"] == f"{files[0]}: title: Field required" for problem in raw["problems"])
    assert any("the id does not match the folder" in problem["message"] for problem in raw["problems"]) is mixed
    assert any(problem["message"].endswith(f"the order names {Path(files[0]).parent.name}, which is not an open item") for problem in raw["problems"]) is mixed
    assert any(problem["message"] == stale for problem in raw["problems"]) is mixed


def test_a_linked_roadmap_folder_stands_at_its_project(place: DashboardHome) -> None:
    blog = place.project("blog", "Release 2")
    goals = blog / ".legion/state/goals"
    write_json(goals / "order.json", ["outside"])
    shutil.move(goals, place.root / "elsewhere")
    make_link(goals, place.root / "elsewhere")

    text = drawn(report(place), 160)
    assert {problem.message for problem in read(place).problems} == {"goals: links are not followed", "goals/order.json: links are not followed"}
    assert "blog · The roadmap has damaged files. Ask your Guardian." in text
    assert "outside" not in text
    assert "Quiet" in text


def test_damaged_roadmaps_stand_at_their_own_projects(place: DashboardHome) -> None:
    projects = [place.project("blog", "Release 2"), place.project("shop", "Spring shop")]
    for project in projects:
        write_json(project / f".legion/state/goals/{GOAL}/goal.json", {})
    lines = drawn(report(place), 160).splitlines()
    summary = "The roadmap has damaged files. Ask your Guardian."
    problems = browser_read(place)["data"]["problems"]
    assert sorted((problem["id"], problem["message"]) for problem in problems) == sorted((repo_key(project), summary) for project in projects)
    for project in projects:
        assert lines.count(f"! {project.name} · {summary}") == 1
        key = repo_key(project)
        book = DashboardPage(report(place), color=False).read(key)
        page = drawn_view(book.view(f"project:{key}"), 160)
        assert f"! {project.name} · {summary}" in page
        assert page.count(summary) == 1
        assert "Roadmap not available" in page
        assert "No goal in work" not in page


def test_only_the_full_session_list_warns_about_old_damage(place: DashboardHome) -> None:
    place.guardian("River")
    old = place.chat("river", "Yesterday", minutes=1440)
    store = place.stores.sessions
    (store.sessions_folder() / old.id / "session.json").write_text("{", encoding="utf-8")

    assert "Quiet  River" in drawn(report(place), 100)
    warnings = []
    store.list_sessions(warnings.append)
    assert old.id in warnings[0]


def test_a_damaged_session_record_stands_at_its_guardian(place: DashboardHome) -> None:
    place.guardian("River")
    place.guardian("Stone")
    place.guardian("Fern")
    place.project("blog")
    place.launch("river", "Fitting the form")
    damaged = place.chat("stone", "Release notes")
    unknown = place.chat("stone", "Lost")
    folder = place.stores.sessions.sessions_folder()
    next((folder / damaged.id / "conversations").glob("*.json")).write_text("{", encoding="utf-8")
    (folder / unknown.id / "session.json").write_text("{", encoding="utf-8")

    data = read(place)
    assert [item.under_work for item in data.projects] == [None]
    text = drawn(report(place), 200)

    assert "Quiet" not in text
    assert "Not known" in text
    assert f"Session {unknown.id} record is unreadable" in text
    assert f"Stone · Session {damaged.id} conversation record is unreadable" in text
    assert "Fix: Check or restore" in text
    assert "No project" in text
    assert "Fitting the form" in text


def test_a_damaged_conversation_of_a_deleted_guardian_is_shown(place: DashboardHome) -> None:
    damaged = place.chat("river", "Payment page")
    next((place.stores.sessions.sessions_folder() / damaged.id / "conversations").glob("*.json")).write_text("{", encoding="utf-8")
    text = drawn(report(place), 200)
    assert f"Session {damaged.id} conversation record is unreadable" in text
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


@pytest.mark.parametrize("missing", [True, False])
def test_guardian_repair_is_local_to_its_entry(place: DashboardHome, missing: bool, capsys: pytest.CaptureFixture[str]) -> None:
    place.guardian("River")
    place.guardian("Stone")
    place.project("shop")
    record = place.home / ".legion/guardians/stone/guardian.json"
    if missing:
        record.unlink()
    else:
        record.write_text("{", encoding="utf-8")
    text = drawn(report(place), 200)
    assert "Nothing is running." in text
    assert "Quiet  shop · River · stone (needs repair)" in text
    assert "guardian.json" not in text
    assert project(read(place), "shop").under_work is False
    book = DashboardPage(report(place), color=False).read()
    details = drawn_view(book.view("guardian:stone"))
    assert "Finish the repair under Status in Legion." in details
    assert "guardian.json" not in details

    command = ["--home", str(place.home), "dashboard"]
    for form in ("--text", "--html"):
        assert run([*command, form]) == 0
        output = capsys.readouterr().out
        assert "stone (needs repair)" in output
        assert "guardian.json" not in output
    assert run([*command, "--json"]) == 0
    repairs = [problem for problem in answer(capsys.readouterr().out)["problems"] if problem["about"] == "guardian"]
    (repair,) = repairs
    assert repair["id"] == "stone"
    assert ("needs a duty" if missing else "guardian.json") in repair["message"]
    assert repair["fix"]

    browser = browser_read(place)
    assert browser["display"]["known"]
    assert browser["display"]["guardian_repairs"] == {
        "ids": ["stone"],
        "mark": "needs repair",
        "detail": "Finish the repair under Status in Legion.",
    }
    assert not any(problem["about"] == "guardian" for problem in browser["data"]["problems"])


@pytest.mark.parametrize(("width", "label"), [(70, "stone needs repair"), (104, "! stone")])
def test_live_guardian_repair_mark_fits_the_list(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, width: int, label: str) -> None:
    place.guardian("Stone")
    (place.home / ".legion/guardians/stone/guardian.json").unlink()
    with terminal(monkeypatch, None, columns=width, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: any(line.strip().startswith(label) for line in shown(screen.getvalue(), width, 24)), label, timeout=5)
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            DashboardPage(report(place), color=False).show()
        visiting.result()


def test_unreadable_guardian_list_leaves_work_visible(place: DashboardHome) -> None:
    place.project("shop")
    roster = place.home / ".legion/guardians"
    roster.parent.mkdir(parents=True, exist_ok=True)
    roster.touch()
    data = read(place)
    (problem,) = data.problems
    assert problem.about == "guardians"
    text = drawn(report(place), 200)
    assert "Quiet  shop" in text
    assert problem.message.split(": ", 1)[0] in text
    page = browser_read(place)
    assert page["display"]["known"]
    assert page["data"]["problems"] == [problem.model_dump(exclude_none=True)]


@pytest.mark.parametrize("linked", [True, False], ids=["linked", "unreadable"])
def test_guardian_overview_survives_an_unavailable_guardian_list(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, linked: bool) -> None:
    place.guardian("River")
    place.run("form", "river", place.project("shop"), "Build the card form")
    roster = place.home / ".legion/guardians"
    pack = roster / "river/docs" / PACK
    write_json(pack / "index.json", {"title": "Evidence"})
    (pack / "note.md").write_bytes(b"# Example")
    if linked:
        target = place.root / "elsewhere"
        shutil.move(roster, target)
        make_link(roster, target)
    else:
        iterdir = Path.iterdir

        def unreadable(path: Path) -> Iterator[Path]:
            if path == roster:
                raise PermissionError("Cannot read guardians")
            return iterdir(path)

        monkeypatch.setattr(Path, "iterdir", unreadable)

    owner = "guardian:river"
    browser = browser_read(place, owner)
    (run,) = browser["data"]["runs"]
    assert (run["guardian"], run["title"]) == ("river", "Build the card form")
    assert browser["data"]["problems"][0]["about"] == "guardians"
    assert "artifacts" not in browser["display"]
    book = DashboardPage(report(place), color=False).read(owner)
    assert "Build the card form" in drawn_view(book.view(owner))
    assert all(entry.id != f"{owner}/artifacts" for entry in book.entries)
    browser_read(place, f"{owner}/artifacts", status=500)
    with pytest.raises(ReportError):
        DashboardPage(report(place), color=False).read(f"{owner}/artifacts")

    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(place.stores, place.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        request = Request({"type": "http", "query_string": f"place={owner}/artifacts/{PACK}/note.md".encode()})
        response = asyncio.run(door.file(request, FileQuery(place=f"{owner}/artifacts/{PACK}/note.md")))
    assert response.status_code == 503
    assert json.loads(bytes(response.body))["code"] == "unavailable"


def test_a_dashboard_read_drops_expired_box_pages(place: DashboardHome) -> None:
    shop = place.project("shop")
    (artifact(shop) / "sample.html").write_text("<p>Fixture</p>", encoding="utf-8")
    address = f"{repo_key(shop)}/artifacts"
    file = Request({"type": "http", "query_string": f"place={address}/{PACK}/sample.html".encode()})
    view = Request({"type": "http", "query_string": f"place={address}".encode()})
    clock = Mock(return_value=10.0)
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(place.stores, place.inbox, worker, clock, limits_worker=worker, file_worker=worker)
        assert asyncio.run(door.file(file, FileQuery(place=f"{address}/{PACK}/sample.html"))).status_code == 200
        clock.return_value = 39.0
        assert asyncio.run(door.file(file, FileQuery(place=f"{address}/{PACK}/sample.html"))).status_code == 200
        assert len(door.boxes.entries) == 2
        clock.return_value = 40.0
        assert asyncio.run(door.view(view)).status_code == 200
        assert len(door.boxes.entries) == 1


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
    browser_read(place, f"{repo_key(shop)}/goals", status=500)
    with pytest.raises(ReportError):
        DashboardPage(report(place), color=False).read(f"{repo_key(shop)}/goals")


@pytest.mark.parametrize("page", ["goals", "backlog"])
def test_an_unreadable_project_list_has_no_count(place: DashboardHome, page: str) -> None:
    shop = place.project("shop")
    folder = shop / ".legion/state"
    damaged = folder / f"goals/{GOAL}/goal.json" if page == "goals" else folder / f"backlog/{GOAL}.json"
    write_json(damaged, {})
    address = f"{repo_key(shop)}/{page}"
    book = DashboardPage(report(place), color=False).read(address)
    identity = f"project:{address}"
    assert next(entry.badge.text for entry in book.entries if entry.id == identity) == ""
    assert "Not known" in drawn_view(book.view(identity))
    display = browser_read(place, address)["display"]["project"]
    assert "badge" not in display["goals_page" if page == "goals" else "backlog"]


def test_a_run_outlives_its_guardian_and_the_seal_of_its_project(place: DashboardHome) -> None:
    shop = place.root.resolve() / "shop"
    place.run("form-1", "river", shop, "Build the card form")

    assert "╭─ river" in drawn(report(place, by="guardian"))
    text = drawn(report(place))
    assert "╭─ shop" in text
    assert "Under work" not in text
    assert "shop · Folder has no .legion" in text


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
    goal = tmp_path / f"shop/.legion/state/goals/{GOAL}"
    milestone = goal / f"milestones/{MILESTONE}"
    write_json(goal / "goal.json", item(GOAL, "Open the spring shop", "active", description="Customers order online."))
    write_json(milestone / "milestone.json", item(MILESTONE, "Payment", "active", goalId=GOAL, description="Take card payments."))
    write_json(milestone / "tasks/1.json", item("1", "Prices", "done", goalId=GOAL, milestoneId=MILESTONE, description="Prices include tax."))
    write_json(milestone / "tasks/2.json", item("2", "Card form", "active", goalId=GOAL, milestoneId=MILESTONE))
    block = re.search(r"```json\n(.*?)```", DESIGN.read_text(encoding="utf-8"), re.DOTALL)
    assert block is not None
    expected = json.loads(block[1])
    data = dashboard_reader.DashboardReader(place.stores, place.inbox, lambda _: place.letters[0].first_line).read().model_dump(mode="json")
    assert keys({**data, "problems": []}) == keys(expected)
    assert data["runs"][0]["state"] == "running"
    assert (data["runs"][2]["project"], data["runs"][2]["title"]) == (None, "Compare three hosts")
    assert [item["conversations"] for item in data["guardians"] if item["id"] in {"fern", "moss"}] == [[], []]

    command = ["--home", str(place.home), "dashboard", "--json"]
    answers = []
    for extra in ([], ["--by", "guardian"], ["--project", str(tmp_path / "shop")]):
        assert run([*command, *extra]) == 0
        answers.append(answer(capsys.readouterr().out))
    for found in answers:
        del found["read_at"]
    assert [(item["model"], item["effort"]) for item in answers[0]["runs"]] == [("fixture-5.6", "high"), (None, None), (None, None)]
    assert answers[0] == answers[1]
    details = answers[2].pop("project")
    assert answers[2] == answers[0]
    assert (details["roadmap"]["goals"][0]["title"], details["letters"], details["backlog"]) == ("Open the spring shop", None, 0)
    goal_data = details["roadmap"]["goals"][0]
    milestone_data = goal_data["milestones"][0]
    assert goal_data["description"] == "Customers order online."
    assert milestone_data["description"] == "Take card payments."
    assert milestone_data["tasks"][0]["description"] == "Prices include tax."
    assert "description" not in milestone_data["tasks"][1]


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


def test_browser_command_explains_how_to_start_the_stopped_service(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    opener = Mock()
    monkeypatch.setattr(webbrowser, "open", opener)
    command = ["--home", str(place.home), "dashboard"]
    assert run(command) == 1
    message = capsys.readouterr().err
    assert "service register" in message
    assert "legion dashboard --text" in message
    opener.assert_not_called()


def test_dashboard_rejects_conflicting_output_options(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    opener = Mock()
    monkeypatch.setattr(webbrowser, "open", opener)
    command = ["--home", str(place.home), "dashboard"]
    for options in (["--text", "--html"], ["--text", "--json"], ["--html", "--json"]):
        assert run([*command, *options]) == 2
        assert "Choose only one of --text, --html, and --json." in capsys.readouterr().err
    for form in ([], ["--json"]):
        for options in (["--no-color"], ["--width", "72"]):
            assert run([*command, *form, *options]) == 2
            assert "--no-color and --width require --text or --html." in capsys.readouterr().err
    opener.assert_not_called()


def test_browser_command_passes_the_initial_view_to_the_opener(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = place.project("shop")
    opener = Mock(return_value=True)
    monkeypatch.setattr(webbrowser, "open", opener)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    code, key = "dc-" + "b" * 64, "dv-" + "c" * 64
    monkeypatch.setattr(ServiceFolder, "held", lambda _: True)
    monkeypatch.setattr(ServiceFolder, "read", lambda _: state)

    def grant(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.path) == ("POST", "/dashboard/code")
        assert request.headers["Authorization"] == state.authorization
        return httpx.Response(200, json={"code": code, "key": key})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", grant)
    command = ["--home", str(place.home), "dashboard"]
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
    message = capsys.readouterr().err
    assert "Could not open the default browser." in message
    assert "legion dashboard --text" in message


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

    text = legion("--text", "--width", "72")
    assert "╭─ shop" in text
    assert "Under work" not in text
    assert "River" in text
    assert "Not available, the Legion service is stopped" in text
    # The watching process of this run is the test, which lives.
    assert answer(legion("--json"))["runs"][0]["state"] == "running"


@pytest.mark.parametrize("standalone", [False, True])
@pytest.mark.parametrize(
    ("status", "stage", "task_state", "expected"),
    [
        ("active", None, None, ["after the tasks"]),
        ("active", "Simplify", "planned", ["after the tasks"]),
        ("active", "Simplify", "paused", ["after the tasks"]),
        ("active", "Simplify", "waiting", ["after the tasks"]),
        ("active", "Tasks", "dropped", ["to come"] * 5),
        ("paused", "Simplify", None, ["done", "now", "to come", "to come", "to come"]),
        ("waiting", "Simplify", "done", ["done", "now", "to come", "to come", "to come"]),
        ("done", None, "done", ["done"] * 5),
        ("dropped", None, "dropped", []),
    ],
)
def test_dashboard_closing_steps(place: DashboardHome, standalone: bool, status: str, stage: str | None, task_state: str | None, expected: list[str]) -> None:
    if standalone and status in ("done", "dropped"):
        pytest.skip("Ended standalone milestones leave the roadmap")
    shop = place.project("shop", "" if standalone else "Shop goal")
    parent = SMALL_GOAL if standalone else GOAL
    if standalone:
        write_json(shop / f".legion/state/goals/{parent}/goal.json", item(parent, "On its own", "active"))
    folder = shop / f".legion/state/goals/{parent}/milestones/{MILESTONE}"
    waiting = "Waiting for a decision." if status == "waiting" else None
    pause = "Stop at the form. Next, check refunds." if status == "paused" else None
    write_json(folder / "milestone.json", item(MILESTONE, "Payment", status, goalId=parent, stage=stage, pauseNote=pause, waitingOn=waiting))
    if status == "done":
        write_tasks(folder, parent, MILESTONE, [("1", "Card form", "done", None), ("2", "Old form", "dropped", None)])
    elif task_state:
        write_tasks(folder, parent, MILESTONE, [("1", "Card form", task_state, "Waiting for a decision." if task_state == "waiting" else None)])
    address = repo_key(shop) + "/goals"
    key = f"milestone:{parent}/{MILESTONE}"
    reading = browser_read(place, address)
    closing = reading["display"]["project"].get("closing", {}).get(key, [])
    assert [row["value"]["text"] for row in closing] == expected
    if len(closing) == 5:
        assert [row["notes"][0]["text"] for row in closing] == [
            "Do we need all of it, and does it fit together?",
            "What can go without losing anything?",
            "Fresh eyes decide if the result is good and complete.",
            "What did we learn for next time?",
            "Write down what came out.",
        ]
    if standalone:
        preview = drawn_view(goals_preview(place, shop, key))
        assert ("Close-out" in preview) is (status in ("active", "waiting"))
        if status in ("active", "waiting"):
            assert preview.index("Tasks") < preview.index("Closing steps") < preview.index("Close-out")
            assert "└" not in preview
        return
    screen = drawn_view(goal_panel(place, shop))
    for row in closing:
        assert re.search(re.escape(row["label"]["text"]) + " +" + row["value"]["text"], screen)
    if "now" in expected:
        assert f"{status} · closing · Simplify" in screen
        note = waiting or pause
        assert note is not None
        assert note in screen
    if status == "dropped":
        assert "dropped" in screen
        assert "Card form" not in screen
    if status == "done":
        [goal] = reading["data"]["project"]["roadmap"]["goals"]
        [milestone] = goal["milestones"]
        assert [(task["title"], task["status"]) for task in milestone["tasks"]] == [("Card form", "done"), ("Old form", "dropped")]
        assert re.search(r"1 Card form +done", screen)
        assert re.search(r"2 Old form +dropped", screen)


def test_closing_steps_match_the_last_milestone_stages() -> None:
    assert tuple(CLOSING_STEPS) == get_args(MilestoneStage)[-5:]


def test_words_are_only_read_for_the_requested_item_and_parent(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop", "Shop goal", "Payment")
    goal = shop / f".legion/state/goals/{GOAL}"
    milestone = goal / f"milestones/{MILESTONE}"
    write_tasks(milestone, GOAL, MILESTONE, [("1", "Card form", "active", None), ("2", "Refunds", "planned", None)])
    docs = {
        f"goal:{GOAL}": goal / "goal.md",
        f"milestone:{GOAL}/{MILESTONE}": milestone / "milestone.md",
        f"task:{GOAL}/{MILESTONE}/1": milestone / "tasks/1.md",
    }
    for path in docs.values():
        path.write_bytes(b"> **Keep**  <this>\r\n>\r\n>   as written.\r\n>= 3\r\n")
    address = repo_key(shop) + "/goals"
    reads = []
    read_bytes = Path.read_bytes

    def track(path: Path) -> bytes:
        if path in docs.values():
            reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", track)
    for suffix in ("", f"/goal:{GOAL}/extra", f"/task:{SMALL_GOAL}/{MILESTONE}/1", f"/task:{GOAL}/{MILESTONE}/2", "/task:../../anything"):
        assert "opened_words" not in browser_read(place, address + suffix)["display"]["project"]
    assert reads == []
    for key, path in docs.items():
        answer = browser_read(place, f"{address}/{key}")
        assert answer["display"]["project"]["opened_words"] == {
            "id": key,
            "text": {"parts": [["p", None, ["strong", None, "Keep"], "  <this>"], ["p", None, "as written."], ["blockquote", None, ["p", None, "= 3"]]]},
        }
        assert "opened_words" not in answer["data"]["project"]
        assert reads.pop() == path
        assert reads == []
    key = f"task:{GOAL}/{MILESTONE}/1"
    docs[key].write_bytes(b"\xff")
    assert browser_read(place, f"{address}/{key}")["display"]["project"]["opened_words"] == {"id": key, "error": "Your words could not be read."}


def owner_words_display(place: DashboardHome, text: str) -> dict:
    shop = place.project("shop", "Shop goal")
    (shop / f".legion/state/goals/{GOAL}/goal.md").write_text("\n".join(f"> {line}" for line in text.split("\n")), encoding="utf-8")
    return browser_read(place, f"{repo_key(shop)}/goals/goal:{GOAL}")["display"]["project"]["opened_words"]["text"]


def test_backlog_lists_newest_first_and_keeps_zero_counts(place: DashboardHome) -> None:
    shop = place.project("shop")
    key = repo_key(shop)
    address = f"{key}/backlog"
    empty = browser_read(place, address)["display"]["project"]["backlog"]
    assert [(entry["id"], entry["count"]) for entry in empty["filters"]] == [("all", 0), ("new", 0), ("older", 0)]
    now = datetime.now(UTC)
    identifiers = [(now + timedelta(days=days)).strftime("%Y%m%d-%H%M%S") + "-0001" for days in (-14, -8, -5, -2, 1)]
    for index, identifier in enumerate(identifiers):
        write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, f"Idea {index}", "open", origin="owner", reason="Private to the preview"))
    write_json(shop / ".legion/state/backlog/order.json", identifiers)
    backlog = browser_read(place, address)["display"]["project"]["backlog"]
    assert [(entry["id"], entry["count"]) for entry in backlog["filters"]] == [("all", 5), ("new", 2), ("older", 2)]
    view = DashboardPage(report(place), color=False).read(address).view(f"project:{address}")
    terminal_rows = [row for piece in view.pieces if isinstance(piece, BoxGrid) for box in piece.columns[0] for row in box.rows]
    for filter_id, expected in {"all": [4, 3, 2, 1, 0], "new": [3, 2], "older": [1, 0]}.items():
        assert [row["title"] for row in backlog["rows"] if filter_id in row["tags"]] == [f"Idea {i}" for i in expected]
        assert [row.label.text for row in terminal_rows if filter_id in row.tags] == [f"Idea {i}" for i in expected]


@pytest.mark.parametrize(
    ("reason", "line"),
    [
        ("It saves time. Customers ask for it.", "It saves time. Customers ask for it."),
        ("Easier to use\nThis is the rest of the reason.", "Easier to use"),
        ("x" * 170, "x" * 159 + "…"),
    ],
)
def test_backlog_list_shows_one_short_reason(place: DashboardHome, reason: str, line: str) -> None:
    shop = place.project("shop")
    identifier = "20260501-100200-a004"
    write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, "Idea", "planned", origin="owner", reason=reason))
    address = f"{repo_key(shop)}/backlog"
    row = browser_read(place, address)["display"]["project"]["backlog"]["rows"][0]
    assert row["subtitle"] == line
    book = DashboardPage(report(place), color=False).read(address)
    terminal_view = drawn_view(book.view(f"project:{address}"), 130)
    assert line[:40] in terminal_view
    assert "This is the rest of the reason." not in terminal_view


@pytest.mark.parametrize("years_ago", [0, 1])
def test_backlog_date_shows_year_only_for_another_year(place: DashboardHome, years_ago: int) -> None:
    shop = place.project("shop")
    today = datetime.now().astimezone().date()
    day = date(today.year - years_ago, 1, 12 if (today.month, today.day) != (1, 12) else 13)
    identifier = datetime(day.year, day.month, day.day, 12).astimezone(UTC).strftime("%Y%m%d-%H%M%S") + "-a004"
    write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, "Idea", "open", origin="owner", reason="Fixture reason"))
    page = f"{repo_key(shop)}/backlog"
    address = f"{page}/{identifier}"
    expected = f"{day.day} January" + (f" {day.year}" if years_ago else "")
    backlog = browser_read(place, address)["display"]["project"]["backlog"]
    assert backlog["rows"][0]["value"] == backlog["preview"]["day"] == expected
    view = DashboardPage(report(place), color=False).read(address).view(f"project:{page}")
    [row] = [row for piece in view.pieces if isinstance(piece, BoxGrid) for row in piece.columns[0][0].rows]
    assert row.detail is not None
    assert f"Parked {expected}" in drawn_view(row.detail)


@pytest.mark.parametrize(("companion", "label"), [("> Owner idea\n> Second line\n\n**Open reason**\n\nMore detail.\n", "Your words"), ("Plain note\n", "Notes")])
def test_backlog_words_only_on_selection(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, companion: str, label: str) -> None:
    shop = place.project("shop")
    key = repo_key(shop)
    identifier = "20260501-100200-a004"
    path = shop / f".legion/state/backlog/{identifier}.json"
    title = "A long backlog title that contains a distinctive ending"
    write_json(path, item(identifier, title, "open", origin="owner", reason="**Open reason**\n\nMore detail."))
    path.with_suffix(".md").write_text(companion, encoding="utf-8")
    read = Mock(side_effect=Places.companion)

    def read_companion(self, target):
        return read(self, target)

    monkeypatch.setattr(Places, "companion", read_companion)
    page = f"{key}/backlog"
    listing = browser_read(place, page)
    assert "More detail." not in json.dumps(listing)
    assert "Second line" not in json.dumps(listing)
    assert "Plain note" not in json.dumps(listing)
    assert "preview" not in listing["display"]["project"]["backlog"]
    read.assert_not_called()
    address = f"{page}/{identifier}"
    opened = browser_read(place, address)["display"]["project"]["backlog"]["preview"]
    read.assert_called_once()
    sections = {section["label"]: section["text"]["parts"] for section in opened["sections"]}
    assert sections["Why it matters"] == [["p", None, ["strong", None, "Open reason"]], ["p", None, "More detail."]]
    assert sections["Where it comes from"] == [["p", None, "owner"]]
    assert label in sections
    assert ("Owner idea" if label == "Your words" else "Plain note") in json.dumps(sections[label])
    view = DashboardPage(report(place), color=False).read(address).view(f"project:{page}")
    [row] = [row for piece in view.pieces if isinstance(piece, BoxGrid) for row in piece.columns[0][0].rows]
    assert row.detail is not None
    terminal = drawn_view(row.detail, 34)
    assert "distinctive ending" in terminal
    assert "More detail." in terminal
    assert not any("Open reason" in line and "More detail." in line for line in terminal.splitlines())
    if label == "Your words":
        assert "“Owner idea" in terminal
        assert "Second line”" in terminal


@pytest.mark.parametrize("width", [99, 100])
def test_terminal_backlog_preview_follows_rows_and_closes_on_filter(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, width: int) -> None:
    shop = place.project("shop")
    for suffix, name in (("0002", "First idea"), ("0001", "Next idea")):
        identifier = f"20260501-100200-{suffix}"
        write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, name, "open", origin="owner", reason=f"Fixture summary.\n\nReason for {name}"))
    write_json(shop / ".legion/state/backlog/order.json", ["20260501-100200-0001", "20260501-100200-0002"])

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("❯ Now")
        pipe.send_text("\x1b[D")
        see("❯ shop")
        pipe.send_text("\x1b[B\x1b[B\r")
        see("[All 2]")
        pipe.send_text("\r")
        first = see("Reason for First idea")
        assert any("▤ Next idea" in line for line in first) == (width == 100)
        pipe.send_text("\x1b[B")
        if width == 99:
            pipe.send_text("\x1b")
            see("❯▤ First idea")
        else:
            see("Reason for Next idea")
        pipe.send_text("\x1b[C")
        filtered = see("No matching items")
        assert "[New this week 0]" in "\n".join(filtered)
        assert "Reason for" not in "\n".join(filtered)
        pipe.send_text("\x1b[D\r")
        see("Reason for First idea")
        _files.delete_file(shop / ".legion/state/backlog/20260501-100200-0002.json")
        see('"First idea" is no longer shown.')

    terminal_project(place, monkeypatch, check, columns=width, rows=28)


def test_terminal_opens_backlog_when_project_pages_are_still_loading(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    write_json(shop / f".legion/state/backlog/{GOAL}.json", item(GOAL, "First idea", "open", origin="owner", reason="Fixture reason"))
    project_id = repo_key(shop)
    release = Event()
    read = DashboardPage.read

    def read_project(page: DashboardPage, address: str = "") -> WidgetBook:
        if address == project_id:
            assert release.wait(timeout=5)
        return read(page, address)

    monkeypatch.setattr(DashboardPage, "read", read_project)

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("❯ Now")
        pipe.send_text("\x1b[D")
        assert any(line.partition("│")[0].strip() == "Backlog" for line in see("❯ shop"))
        pipe.send_text("\x1b[B\x1b[B\r")
        assert any("Loading…" in line for line in see("❯ Backlog"))
        release.set()
        assert any("❯▤ First idea" in line for line in see("[All 1]"))

    try:
        terminal_project(place, monkeypatch, check, columns=100, rows=28)
    finally:
        release.set()


def test_terminal_sidebar_still_moves_after_a_failed_project_read(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    project_id = repo_key(place.project("shop"))
    read = DashboardPage.read

    def read_project(page: DashboardPage, address: str = "") -> WidgetBook:
        if address == project_id:
            raise OSError("Fixture project read failed")
        return read(page, address)

    monkeypatch.setattr(DashboardPage, "read", read_project)

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("Read failed.")
        pipe.send_text("\x1b[D")
        see("❯ shop")
        pipe.send_text("\x1b[B")
        see("❯   Goals")
        pipe.send_text("\x1b[A")
        see("❯ shop")

    terminal_project(place, monkeypatch, check, columns=100, rows=28)


def test_goals_filters_count_waiting_once(place: DashboardHome) -> None:
    shop = place.project("shop", "Spring shop", "Payment")
    seed_small_request(shop, status="planned")
    folder = shop / ".legion/state/goals" / SMALL_GOAL / "milestones" / MILESTONE
    write_json(folder / "milestone.json", item(MILESTONE, "Publish the guide", "waiting", goalId=SMALL_GOAL, waitingOn="Review"))
    page = browser_read(place, f"{repo_key(shop)}/goals")["display"]["project"]["goals_page"]
    assert [(entry["label"], entry["count"]) for entry in page["filters"]] == [("All", 2), ("In work", 2), ("Paused", 0), ("Planned", 0)]
    assert [row["tags"] for row in page["rows"]] == [["all", "work"], ["all", "work"]]


def test_unstarted_standalone_milestone_shows_its_saved_tasks(place: DashboardHome) -> None:
    shop = place.project("shop")
    seed_small_request(shop, status="planned")
    folder = shop / ".legion/state/goals" / SMALL_GOAL / "milestones" / MILESTONE
    write_json(folder / "milestone.json", item(MILESTONE, "Publish the guide", "planned", goalId=SMALL_GOAL))
    write_tasks(folder, SMALL_GOAL, MILESTONE, [("1", "Check the examples", "planned", None)])
    target = f"milestone:{SMALL_GOAL}/{MILESTONE}"
    address = f"{repo_key(shop)}/goals/{target}"
    assert [line["title"] for line in browser_read(place, address)["display"]["project"]["goals_page"]["preview"]["lines"]] == ["Tasks", "Check the examples"]
    terminal_view = drawn_view(goals_preview(place, shop, target))
    assert "Check the examples" in terminal_view
    assert "Closing steps" not in terminal_view


def test_goals_preview_distinguishes_damaged_milestones_from_empty(place: DashboardHome) -> None:
    shop = place.project("shop", "Spring shop")
    folder = shop / ".legion/state/goals" / GOAL / "milestones" / MILESTONE
    write_json(folder / "milestone.json", {})
    address = f"{repo_key(shop)}/goals"
    page = browser_read(place, f"{address}/goal:{GOAL}")["display"]["project"]["goals_page"]
    assert page["rows"][0]["tally"] == "Not known"
    assert page["preview"]["lines"][0]["title"] == "Not known"


def test_goals_navigation_and_frame_match_the_all_filter(place: DashboardHome) -> None:
    shop = place.project("shop", "Spring shop")
    seed_small_request(shop, status="planned")
    folder = shop / ".legion/state/goals" / SMALL_GOAL / "milestones" / MILESTONE
    write_json(folder / "milestone.json", item(MILESTONE, "Publish the guide", "planned", goalId=SMALL_GOAL))
    address = f"{repo_key(shop)}/goals"
    book = DashboardPage(report(place), color=False).read(address)
    entry = next(entry for entry in book.entries if entry.id == f"project:{address}")
    grid = next(piece for piece in book.view(entry.id).pieces if isinstance(piece, BoxGrid))
    box = grid.columns[0][0]
    assert (entry.badge.text, box.badge.text, str(box.filters[0].count)) == ("2", "2", "2")


def test_paused_goal_marks_only_the_first_planned_milestone_next(place: DashboardHome) -> None:
    shop = place.project("shop", "Spring shop")
    folder = shop / ".legion/state/goals" / GOAL
    write_json(folder / "goal.json", item(GOAL, "Spring shop", "paused", pauseNote="Wait for stock."))
    for number, title in enumerate(("Payment", "Shipping"), 1):
        identifier = f"20260502-100000-b00{number}"
        write_json(folder / "milestones" / identifier / "milestone.json", item(identifier, title, "planned", goalId=GOAL))
    address = f"{repo_key(shop)}/goals/goal:{GOAL}"
    preview = browser_read(place, address)["display"]["project"]["goals_page"]["preview"]
    assert [(line["title"], line["state"]) for line in preview["lines"] if line["kind"] == "milestone"] == [("Payment", "next"), ("Shipping", "planned")]


def test_the_goal_line_ends_at_its_last_closing_step(place: DashboardHome) -> None:
    shop = place.project("shop", "Spring shop", "Payment")
    milestone = shop / ".legion/state/goals" / GOAL / "milestones" / MILESTONE
    later = milestone.with_name("20260502-100000-b002")
    write_json(later / "milestone.json", item(later.name, "Receipts", "waiting", goalId=GOAL, description="Send proof of purchase.", waitingOn="The sender."))
    write_json(later / "tasks/1.json", item("1", "Receipt email", "active", goalId=GOAL, milestoneId=later.name, description="Include the purchase amount."))
    (milestone.parents[1] / "goal.md").write_text("> Keep payment simple.", encoding="utf-8")
    key = f"goal:{GOAL}"
    page = browser_read(place, f"{repo_key(shop)}/goals/{key}")["display"]["project"]["goals_page"]["preview"]
    closing = [line for line in page["lines"] if line["title"] == "Close-out"]
    assert [line["rail"] for line in closing] == ["line", "end"]
    terminal = drawn_view(goals_preview(place, shop, key), 46)
    assert terminal.index("Payment") < terminal.index("Receipts") < terminal.index("Receipt email")
    assert "Send proof of purchase." in terminal
    assert "Include the purchase amount." in terminal
    end, words = terminal.split("╰──", 1)
    assert end.count("Close-out") == 1
    assert "Close-out" in words.splitlines()[0]
    assert "“Keep payment simple.”" in words


def test_terminal_goal_preview_at_100_columns(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop", "Spring shop", "Payment for orders and refunds")
    folder = shop / ".legion/state/goals" / GOAL / "milestones"
    earlier = "20260501-100000-b000"
    write_json(folder / earlier / "milestone.json", item(earlier, "Catalogue", "done", goalId=GOAL, description="Customers see the products."))
    write_tasks(folder / MILESTONE, GOAL, MILESTONE, [("1", "Card form", "active", None)])
    attach_pack(shop, GOAL, artifact(shop, "A long title for the payment evidence pack"))

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("Catalogue")
        pipe.send_text("\x1b[D\x1b[B\r")
        see("[All 1]")
        pipe.send_text("\r")
        rows = see("Close-out")
        assert any("• Card form" in row for row in rows)
        assert any(re.search(r"Catalogue +done │", row) for row in rows)
        assert any(re.search(r"Payment.+0 of 1 task │", row) for row in rows)
        assert any("┃  Customers see the products." in row for row in rows)
        assert any(re.search(r"┃ +│", row) for row in rows)
        assert any(re.search(r"Rethink +Do we need", row) for row in rows)
        assert any("╰──· Close-out" in row for row in rows)
        assert any(re.search(r"A long title.+0 files │", row) for row in rows)

    terminal_project(place, monkeypatch, check, columns=100, rows=55)


def test_terminal_history_keeps_an_invalid_date_and_applies_the_sorted_range(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    (folder / "goals-2020.md").write_text(
        "| first | goal | In range | - | 2020-03-01 | done | Shipped | - |\n| second | goal | Out of range | - | 2020-02-28 | done | Filed | - |\n",
        encoding="utf-8",
    )

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("[Week 0]")
        see("All 2")
        pipe.send_text("\x1b[C\x1b[C\r\x1b[3~2020-03-02\r2020-02-30\r")
        invalid = see("[To 2020-02-30▏]")
        assert any("Out of range" in line for line in invalid)
        pipe.send_text("\x7f\x7f29\r")
        applied = see("From 2020-02-29")
        assert any("In range" in line for line in applied)
        assert not any("Out of range" in line for line in applied)
        pipe.send_text("\r")
        preview = see("Result")
        assert any("In range" in line and "╭─" in line for line in preview)

    terminal_artifacts(place, monkeypatch, "shop", check, page_name="History")


@pytest.mark.parametrize("history_fact", ["reason", "result"])
def test_words_reasons_and_history_arrive_as_formatted_parts(place: DashboardHome, history_fact: str) -> None:
    assert owner_words_display(place, "# Plan\n\n- One\n- Two\n\n| A | B |\n| --- | --- |\n| ~~old~~ | new |") == {
        "parts": [
            ["h4", None, "Plan"],
            ["ul", None, ["li", None, "One"], ["li", None, "Two"]],
            ["table", None, ["thead", None, ["tr", None, ["th", None, "A"], ["th", None, "B"]]], ["tbody", None, ["tr", None, ["td", None, ["s", None, "old"]], ["td", None, "new"]]]],
        ],
    }
    shop = place.root / "shop"
    key = repo_key(shop)
    identifier = "20260501-100200-a004"
    write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, "Idea", "open", origin="owner", reason="**Open reason**"))
    folder = shop / ".legion/state/history"
    folder.mkdir()
    name = "20260719-1000-backlog-idea.md"
    (folder / name).write_text(
        f'---\nlegion-history: 1\nkind: "backlog"\nid: "{identifier}"\ntitle: "Idea"\noutcome: "dropped"\n'
        f'closed: "2026-07-19T10:00:00Z"\n{history_fact}: "**Dropped reason**"\nparkedBecause: "*Parked reason*"\n---\n> # Owner heading\n',
        encoding="utf-8",
    )
    assert browser_read(place, f"{key}/history/{name}")["display"]["history"]["opened"]["lines"] == [
        {"text": "Why it was removed", "role": "strong"},
        {"text": "**Dropped reason**"},
        {"text": "Why it was parked", "role": "strong"},
        {"parts": [["p", None, ["em", None, "Parked reason"]]]},
        {"text": "Your words", "role": "strong"},
        {"parts": [["h4", None, "Owner heading"]], "role": "owner"},
    ]


def test_html_and_unsafe_links_stay_text(place: DashboardHome) -> None:
    assert owner_words_display(
        place,
        "<b>raw</b> [Unsafe](javascript:sample) [Mail](mailto:test@example.invalid) [Relative](/guide) "
        "[Secure](https://example.invalid/guide) [Public](http://example.invalid) ![A *map*](https://example.invalid/map.png)",
    ) == {
        "parts": [
            [
                "p",
                None,
                "<b>raw</b> [Unsafe](javascript:sample) ",
                "Mail",
                " ",
                "Relative",
                " ",
                ["a", "https://example.invalid/guide", "Secure"],
                " ",
                ["a", "http://example.invalid", "Public"],
                " ",
                "A map",
            ]
        ],
    }


def test_code_blocks_are_coloured_and_unknown_languages_stay_plain(place: DashboardHome) -> None:
    assert owner_words_display(place, '```json\n{"count": 2, "letter": "a"}\n```\n\n```diff\n+new\n-old\n```\n\n```no-such-language\n    exact text\n```') == {
        "parts": [
            ["pre", None, ["code", None, "{", ["span", "key", '"count"'], ": ", ["span", "number", "2"], ", ", ["span", "key", '"letter"'], ": ", ["span", "text", '"a"'], "}\n"]],
            ["pre", None, ["code", None, ["span", "added", "+new"], "\n", ["span", "removed", "-old"], "\n"]],
            ["pre", None, ["code", None, "    exact text\n"]],
        ]
    }


def test_code_colouring_discards_partial_results_after_its_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([0.0, 0.1, 0.4, 0.5])
    monkeypatch.setattr(_text_parts, "monotonic", lambda: next(ticks, 0.6), raising=False)
    lexer_type = type(get_lexer_by_name("python"))
    tokenize = lexer_type.get_tokens_unprocessed
    read_tokens: list[str] = []

    def tokens(lexer: Lexer, text: str):
        for position, kind, value in tokenize(lexer, text):
            read_tokens.append(value)
            yield position, kind, value

    monkeypatch.setattr(lexer_type, "get_tokens_unprocessed", tokens)
    text = "return 3 # example\n"
    assert _text_parts.code_parts(text, lexer_type, 0.3) == [["pre", None, ["code", None, text]]]
    assert read_tokens == ["return", " "]


@pytest.mark.parametrize("markdown", [False, True], ids=["file", "markdown-fence"])
def test_yaml_colouring_stops_at_the_common_language_limit(markdown: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_text_parts, "monotonic", lambda: 0.0)
    limit = 32 * 1024
    comment = "# " + "a" * (limit - 4)
    below = f"{comment}\n"
    above = f"{comment}aa\n"
    name = "sample.md" if markdown else "sample.yaml"
    below_source = f"```yaml\n{below}```" if markdown else below
    above_source = f"```yaml\n{above}```" if markdown else above

    assert _text_parts.file_parts(name, below_source, markdown=markdown) == [["pre", None, ["code", None, ["span", "comment", comment], "\n"]]]
    assert _text_parts.file_parts(name, above_source, markdown=markdown) == [["pre", None, ["code", None, above]]]


def test_code_colouring_limits_name_installed_lexers() -> None:
    assert all(find_lexer_class(name) is not None for name in _text_parts._CODE_LIMITS)


@pytest.mark.parametrize("nested", [False, True], ids=["direct", "inside-markdown-example"])
def test_unlisted_lexer_keeps_short_markdown_code_plain(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, nested: bool) -> None:
    lexer_type = type(get_lexer_by_name("mako"))
    monkeypatch.setattr(lexer_type, "get_tokens_unprocessed", lambda *_: pytest.fail("The lexer should not be entered"))
    text = "Short template\n"
    fence = f"```mako\n{text}```"
    if nested:
        assert owner_words_display(place, f"~~~~markdown\n{fence}\n~~~~") == {
            "parts": [["pre", None, ["code", None, ["span", "text", "```mako"], "\n", ["span", "text", text + "```\n"]]]],
        }
    else:
        assert owner_words_display(place, fence) == {"parts": [["pre", None, ["code", None, text]]]}


def test_markdown_fences_share_one_colouring_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    elapsed = 0.0
    entered: list[str] = []
    lexer_type = type(get_lexer_by_name("python"))
    tokenize = lexer_type.get_tokens_unprocessed

    def tokens(lexer: Lexer, source: str):
        nonlocal elapsed
        entered.append(source)
        elapsed += 0.25
        yield from tokenize(lexer, source)

    monkeypatch.setattr(lexer_type, "get_tokens_unprocessed", tokens)
    monkeypatch.setattr(_text_parts, "monotonic", lambda: elapsed)
    snippets = [f"# Section {number}\n" for number in range(5)]
    text = "\n".join(f"```python\n{snippet}```\n" for snippet in snippets)

    assert _text_parts.file_parts("sample.md", text, markdown=True) == [
        ["pre", None, ["code", None, ["span", "comment", "# Section 0"], "\n"]],
        ["pre", None, ["code", None, ["span", "comment", "# Section 1"], "\n"]],
        ["pre", None, ["code", None, ["span", "comment", "# Section 2"], "\n"]],
        ["pre", None, ["code", None, snippets[3]]],
        ["pre", None, ["code", None, snippets[4]]],
    ]
    assert entered == snippets[:4]


def test_numbered_markdown_lists_keep_their_first_number(place: DashboardHome) -> None:
    assert owner_words_display(place, "3. First\n4. Second") == {"parts": [["ol", 3, ["li", None, "First"], ["li", None, "Second"]]]}


def test_line_breaks_of_the_owner_stay(place: DashboardHome) -> None:
    assert owner_words_display(place, "First\nSecond  \nThird\n\nFourth") == {
        "parts": [["p", None, "First", ["br", None], "Second", ["br", None], "Third"], ["p", None, "Fourth"]],
    }


def test_the_terminal_shows_history_words_before_artifacts(place: DashboardHome) -> None:
    shop = place.project("shop")
    artifact(shop)
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    name = "20260719-1000-backlog-idea.md"
    (folder / name).write_bytes(
        f'---\r\nlegion-history: 1\r\nkind: "backlog"\r\nid: "{GOAL}"\r\ntitle: "Idea"\r\noutcome: "dropped"\r\n'
        'closed: "2026-07-19T10:00:00Z"\r\nparkedBecause: "*Wait*\\nsecond line"\r\n'
        f'artifactIds: ["{PACK}"]\r\n---\r\n> **Keep**\r\n>\r\n> - This\r\n'.encode(),
    )
    address = f"{repo_key(shop)}/history"
    book = DashboardPage(report(place), color=False).read(f"{address}/{name}")
    [grid] = [piece for piece in book.view(f"project:{address}").pieces if isinstance(piece, BoxGrid)]
    [panel] = [row.detail for column in grid.columns for box in column for row in box.rows]
    assert panel is not None
    text = drawn_view(panel)
    words = ("Why it was parked", "*Wait*", "second line", "Your words", "**Keep**", "- This", "Artifacts", "Evidence")
    assert [text.index(word) for word in words] == sorted(text.index(word) for word in words)


PACK = "20260501-100200-a001"
ARTIFACT_NAME = "Notes #+%& é.md"


def artifact(folder: Path, title: str = "Evidence", *, identifier: str = PACK, **fields: object) -> Path:
    pack = folder / ".legion/docs" / identifier
    write_json(pack / "index.json", {"title": title, **fields})
    return pack


def attach_pack(shop: Path, key: str, pack: Path) -> None:
    state = shop / ".legion/state"
    candidates = [state / "goals" / key / "goal.json", state / "backlog" / f"{key}.json"]
    if "/" in key:
        milestone, number = key.split("/")
        candidates.extend(state.glob(f"goals/*/milestones/{milestone}/tasks/{number}.json"))
    else:
        candidates.extend(state.glob(f"goals/*/milestones/{key}/milestone.json"))
    [path] = [path for path in candidates if path.is_file()]
    data = json.loads(path.read_bytes())
    data.setdefault("artifactIds", []).append(pack.name)
    write_json(path, data)


def archive_work(shop: Path, kind: str, identifier: str, inside: str = "", *, artifacts: tuple[str, ...] = ()) -> None:
    folder = shop / ".legion/state/history"
    folder.mkdir(exist_ok=True, parents=True)
    (folder / f"20260719-1000-{kind}-fixture.md").write_text(
        f'---\nlegion-history: 1\nkind: "{kind}"\nid: "{identifier}"\ntitle: "Shop work"\noutcome: "done"\nclosed: "2026-07-19T10:00:00Z"\nartifactIds: {json.dumps(artifacts)}\n---\n{inside}',
        encoding="utf-8",
    )


def pack_history_panel(place: DashboardHome, shop: Path, name: str = "Shop work") -> str:
    address = f"{repo_key(shop)}/history"
    page = DashboardPage(report(place), color=False).read(address).view(f"project:{address}")
    rows = [row for grid in page.pieces if isinstance(grid, BoxGrid) for column in grid.columns for box in column for row in box.rows]
    row = next(row for row in rows if row.label.text == name)
    assert row.detail is not None
    return drawn_view(row.detail)


def test_open_work_items_show_their_artifacts(place: DashboardHome) -> None:
    shop = place.project("shop", "Shop goal", "Payment")
    milestones = shop / f".legion/state/goals/{GOAL}/milestones"
    write_tasks(milestones / MILESTONE, GOAL, MILESTONE, [("1", "Receipt", "active", None)])
    dropped = "20260502-100000-b001"
    write_json(milestones / dropped / "milestone.json", item(dropped, "Old idea", "dropped", goalId=GOAL))
    backlog = "20260502-100100-c001"
    write_json(shop / f".legion/state/backlog/{backlog}.json", item(backlog, "Gift cards", "open", origin="owner", reason="Consider this later."))
    for index, (identifier, title) in enumerate(
        [(GOAL, "Shop notes"), (MILESTONE, "Payment notes"), (MILESTONE, "Payment diagram"), (f"{MILESTONE}/1", "Receipt notes"), (backlog, "Gift card notes"), (dropped, "Old notes")]
    ):
        attach_pack(shop, identifier, artifact(shop, title, identifier=f"20260503-100000-a00{index}"))

    key = repo_key(shop)
    book = DashboardPage(report(place), color=False).read(key)
    current = next(box for piece in book.view(f"project:{key}").pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column if box.title.text == "Milestone in work")
    assert all(cell.text != "2 artifacts" for cell in current.intro)
    assert current.detail is not None
    current_panel = drawn_view(current.detail)
    assert "Artifacts\nPayment diagram\nPayment notes" in current_panel
    assert "1 artifact" in current_panel
    task = next(row for row in current.rows if "Receipt" in row.label.text)
    assert task.detail is not None
    assert "Artifacts\nReceipt notes" in drawn_view(task.detail)

    goals = drawn_view(book.view(f"project:{key}/goals"))
    assert "Shop notes" not in goals
    panel = drawn_view(goals_preview(place, shop, f"goal:{GOAL}"))
    assert panel.index("Close-out") < panel.index("Artifacts")
    assert all(name in panel for name in ("Shop notes", "Payment diagram", "Payment notes", "Receipt notes"))
    assert "Old idea" not in panel
    assert "Old notes" not in panel

    backlog_address = f"{key}/backlog"
    [browser_row] = browser_read(place, backlog_address)["display"]["project"]["backlog"]["rows"]
    assert browser_row["artifacts"] == "1 artifact"
    backlog_view = DashboardPage(report(place), color=False).read(f"{backlog_address}/{backlog}").view(f"project:{backlog_address}")
    assert "Gift card notes" not in drawn_view(backlog_view)
    assert "1 artifact" not in drawn_view(backlog_view)
    [backlog_row] = [row for piece in backlog_view.pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column for row in box.rows]
    assert backlog_row.detail is not None
    backlog_panel = drawn_view(backlog_row.detail)
    assert "Consider this later." in backlog_panel
    assert "Artifacts\nGift card notes" in backlog_panel
    artifacts = browser_read(place, f"{key}/artifacts")["display"]["artifacts"]["rows"]
    old = next(pack for pack in artifacts if pack["title"] == "Old notes")
    assert [user["title"] for user in old["usedBy"]] == ["Old idea"]


@pytest.mark.parametrize(("kind", "identifier"), [("goal", GOAL), ("task", f"{MILESTONE}/1"), ("backlog", GOAL)])
def test_a_work_item_lists_its_packs_after_it_is_closed(place: DashboardHome, kind: str, identifier: str) -> None:
    shop = place.project("shop")
    pack = artifact(shop)
    archive_work(shop, kind, identifier, artifacts=(pack.name,))
    assert "Artifacts\nEvidence" in pack_history_panel(place, shop)
    assert pack.is_dir()


def test_history_uses_its_header_even_when_another_item_has_the_same_id(place: DashboardHome) -> None:
    shop = place.project("shop", "Shop goal", "Payment")
    attach_pack(shop, MILESTONE, artifact(shop, "Live evidence"))
    archived = artifact(shop, "Past evidence", identifier="20260501-100300-a003")
    archive_work(shop, "milestone", MILESTONE, artifacts=(archived.name,))
    panel = pack_history_panel(place, shop)
    assert "Past evidence" in panel
    assert "Live evidence" not in panel


def test_a_pack_names_its_users_in_the_backlog_and_history(place: DashboardHome) -> None:
    shop = place.project("shop")
    pack = artifact(shop)
    backlog = "20260502-100100-c001"
    write_json(shop / f".legion/state/backlog/{backlog}.json", item(backlog, "Gift cards", "open", origin="owner", reason="Later."))
    attach_pack(shop, backlog, pack)
    archive_work(shop, "task", f"{MILESTONE}/1", artifacts=(pack.name,))
    reading = browser_read(place, f"{repo_key(shop)}/artifacts")
    [row] = reading["display"]["artifacts"]["rows"]
    assert [user["title"] for user in row["usedBy"]] == ["Gift cards", "Shop work"]
    assert row["usedBy"][1]["place"].endswith("/history/20260719-1000-task-fixture.md")


def test_artifacts_reports_a_damaged_history_entry(place: DashboardHome) -> None:
    shop = place.project("shop")
    pack = artifact(shop)
    archive_work(shop, "task", f"{MILESTONE}/1", artifacts=(pack.name,))
    name = "history/20260719-1000-task-fixture.md"
    (shop / ".legion/state" / name).write_text("---\nlegion-history: 1\n", encoding="utf-8")

    reading = browser_read(place, f"{repo_key(shop)}/artifacts")

    assert any(problem["message"].startswith(f"{name}: ") for problem in reading["data"]["problems"])
    assert "history_count" not in reading["data"]["project"]


def terminal_project(
    place: DashboardHome,
    monkeypatch: pytest.MonkeyPatch,
    check: Callable[[PipeInput, Callable[[str], list[str]]], None],
    *,
    columns: int,
    rows: int,
    interval: float = 2,
    ready: str = "Quiet",
    initial: str = "\x1b[B\r",
) -> None:
    page = DashboardPage(report(place), color=False, interval=interval)
    with terminal(monkeypatch, None, columns=columns, rows=rows) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(words: str) -> list[str]:
            def lines() -> list[str]:
                visible = shown(screen.getvalue(), columns, rows)
                return visible if any(words in line for line in visible) else []

            # After a slow read the page waits ten times as long before the next one.
            return eventually(lines, words)

        def visit() -> None:
            try:
                see(ready)
                pipe.send_text(initial)
                check(pipe, see)
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


@pytest.fixture
def terminal_limits(monkeypatch: pytest.MonkeyPatch) -> DashboardLimits:
    remotes = [f"worker-{index:02d}" for index in range(12)]
    reports = [AccountLimits(account=name, tool="codex", running=0, state="current", rows=[LimitRow(window="7d", used="20%")]) for name in ("codex-a", "codex-b", "codex-c", "codex-d")]
    reports[1] = reports[1].model_copy(update={"plan": "plus", "pool": ["codex-b", "sandbox", *remotes], "kinds": {"sandbox": "container", **dict.fromkeys(remotes, "remote")}})
    reading = DashboardLimits(subscriptions=browser_limits(reports, datetime.now(UTC), grouped=True))
    monkeypatch.setattr(HostClient, "dashboard_limits", lambda _client: reading.model_copy(deep=True))
    return reading


@pytest.mark.usefixtures("terminal_limits")
@pytest.mark.parametrize("key", ["\r", "\x1b", "\x1b[D"])
def test_terminal_limits_popup_covers_its_column_and_closes(
    place: DashboardHome,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
) -> None:
    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("❯ Limits")
        pipe.send_text("\r")
        see("codex-b · local")
        pipe.send_text("\x1b")
        see("❯ Limits")
        pipe.send_text("\x1b[B\x1b[C")
        before = see("╮  ╭─ ❯")
        top = next(index for index, line in enumerate(before) if "❯" in line and "╭─" in line)
        pipe.send_text("\r")
        opened = see("↗ worker-11")
        assert "│" in opened[top]
        assert "╭" in opened[top]
        assert any("⌂ codex-b" in line and "local" in line for line in opened)
        assert any("▣ sandbox" in line and "container" in line for line in opened)
        assert any("Week" in line and "80%" in line for line in opened)
        assert all("codex-d" not in line for line in opened)
        left = before[top].index("╭─ ❯")
        bottom = next(index for index in range(top, len(opened)) if opened[index][left : left + 1] == "╰")
        week = next(index for index in range(top, bottom) if "Week" in opened[index][left : left + 36])
        assert opened[week].index("▰", left) == opened[week + 1].index("not started", left)
        for index, (original, updated) in enumerate(zip(before[:-2], opened[:-2], strict=True)):
            if top <= index <= bottom:
                assert original.ljust(left)[:left] == updated.ljust(left)[:left]
                assert original[left + 36 :] == updated[left + 36 :]
            else:
                assert original == updated
        assert "[Enter] Close  [Esc] Close" in opened[-1]
        pipe.send_text(key)
        closed = see("[Enter] Open")
        assert all("worker-11" not in line for line in closed)
        assert "codex-d" in "\n".join(closed)
        assert closed[top].index("❯") == (left - 35 if key == "\x1b[D" else left + 3)

    terminal_project(place, monkeypatch, check, columns=104, rows=29, ready="codex-d", initial="\r")


def test_terminal_limits_popup_covers_a_short_box_beside_a_tall_one(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, terminal_limits: DashboardLimits) -> None:
    assert terminal_limits.subscriptions is not None
    short, tall, *_ = terminal_limits.subscriptions
    assert len(short.accounts) == 1
    tall.windows.insert(0, tall.windows[0].model_copy(update={"label": "5 hours"}))

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("❯ Limits")
        pipe.send_text("\x1b[B")
        closed = see("╭─ ❯")
        top, left = next((index, line.index("╭─ ❯")) for index, line in enumerate(closed) if "╭─ ❯" in line)
        bottom = next(index for index in range(top, len(closed)) if closed[index][left : left + 1] == "╰")
        assert closed[bottom][left + 38 :].startswith("╰")
        pipe.send_text("\r")
        opened = see("[Enter] Close  [Esc] Close")
        assert [index for index in range(top, bottom + 1) if opened[index][left : left + 1] == "╰"] == [bottom]
        assert [line[left + 36 :] for line in opened[top : bottom + 1]] == [line[left + 36 :] for line in closed[top : bottom + 1]]

    terminal_project(place, monkeypatch, check, columns=104, rows=29, ready="codex-d", initial="\r")


def test_terminal_limits_arrows_reach_the_end_of_a_shorter_row(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, terminal_limits: DashboardLimits) -> None:
    assert terminal_limits.subscriptions is not None
    terminal_limits.subscriptions.extend(browser_limits([AccountLimits(account="codex-e", tool="codex", running=0, state="unknown", rows=[])], datetime.now(UTC)))

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        def selected_account(account: str) -> None:
            pipe.send_text("\r")
            opened = see("[Enter] Close  [Esc] Close")
            top, left = next((index, line.index("╭─ ❯")) for index, line in enumerate(opened) if "╭─ ❯" in line)
            assert account in opened[top + 2][left : left + 36]
            pipe.send_text("\x1b")
            see("[Enter] Open")

        see("❯ Limits")
        pipe.send_text("\x1b[B\x1b[C\x1b[C")
        selected_account("codex-c")
        pipe.send_text("\x1b[B")
        selected_account("codex-e")
        pipe.send_text("\x1b[A")
        selected_account("codex-b")

    terminal_project(place, monkeypatch, check, columns=136, rows=29, ready="codex-e", initial="\r")


@pytest.mark.parametrize("columns", [24, 32])
def test_terminal_limits_popup_tracks_refresh_and_uses_the_available_height(
    place: DashboardHome,
    monkeypatch: pytest.MonkeyPatch,
    terminal_limits: DashboardLimits,
    columns: int,
) -> None:
    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("❯ Limits")
        pipe.send_text("\x1b[B\x1b[B")
        before = see("╭─ ❯")
        pipe.send_text("\r")
        opened = see("│   and ")
        assert next(index for index, line in enumerate(opened) if "╭─ ❯" in line) < next(index for index, line in enumerate(before) if "╭─ ❯" in line)
        assert "[Enter/Esc] Close" in opened[-1]
        accounts_shown = sum("⌂ " in line or "▣ " in line or "↗ " in line for line in opened)
        assert any(f"and {14 - accounts_shown} more" in line for line in opened)
        assert any("Week" in line and "80%" in line for line in opened)
        assert terminal_limits.subscriptions is not None
        subscription = terminal_limits.subscriptions[1]
        subscription.heading = "Codex Pro"
        see("Codex Pro")
        assert "[Enter/Esc] Close" in see("Codex Pro")[-1]
        terminal_limits.subscriptions = [item for item in terminal_limits.subscriptions if item is not subscription]
        closed = see("[Enter] Open")
        assert all("Codex Pro" not in line for line in closed)

    terminal_project(place, monkeypatch, check, columns=columns, rows=16, interval=0.1, ready="codex-a", initial="\r")


def terminal_artifacts(
    place: DashboardHome, monkeypatch: pytest.MonkeyPatch, owner: str, check: Callable[[PipeInput, Callable[[str], list[str]]], None], *, columns: int = 116, page_name: str = "Artifacts"
) -> None:
    def visit(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("│ " + owner)
        see(page_name)
        steps = {"Documents": 3, "Artifacts": 4, "History": 5}[page_name] if owner == "shop" else 1
        pipe.send_text("\x1b[D" + "\x1b[B" * steps + "\r")
        see(f"{owner} › {page_name}")
        check(pipe, see)

    terminal_project(place, monkeypatch, visit, columns=columns, rows=36, interval=0.1)


@pytest.mark.parametrize(
    ("name", "content", "last_line"),
    [
        ("numbers.json", '{\n  "first": 1,\n  "second": 2\n}\n', '"second": 2'),
        ("choices.md", "# Choices\n\n- First option\n\n| Price | Good for |\n| --- | --- |\n| 10 | Small shops |\n", "Small shops"),
    ],
)
def test_terminal_artifact_shows_the_file_below_its_named_divider(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, name: str, content: str, last_line: str) -> None:
    pack = artifact(place.project("shop"))
    (pack / name).write_text(content, encoding="utf-8")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\r\r\r")
        screen = see(last_line)
        assert any(f"▸ {name}" in line for line in screen)
        assert any(f"├─ {name} " in line and "┤" in line for line in screen)
        assert any("╭─ Evidence" in line and "╮" in line for line in screen)
        if name.endswith(".json"):
            assert any('"first": 1,' in line and '"second":' not in line for line in screen)
        else:
            assert any("Choices" in line and "# Choices" not in line for line in screen)
            assert any("• First option" in line for line in screen)
            assert any("Price" in line and "Good for" in line and "|" not in line for line in screen)

    terminal_artifacts(place, monkeypatch, "shop", check)


def test_terminal_arrows_stay_in_the_covered_preview(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    (artifact(shop) / "note.txt").write_text("Opened evidence", encoding="utf-8")
    artifact(shop, "Other pack", identifier="20260501-100200-a002")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\r")
        assert all("[/] Search" not in line for line in see("Enter on a file"))
        pipe.send_text("/other\r")
        pipe.send_text("\x1b[B")
        see("❯  note.txt")
        pipe.send_text("\r")
        see("Opened evidence")
        pipe.send_text("\x1b")
        see("Enter on a file")
        pipe.send_text("\x1b")
        screen = see("Other pack")
        assert all("╭─ Evidence" not in line for line in screen)

    terminal_artifacts(place, monkeypatch, "shop", check, columns=94)


def test_terminal_unpin_moves_the_selection_without_a_notice(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    artifact(shop, "Earlier", pinned=True)
    artifact(shop, "Later", pinned=True, identifier="20260501-100200-a002")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\x1b[C")
        see("[Pinned 2]")
        pipe.send_text("p")
        screen = see("[Pinned 1]")
        assert any("❯★ Later" in line for line in screen)
        assert all("is no longer shown." not in line for line in screen)

    terminal_artifacts(place, monkeypatch, "shop", check)


def test_typing_p_in_a_search_does_not_pin(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    pack = artifact(place.project("shop"), "Pack evidence") / "index.json"

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\x1b[C\x1b[C/P")
        see("/P")
        pipe.send_text("\r")
        assert json.loads(pack.read_bytes()) == {"title": "Pack evidence"}

    terminal_artifacts(place, monkeypatch, "shop", check)


def test_pasted_search_keeps_words_and_emoji(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    artifact(place.project("shop"), "Report 08", description="👩‍💻")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("/\x1b[200~Report\n\t\u00a008\x01 👩‍💻\x1b[201~")
        screen = see("/Report   08")
        assert any("Report 08" in line for line in screen)

    terminal_artifacts(place, monkeypatch, "shop", check)


def test_long_search_shows_its_end_on_one_line(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    artifact(place.project("shop"))

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("/\x1b[200~" + "x" * 150 + " tail\x1b[201~")
        screen = see(" tail")
        [line] = [line for line in screen if "xxx" in line]
        assert " tail" in line

    terminal_artifacts(place, monkeypatch, "shop", check)


@pytest.mark.integration
def test_terminal_keeps_a_file_through_a_failed_pack_list(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    pack = artifact(shop, "Evidence")
    note = pack / "note.txt"
    note.write_text("Opened evidence", encoding="utf-8")
    index = pack / "index.json"
    second = artifact(shop, "Other", identifier="20260501-100200-a002")
    assert second != pack

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\r")
        see("╭─ Evidence")
        pipe.send_text("\r\r")
        see("Opened evidence")
        index.write_text("{", encoding="utf-8")
        assert any("Opened evidence" in line for line in see("Artifacts    1"))
        note.unlink()
        (second / "index.json").write_text("{", encoding="utf-8")
        write_json(index, {"title": "Evidence"})
        lines = see("is no longer shown.")
        assert any("╭─ Evidence" in line for line in lines)
        assert all("Opened evidence" not in line for line in lines)

    terminal_artifacts(place, monkeypatch, "shop", check)


def test_a_guardian_that_needs_repair_still_shows_its_packs(place: DashboardHome) -> None:
    place.guardian("River")
    guardian = place.home / ".legion/guardians/river"
    pack = guardian / "docs" / PACK
    write_json(pack / "index.json", {"title": "Evidence"})
    (guardian / "guardian.json").write_text("{", encoding="utf-8")

    reading = browser_read(place, "guardian:river/artifacts")
    assert reading["display"]["guardian_repairs"]["ids"] == ["river"]
    assert reading["display"]["artifacts"]["rows"][0]["title"] == "Evidence"


def test_packs_stay_after_a_new_name(place: DashboardHome) -> None:
    place.guardian("River")
    pack = place.home / ".legion/guardians/river/docs" / PACK
    write_json(pack / "index.json", {"title": "Evidence"})
    address = "guardian:river/artifacts"
    page = DashboardPage(report(place), color=False)
    assert "River › Artifacts" in drawn_view(page.read(address).view(address))

    place.stores.guardians.edit_guardian("river", lambda guardian: replace(guardian, name="Brook"))

    renamed = drawn_view(page.read(address).view(address))
    assert "Brook › Artifacts" in renamed
    assert "Evidence" in renamed
    assert pack.is_dir()


def test_an_opened_pack_shows_names_and_sizes_and_reads_no_file(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    (artifact(shop) / "note.txt").write_bytes(b"Private fixture")
    address = f"{repo_key(shop)}/artifacts"
    read_file = Mock(side_effect=AssertionError("The file was not opened"))
    monkeypatch.setattr(Packs, "read", read_file)
    display = browser_read(place, address)["display"]["artifacts"]
    assert display["rows"][0]["files"][0]["size"] == 15
    view = DashboardPage(report(place), color=False).read(address).view(f"project:{address}")
    (grid,) = (piece for piece in view.pieces if isinstance(piece, BoxGrid))
    detail = grid.columns[0][0].rows[0].detail
    assert detail is not None
    assert "note.txt" in drawn_view(detail)
    assert "15 B" in drawn_view(detail)
    assert "Private fixture" not in drawn_view(detail)
    read_file.assert_not_called()


def test_a_file_in_a_folder_of_an_artifact_has_its_path_in_the_address(place: DashboardHome) -> None:
    shop = place.project("shop")
    drawing = artifact(shop) / "drawings/phone/menu.txt"
    drawing.parent.mkdir(parents=True)
    drawing.write_bytes(b"Menu")
    address = f"{repo_key(shop)}/artifacts"
    file = f"{address}/{PACK}/drawings/phone/menu.txt"
    [row] = browser_read(place, file)["display"]["artifacts"]["rows"]
    assert [(entry["name"], entry["address"]) for entry in row["files"]] == [("drawings/phone/menu.txt", file)]
    assert "drawings/phone/menu.txt" in row["searchText"]
    assert artifact_address(file) == (repo_key(shop), PACK, "drawings/phone/menu.txt")
    assert artifact_address(f"{address}/{PACK}/drawings/../index.json") is None
    assert artifact_address(f"{address}/{PACK}/drawings//menu.txt") is None
    assert Packs(shop / ".legion/docs", shop, shop / ".legion").read(PACK, "drawings/phone/menu.txt") == (b"Menu", None)


def test_the_json_answer_does_not_list_packs(place: DashboardHome) -> None:
    shop = place.project("shop")
    before = report(place, project=shop).read().data.model_dump(exclude={"read_at"})
    artifact(shop)
    after = report(place, project=shop).read().data.model_dump(exclude={"read_at"})
    assert before == after
    assert browser_read(place, repo_key(shop))["display"]["artifacts"]["rows"][0]["title"] == "Evidence"


def test_a_removed_file_closes_only_its_panel(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    source = artifact(shop, description="Pack details") / "notes.md"
    source.write_bytes(b"# Opened fixture")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\r")
        see("notes.md")
        pipe.send_text("\r\r")
        see("Opened fixture")
        _files.delete_file(source)
        see("is no longer shown.")
        see("╭─ Evidence")

    terminal_artifacts(place, monkeypatch, "shop", check)


def test_a_request_during_a_read_runs_again_without_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    started, release = Event(), Event()
    seen: list[str] = []

    def load() -> str:
        if started.is_set():
            return "Second read"
        started.set()
        eventually(release.is_set, "the second request arrived", timeout=5)
        return "First read"

    def publish(value: str) -> None:
        seen.append(value)
        if len(seen) == 2:
            app.exit()

    async def request() -> None:
        await asyncio.to_thread(eventually, started.is_set, "the first read started", timeout=5)
        reading.request()
        release.set()

    def start() -> None:
        reading.watch(app)
        app.create_background_task(request())

    async def run_page() -> None:
        await asyncio.wait_for(app.run_async(pre_run=start), timeout=5)

    with terminal(monkeypatch, None):
        app = Application[None]()
        reading = PageReload(load, publish, interval=60, initial=True)
        asyncio.run(run_page())
    assert seen == ["First read", "Second read"]


def test_p_switches_the_pin_of_the_chosen_pack(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    other = artifact(shop, "Earlier", identifier="20260501-100200-b002") / "index.json"
    chosen = artifact(shop, "Evidence") / "index.json"
    (chosen.parent / "note.txt").write_text("Opened evidence", encoding="utf-8")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\x1b[B\r\r\r")
        see("Opened evidence")
        pipe.send_text("p")
        eventually(lambda: b'"pinned":true' in _files.read_bytes(chosen), "The chosen pack was pinned", timeout=5)
        assert any("Opened evidence" in line for line in see("★"))
        pipe.send_text("P")
        eventually(lambda: b'"pinned":false' in _files.read_bytes(chosen), "The chosen pack was unpinned", timeout=5)
        assert json.loads(other.read_bytes()) == {"title": "Earlier"}

    terminal_artifacts(place, monkeypatch, "shop", check)


@pytest.mark.integration
@pytest.mark.parametrize("running", [True, False])
def test_enter_on_a_video_opens_the_browser_at_the_file(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, running: bool) -> None:
    shop = place.project("shop")
    name = "walk & look.mp4"
    pack = artifact(shop)
    (pack / name).write_bytes(b"video fixture")
    (pack / "note.txt").write_text("Earlier file contents", encoding="utf-8")
    opener = Mock(return_value=True)
    monkeypatch.setattr(webbrowser, "open", opener)
    code = "dc-" + "b" * 64
    if running:
        state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
        monkeypatch.setattr(ServiceFolder, "held", lambda _: True)
        monkeypatch.setattr(ServiceFolder, "read", lambda _: state)
        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_: httpx.Response(200, json={"code": code}))

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        pipe.send_text("\r")
        see(name)
        pipe.send_text("\r\r")
        see("Earlier file contents")
        pipe.send_text("\x1b[B\r")
        if running:
            eventually(lambda: opener.called, "The browser opened", timeout=5)
        else:
            see("The dashboard needs the Legion service.")
        assert all("Earlier file contents" not in line for line in see("Enter on a file shows it here."))

    terminal_artifacts(place, monkeypatch, "shop", check)
    if running:
        opener.assert_called_once()
        url = urlsplit(opener.call_args.args[0])
        assert url.path == "/dashboard"
        assert not url.query
        assert parse_qs(url.fragment) == {"code": [code], "place": [f"{repo_key(shop)}/artifacts/{PACK}/{name}"]}
    else:
        opener.assert_not_called()


def test_markdown_artifact_files_do_not_use_the_owners_words_cache() -> None:
    owner_words = "# Saved words"
    _text_parts.markdown_parts(owner_words)
    before = _text_parts.markdown_parts.cache_info()
    assert _text_parts.file_parts("fixture.md", "# Artifact cache fixture", markdown=True) == [["h4", None, "Artifact cache fixture"]]
    assert _text_parts.markdown_parts.cache_info() == before
    _text_parts.markdown_parts(owner_words)
    assert _text_parts.markdown_parts.cache_info().hits == before.hits + 1


def test_a_listed_hard_link_shows_the_read_error_in_the_terminal(place: DashboardHome) -> None:
    shop = place.project("shop")
    source = artifact(shop) / "source.txt"
    source.write_bytes(b"Fixture")
    source.with_name("linked.txt").hardlink_to(source)
    page = f"{repo_key(shop)}/artifacts"
    book = DashboardPage(report(place), color=False).read(f"{page}/{PACK}/linked.txt")
    (grid,) = (piece for piece in book.view(f"project:{page}").pieces if isinstance(piece, BoxGrid))
    pack = grid.columns[0][0].rows[0].detail
    assert pack is not None
    file = next(piece.opener for piece in pack.pieces if isinstance(piece, ListPiece) and piece.opener and piece.opener.id.endswith("/linked.txt"))
    assert file.detail is not None
    assert "This file could not be read. Try again." in drawn_view(file.detail)


def document_page(place: DashboardHome, shop: Path) -> dict:
    return browser_read(place, f"{repo_key(shop)}/documents")["display"]["documents"]


def document_git(repo: Path, *args: str) -> str:
    git = shutil.which("git")
    assert git is not None
    return subprocess.check_output(
        [git, "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
        encoding="utf-8",
    ).strip()


def commit_document(repo: Path, name: str, content: str) -> Path:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    document_git(repo, "add", "--", name)
    document_git(repo, "commit", "-qm", "Document")
    return target


@pytest.fixture
def document_repo(tmp_path: Path, request: pytest.FixtureRequest) -> tuple[DashboardHome, Path]:
    home = DashboardHome(tmp_path)
    repo = home.project("shop")
    object_format = getattr(request, "param", "sha1")
    document_git(repo, "init", "-q", f"--object-format={object_format}")
    return home, repo


@pytest.mark.integration
@pytest.mark.parametrize("head", ["loose", "packed", "packed-with-directory", "detached"])
def test_only_committed_documents_are_listed(document_repo: tuple[DashboardHome, Path], head: str) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/design/Plan.md", "Committed")
    commit_document(repo, "other.txt", "Outside")
    if head in {"packed", "packed-with-directory"}:
        ref = document_git(repo, "symbolic-ref", "HEAD")
        document_git(repo, "pack-refs", "--all")
        if head == "packed-with-directory":
            (repo / ".git" / ref).mkdir(parents=True)
    elif head == "detached":
        document_git(repo, "checkout", "--detach", "-q")
    (repo / "docs/design/draft.md").write_text("Draft", encoding="utf-8")
    document_git(repo, "add", "--", "docs/design/draft.md")
    documents = document_page(home, repo)
    (folder,) = documents["rows"]
    assert folder["title"] == "design"
    assert [file["name"] for file in folder["files"]] == ["Plan.md"]
    address = f"{repo_key(repo)}/documents"
    book = DashboardPage(report(home), color=False).read(address)
    assert "Documents" in drawn_view(book.view(f"project:{address}"))


@pytest.mark.integration
def test_links_and_submodules_are_not_offered(document_repo: tuple[DashboardHome, Path]) -> None:
    home, repo = document_repo
    note = commit_document(repo, "docs/note.txt", "Fixture")
    blob = document_git(repo, "hash-object", str(note))
    commit = document_git(repo, "rev-parse", "HEAD")
    document_git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob},docs/link")
    document_git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},docs/module")
    document_git(repo, "commit", "-qm", "Other entries")
    (folder,) = document_page(home, repo)["rows"]
    assert [file["name"] for file in folder["files"]] == ["note.txt"]
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(home.stores, home.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        for name in ("link", "module", "../note.txt", "NOTE.txt"):
            response = door.render_file(repo_key(repo), None, name)
            assert isinstance(response, Response)
            assert response.status_code == 404


@pytest.mark.integration
@pytest.mark.parametrize("document_repo", ["sha1", "sha256"], indirect=True)
def test_a_document_opens_as_it_was_committed(document_repo: tuple[DashboardHome, Path]) -> None:
    home, repo = document_repo
    name = "docs/design/Plan #1.txt"
    note = commit_document(repo, name, "Committed text")
    worktree = home.root / "worktree"
    document_git(repo, "worktree", "add", "-qb", "topic", str(worktree))
    commit_document(worktree, name, "Linked worktree text")
    note.write_text("Uncommitted text", encoding="utf-8")
    home.guardian("River")
    home.run("run", "river", worktree, "Compare")
    (folder,) = document_page(home, repo)["rows"]
    (file,) = folder["files"]
    assert file["version"] == document_git(repo, "rev-parse", f"HEAD:{name}")
    document_git(repo, "replace", file["version"], document_git(worktree, "rev-parse", f"HEAD:{name}"))
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(home.stores, home.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        query = urlencode({"place": file["address"]}).encode()
        response = asyncio.run(door.file(Request({"type": "http", "query_string": query}), FileQuery(place=file["address"])))
    assert response.status_code == 200
    assert b"Committed text" in bytes(response.body)
    view = DashboardPage(report(home), color=False).read(file["address"]).view(f"project:{repo_key(repo)}/documents")
    grid = next(piece for piece in view.pieces if isinstance(piece, BoxGrid))
    folder_view = next(box for box in grid.columns[0] if box.id == "documents").rows[0].detail
    assert folder_view is not None
    (row,) = (piece.opener for piece in folder_view.pieces if isinstance(piece, ListPiece) and piece.opener is not None)
    assert row.detail is not None
    assert "Committed text" in drawn_view(row.detail)


@pytest.mark.integration
def test_a_folder_named_docs_inside_docs_keeps_its_own_row(document_repo: tuple[DashboardHome, Path]) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/README.md", "Root")
    commit_document(repo, "docs/docs/deeper/inside.md", "Nested")
    folder, root_file = document_page(home, repo)["rows"]
    assert (folder["title"], root_file["title"]) == ("docs", "README.md")
    assert folder["files"][0]["name"] == "deeper/inside.md"
    assert root_file["files"][0]["name"] == "README.md"


@pytest.mark.integration
def test_a_large_file_pointer_is_shown_as_text(document_repo: tuple[DashboardHome, Path]) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/sample.mp4", "version https://git-lfs.github.com/spec/v1\nsize 1000000000\n")
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(home.stores, home.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        response = door.render_file(repo_key(repo), None, "sample.mp4")
    assert isinstance(response, Response)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert b"version https://git-lfs.github.com/spec/v1" in bytes(response.body)


@pytest.mark.integration
def test_a_project_without_git_or_docs_says_so(document_repo: tuple[DashboardHome, Path]) -> None:
    home, repo = document_repo
    nested = home.project("shop/nested")
    for project in (home.project("plain"), nested):
        assert document_page(home, project)["message"] == "No documents are kept in Git here."
    documents = document_page(home, repo)
    assert documents["failed"]
    assert documents["message"] == "The documents could not be read from the last commit."
    commit_document(repo, "outside.txt", "Outside")
    assert document_page(home, repo)["message"] == "No documents are kept in Git here."


@pytest.mark.integration
def test_project_documents_show_in_a_shallow_clone(document_repo: tuple[DashboardHome, Path]) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Fixture")
    document_git(repo, "clone", "-q", "--no-local", "--depth=1", str(repo), str(home.root / "shallow"))
    clone = home.project("shallow")
    assert document_git(clone, "rev-parse", "--is-shallow-repository") == "true"
    hooks = clone / ".git/hooks"
    elsewhere = home.root / "hooks"
    hooks.rename(elsewhere)
    make_link(hooks, elsewhere)
    (folder,) = document_page(home, clone)["rows"]
    assert [file["name"] for file in folder["files"]] == ["note.txt"]


@pytest.mark.integration
def test_documents_are_listed_while_git_tidies_up(document_repo: tuple[DashboardHome, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    _, repo = document_repo
    commit_document(repo, "docs/note.txt", "Fixture")
    objects = repo / ".git/objects"
    (objects / "tidy").mkdir()
    (objects / "maintenance.lock").touch()
    scandir = os.scandir

    def tidied(path: str | Path) -> Iterable[os.DirEntry[str]]:
        if path != objects:
            return scandir(path)
        entries = list(scandir(path))
        (objects / "tidy").rmdir()
        (objects / "maintenance.lock").unlink()
        return entries

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", tidied)
        documents = _project_docs.list_documents(repo)
    assert [file.path for file in documents.files] == ["note.txt"]


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["parent-path", "absolute-path", "long-name", "non-hex", "symbolic-branch"])
def test_project_documents_refuse_a_crafted_head(document_repo: tuple[DashboardHome, Path], kind: str) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Fixture")
    document = _project_docs.list_documents(repo).file("note.txt")
    git = repo / ".git"
    commit = document_git(repo, "rev-parse", "HEAD") + "\n"
    branch = document_git(repo, "symbolic-ref", "HEAD")
    (git / "config").write_text(commit, encoding="ascii")
    absolute = home.root / "outside-ref"
    absolute.write_text(commit, encoding="ascii")
    (git / "refs/heads/alias").write_text(f"ref: {branch}\n", encoding="ascii")
    heads = {
        "parent-path": "ref: refs/heads/../../config",
        "absolute-path": f"ref: {absolute.as_posix()}",
        "long-name": "ref: refs/heads/" + "a" * 40000,
        "non-hex": "z" * 40,
        "symbolic-branch": "ref: refs/heads/alias",
    }
    (git / "HEAD").write_text(heads[kind] + "\n", encoding="utf-8")
    documents = document_page(home, repo)
    assert documents["failed"]
    assert documents["message"] == "The documents could not be read from the last commit."
    assert document.read(repo) == (None, "This file could not be read. Try again.")


@pytest.mark.integration
@pytest.mark.parametrize("loose", [False, True], ids=["head", "loose-ref"])
def test_project_documents_bound_ref_reads(document_repo: tuple[DashboardHome, Path], loose: bool) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Fixture")
    name = document_git(repo, "symbolic-ref", "HEAD") if loose else "HEAD"
    ref = repo / ".git" / name
    data = ref.read_bytes()
    ref.write_bytes(data.ljust(1024, b" "))
    assert not document_page(home, repo)["failed"]
    ref.write_bytes(data.ljust(1025, b" "))
    assert document_page(home, repo)["failed"]


@pytest.mark.integration
def test_project_documents_ignore_the_callers_git_environment(document_repo: tuple[DashboardHome, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Local fixture")
    other = home.project("other")
    document_git(other, "init", "-q")
    commit_document(other, "docs/other.txt", "Other fixture")
    other_commit = document_git(other, "rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(other / ".git/objects"))
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", str(other / ".git/objects"))
    (folder,) = document_page(home, repo)["rows"]
    assert [file["name"] for file in folder["files"]] == ["note.txt"]
    document = _project_docs.list_documents(repo).file("note.txt")
    assert document.read(repo) == (b"Local fixture", None)
    (repo / ".git/HEAD").write_text(f"{other_commit}\n", encoding="ascii")
    assert document_page(home, repo)["failed"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "setting"),
    [
        ("config", '[InClUdE]\n\tpath = "../other-config"\n'),
        ("config.worktree", '[includeIf "gitdir:**"]\n\tpath = "../other-config"\n'),
        ("config", '[includeIf\r"gitdir:**"]\n\tpath = "../other-config"\n'),
        ("config", '[remote "fixture"]\n\tPrOmIsOr = true\n'),
        ("config", "[extensions]\n\tpartialClone = fixture\n"),
        ("config", "[credential]\n\thelper = fixture\n"),
        ("config", "[lfs]\n\tfetchexclude = docs/note.txt\n"),
        ("config", "[broken line\n"),
    ],
)
def test_project_documents_ignore_git_settings(document_repo: tuple[DashboardHome, Path], name: str, setting: str) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Fixture")
    git = repo / ".git"
    (repo / "other-config").write_text("[broken include\n", encoding="utf-8")
    with (git / name).open("ab") as config:
        config.write(f"\n{setting}".encode())
    (folder,) = document_page(home, repo)["rows"]
    assert [file["name"] for file in folder["files"]] == ["note.txt"]
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(home.stores, home.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        response = door.render_file(repo_key(repo), None, "note.txt")
    assert isinstance(response, Response)
    assert response.status_code == 200
    assert b"Fixture" in bytes(response.body)


@pytest.mark.integration
def test_project_documents_fail_when_a_blob_is_missing(document_repo: tuple[DashboardHome, Path]) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Fixture")
    blob = document_git(repo, "rev-parse", "HEAD:docs/note.txt")
    blob_file = repo / ".git" / "objects" / blob[:2] / blob[2:]
    blob_file.chmod(0o600)
    blob_file.unlink()
    documents = document_page(home, repo)
    assert documents["failed"]
    assert documents["message"] == "The documents could not be read from the last commit."


@pytest.mark.integration
@pytest.mark.parametrize(
    ("layout", "entry"),
    [
        ("reftable", ""),
        ("commondir", ""),
        ("alternates", ""),
        ("gitfile", ""),
        ("link", "."),
        ("link", "HEAD"),
        ("link", "config"),
        ("link", "config.worktree"),
        ("link", "packed-refs"),
        ("link", "shallow"),
        ("link", "objects"),
        ("link", "refs"),
        ("link", "reftable"),
        ("link", "objects/pack/deep/link"),
        ("link", "refs/heads/deep/link"),
        ("link", "reftable/deep/link"),
        ("file link", "refs/heads/deep/link"),
    ],
)
def test_project_documents_refuse_redirected_git_storage(document_repo: tuple[DashboardHome, Path], monkeypatch: pytest.MonkeyPatch, layout: str, entry: str) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Fixture")
    (folder,) = document_page(home, repo)["rows"]
    (file,) = folder["files"]
    git = repo / ".git"
    elsewhere = home.root / "elsewhere"
    if layout in {"commondir", "gitfile"}:
        git.rename(elsewhere)
        if layout == "commondir":
            git.mkdir()
            shutil.copyfile(elsewhere / "HEAD", git / "HEAD")
            (git / "commondir").write_text(elsewhere.as_posix(), encoding="utf-8")
        else:
            git.write_text(f"gitdir: {elsewhere.as_posix()}\n", encoding="utf-8")
    elif layout == "alternates":
        (git / "objects").rename(elsewhere)
        (git / "objects/info").mkdir(parents=True)
        (git / "objects/info/alternates").write_text("../../../elsewhere\n", encoding="utf-8")
    elif layout == "reftable":
        (git / layout).mkdir()
        (git / "config.worktree").write_text("[extensions]\n\trefStorage = reftable\n", encoding="utf-8")
    elif layout == "link":
        link = git / entry
        if link.is_dir():
            link.rename(elsewhere)
        else:
            link.unlink(missing_ok=True)
            elsewhere.mkdir()
        make_link(link, elsewhere)
    elif layout == "file link":
        link = git / entry
        link.parent.mkdir()
        elsewhere.write_bytes(b"Fixture")
        try:
            link.symlink_to(elsewhere)
        except OSError as error:
            if getattr(error, "winerror", None) != 1314:
                raise
            pytest.skip("This system does not allow creating file symlinks.")

    start = Mock(side_effect=AssertionError("Document reads must check Git storage before spawning Git"))
    monkeypatch.setattr(subprocess, "Popen", start)
    documents = document_page(home, repo)
    assert not documents.get("rows")
    assert documents["message"] == "The documents could not be read from the last commit."
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(home.stores, home.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        query = urlencode({"place": file["address"]}).encode()
        response = asyncio.run(door.file(Request({"type": "http", "query_string": query}), FileQuery(place=file["address"])))
    assert response.status_code == 503
    assert json.loads(bytes(response.body)) == {"code": "unavailable", "detail": "This file could not be read. Try again."}
    start.assert_not_called()


@pytest.mark.integration
def test_a_failed_document_refresh_keeps_the_terminal_file_open(document_repo: tuple[DashboardHome, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/note.txt", "Committed fixture")
    head = repo / ".git/HEAD"
    saved_head = head.read_bytes()

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("note.txt")
        pipe.send_text("/NOTE .txt\r\r")
        see("Enter on a file shows it here.")
        pipe.send_text("\r\r")
        see("Committed fixture")
        head.write_bytes(b"ref: refs/heads/missing\n")
        screen = see("The documents could not be read")
        assert any("Committed fixture" in line for line in screen)
        head.write_bytes(saved_head)
        commit_document(repo, "docs/note.txt", "Updated fixture")
        see("Updated fixture")

    terminal_artifacts(home, monkeypatch, "shop", check, page_name="Documents")


@pytest.mark.integration
def test_one_escape_closes_the_preview_after_a_document_disappears(document_repo: tuple[DashboardHome, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = document_repo
    commit_document(repo, "docs/design/first.txt", "Opening fixture")
    commit_document(repo, "docs/design/second.txt", "Remaining fixture")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        see("design")
        pipe.send_text("\r")
        see("Enter on a file shows it here.")
        pipe.send_text("\r\r")
        see("Opening fixture")
        (repo / "docs/design/first.txt").unlink()
        document_git(repo, "add", "-u")
        document_git(repo, "commit", "-m", "Remove first document")
        see("is no longer shown.")
        pipe.send_text("\x1b")
        assert all("╭─ design" not in line for line in see("[Esc] Back"))

    terminal_artifacts(home, monkeypatch, "shop", check, page_name="Documents")


@pytest.mark.integration
def test_terminal_document_preview_opens_the_selected_file(document_repo: tuple[DashboardHome, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = document_repo
    for name in ("first", "second", "third"):
        commit_document(repo, f"docs/design/{name}.txt", f"Contents of the {name} file")
    for name in ("reference", "setups"):
        commit_document(repo, f"docs/{name}.md", f"# {name}")

    def check(pipe: PipeInput, see: Callable[[str], list[str]]) -> None:
        rows = see("setups.md")
        assert re.search(r"│ {3,}Folder in the project's documents.*\n.*reference\.md.*\n.*Document of the project.*\n.*─{8,}.*\n.*setups\.md", "\n".join(rows))
        pipe.send_text("\x1b[D\x1b[C\r")
        hint = see("[Enter] Show")
        assert all("[←→] Filter" not in line for line in hint)
        pipe.send_text("\r\x1b[B\x1b[B")
        see("❯  third.txt")
        pipe.send_text("\r")
        see("Contents of the third file")

    terminal_artifacts(home, monkeypatch, "shop", check, page_name="Documents")


def test_other_pages_start_no_git_for_documents(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = place.project("shop")
    (repo / ".git").mkdir()
    (repo / ".git/HEAD").write_text("a" * 40 + "\n", encoding="ascii")
    (artifact(repo) / "evidence.txt").write_bytes(b"Pack evidence")
    key = repo_key(repo)
    worktree = place.root / "worktree"
    worktree.mkdir()
    (worktree / ".git").touch()
    place.guardian("River")
    place.run("run", "river", worktree, "Compare")
    calls = fake_git(monkeypatch, worktree, repo)
    commands = []

    def receive(command: list[str], _environment: dict[str, str], output: BytesIO, **_options: object) -> tuple[int, bytes]:
        commands.append(command[3])
        output.write(b"100644 blob " + b"a" * 40 + b" 8\tdocs/note.txt\0" if command[3] == "ls-tree" else b"Document")
        return 0, b""

    monkeypatch.setattr(_project_docs, "receive_bytes", receive)
    for page in ("", key, f"{key}/goals", f"{key}/artifacts", "guardian:river", "guardian:river/artifacts"):
        assert "documents" not in browser_read(place, page)["display"]
    assert len(calls) == 6  # Only the worktree lookup runs Git on these pages.
    browser_read(place, f"{key}/artifacts/docs/note.txt", status=404)
    browser_read(place, "guardian:river/documents", status=404)
    assert "Documents" not in drawn(report(place, project=repo))
    assert "project_documents" not in report(place, project=repo).read().data.model_dump(mode="json")
    terminal = DashboardPage(report(place), color=False)
    terminal.read(f"{key}/artifacts/{PACK}/evidence.txt")
    assert terminal.pin(f"{key}/artifacts/{PACK}", True) == ""
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(place.stores, place.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        for address, expected in ((f"{key}/artifacts/{PACK}/evidence.txt", 200), (f"{key}/artifacts/docs/note.txt", 404)):
            query = urlencode({"place": address}).encode()
            assert asyncio.run(door.file(Request({"type": "http", "query_string": query}), FileQuery(place=address))).status_code == expected
    assert commands == []
    file = document_page(place, repo)["rows"][0]["files"][0]
    assert commands == ["ls-tree"]
    terminal.read(file["address"])
    assert commands == ["ls-tree", "ls-tree", "cat-file"]


@pytest.mark.parametrize("overflow", [False, True])
def test_document_listing_is_bounded_and_keeps_exact_readable_names(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, overflow: bool) -> None:
    repo = place.project("shop")
    (repo / ".git").mkdir()
    (repo / ".git/HEAD").write_text("a" * 40 + "\n", encoding="ascii")

    def receive(_command: list[str], _environment: dict[str, str], output: BytesIO, *, limit: int, label: str, **_options: object) -> tuple[int, bytes]:
        names = (b"docs/Plan\tA.txt", b"docs/plan\tA.txt", b"docs/\xff.txt", b"elsewhere.txt")
        listing = b"".join(b"100644 blob " + b"a" * 40 + b" 42\t" + name + b"\0" for name in names)
        if overflow:
            listing = listing.ljust(4 * 1024**2 + 1, b"\0")
        if len(listing) > limit:
            raise TransferLimitError(label)
        output.write(listing)
        return 0, b""

    monkeypatch.setattr(_project_docs, "receive_bytes", receive)
    documents = document_page(place, repo)
    rows = documents.get("rows", [])
    if overflow:
        assert documents["message"] == "The documents could not be read from the last commit."
        assert not rows
    else:
        assert "message" not in documents
        assert "unreadableNames" not in documents
        assert [row["title"] for row in rows] == ["Plan\tA.txt", "plan\tA.txt"]
