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
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import (
    UTC,
    date,
    datetime,
    timedelta,
)
from io import BytesIO
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Any, cast, get_args
from unittest.mock import Mock
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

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
from launch_fakes import write_guardian_registration
from legion.console import (
    Action,
    Cell,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page as ConsolePage
from legion.console._page_reload import PageReload
from legion.cli._page_builders import start_page
from legion.core import _place
from legion.core._home import dispatch_journal, repo_key, repository_notes_path
from legion.core._launch_record import GuardianLaunch, launch_path, read_guardian_launch
from legion.core._launch_writer import publish_launch
from legion.core._run import RunResult, TransferLimitError
from legion.core._strategy_models import MilestoneStage
from legion.hook._hook import mode_text
from legion.host import _text_parts
from legion.host._api_models import FileQuery
from legion.host._dashboard_door import DashboardDoor
from legion.host._health import Health
from legion.host._post_refusal import PostRefusalError
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp._context_view import read_context
from legion.mcp._paging import Page
from legion.reports._dashboard import DashboardReport
from legion.reports._dashboard_history import history_lines, history_rows
from legion.reports._dashboard_roadmap import CLOSING_STEPS
from legion.reports._report import ReportError
from legion.services.artifacts import _file_kinds, _project_docs
from legion.services.artifacts._address import artifact_address
from legion.services.artifacts._packs import Packs
from legion.services.dashboard import _reader as dashboard_reader
from legion.services.dashboard._models import Dashboard, DashboardProject, ProjectDetails
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.post.letters import (
    InboxListing,
    InboxReason,
    PostError,
)
from legion.services.sessions._reads import Reads
from legion.services.sessions._overseer_requests import start_open_chat
from legion.services.strategy._places import Places
from legion.services.strategy._read import closed_list
from legion.services.takeover.brief import takeover_brief
from legion.services.takeover.dispatches import dispatch_status
from prompt_toolkit.application import Application, get_app_session
from prompt_toolkit.input import PipeInput
from pydantic import SecretStr
from pygments.lexer import Lexer
from pygments.lexers import find_lexer_class, get_lexer_by_name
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
from waiting import eventually

DESIGN = Path(__file__).parents[3] / "docs/design/dashboard.md"
START_HINT = "Post needs the Legion service. Run `legion service` to start it."


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DashboardHome:
    # The invented projects are plain folders, so Git must not find the checkout around them.
    monkeypatch.setenv("PATH", str(tmp_path))
    return DashboardHome(tmp_path)


def report(place: DashboardHome, *, project: Path | None = None) -> DashboardReport:
    return DashboardReport(place.stores, place.inbox, project=project)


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

    entry = f"{address}/goals-2026/d001.md"
    detail = browser_read(place, entry)
    assert "<img>" in json.dumps(detail)
    assert "Private words" not in json.dumps(detail)

    assert "This file is no longer in the history." in json.dumps(browser_read(place, f"{address}/invented.md"))
    (folder / modern).write_text("---\nlegion-history: bad\n", encoding="utf-8")
    damaged = browser_read(place, f"{address}/{modern}")
    assert "not a history header" in json.dumps(damaged)
    assert "Winter shop" in json.dumps(damaged)
    (folder / "goals-2026/d001.md").unlink()
    missing = browser_read(place, entry)
    assert "the file is missing" in json.dumps(missing)
    assert "Winter shop" in json.dumps(missing)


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


def test_history_text_changed_by_hand_is_still_shown() -> None:
    header = '---\r\nlegion-history: 1\r\nkind: "goal"\r\nresult: 7\r\ndescription: ["keep me"]\r\n---\r'
    assert [cell.text for cell in history_lines(header) if isinstance(cell, Cell)] == ["result: 7", 'description: ["keep me"]']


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
    place.change("UPDATE dispatches SET request = '{}' WHERE id = 'shop-work'")
    browser_read(place, f"{key}/goals", status=404)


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

    rows = browser_read(place, address)["display"]["project"]["goals_page"]["rows"]
    assert [row["title"] for row in rows] == ["Second active", "First active", "Waiting goal", "Newer pause", "Older pause", "First idea"]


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

    for n in range(3, 8):
        identifier = f"2026050{n}-100200-c001"
        write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, f"Backlog item {n}", "open", origin="owner", reason="later"))
    write_json(shop / ".legion/state/backlog/order.json", ["20260501-100200-c002", "20260501-100200-c001"])

    reading = report(place, project=shop).read()
    details = reading.data.project
    assert details is not None
    assert details.backlog == 7
    assert [entry.model_dump() for entry in details.backlog_items[:2]] == [
        {"id": "20260501-100200-c002", "title": "Coupons", "status": "planned", "reason": "next"},
        {"id": "20260501-100200-c001", "title": "Gift cards", "status": "open", "reason": "later"},
    ]
    assert details.milestone_history[GOAL].done == []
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
    browser = browser_read(place, repo_key(shop))
    assert reads == [history]
    shelf = f"{repo_key(shop)}/goals"
    archived_preview = browser_read(place, f"{shelf}/goal:{archived}")["display"]["project"]["goals_page"]["preview"]
    assert [line["title"] for line in archived_preview["lines"] if line["kind"] == "milestone"] == ["Simplify checkout", "One order form"]
    empty_preview = browser_read(place, f"{shelf}/goal:{empty}")["display"]["project"]["goals_page"]["preview"]
    assert notice in [line["title"] for line in empty_preview["lines"]]
    assert "Earlier milestones are found" not in json.dumps(archived_preview)
    cli = ["--home", str(place.home), "dashboard", "--json", "--project", str(shop)]
    assert run(cli) == 0
    found = answer(capsys.readouterr().out)["project"]["milestone_history"]
    assert found == browser["data"]["project"]["milestone_history"]
    assert found[archived]["done"] == ["Simplify checkout", "One order form"]
    assert found[empty]["done"] == []
    assert bool(found[empty]["problems"]) is damaged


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


def test_a_request_during_a_read_runs_again_without_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    release = Event()
    calls: list[int] = []
    published: list[int] = []

    def load() -> int:
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            release.wait()
        return len(calls)

    with terminal(monkeypatch, None):
        app = Application[None]()

        def publish(value: int) -> None:
            published.append(value)
            if value == 2:
                app.exit()

        reload = PageReload(load, publish, None, initial=True)

        def refresh() -> None:
            reload.watch(app)
            reload.request()
            release.set()

        async def run_page() -> None:
            await asyncio.wait_for(app.run_async(pre_run=refresh), timeout=5)

        try:
            asyncio.run(run_page())
        finally:
            release.set()

    assert published == [1, 2]


def test_plan_can_review_a_commit(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("plan-1", "river", shop, "Decide how filters work", mode="review", kind="plan")
    place.run("old-1", "river", shop, "Existing work")
    place.run("old-2", "river", shop, "Unused title")
    place.run("old-3", "river", shop, "Overdue work", minutes=12, expected=10)
    place.change("UPDATE dispatches SET request = json_remove(request, '$.kind') WHERE id LIKE 'old-%'")
    place.change("UPDATE dispatches SET request = json_remove(request, '$.task') WHERE id = 'old-2'")

    overdue = browser_read(place, repo_key(shop))["display"]["work"]["run:old-3"]
    assert overdue.get("runKind") is None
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

    reading = browser_read(place, repo_key(shop))
    assert reading["data"]["projects"][0]["under_work"] is under_work
    assert reading["display"]["work"]["run:form-1"]["label"].removesuffix(" !") == words
    assert dispatch_journal(place.home).read_bytes() == before


def test_a_long_run_shows_its_plan_on_narrow_cards_and_in_the_browser(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("form-1", "river", shop, "Build the card form", minutes=31, expected=25)

    shown = browser_read(place)
    label = shown["display"]["work"]["run:form-1"]
    assert (label["label"], label["color"], label["state"]) == ("Build 31 min, planned 25 !", "low", "Build")
    assert shown["data"]["runs"][0]["state"] == "overdue"
    place.run("form-2", "river", shop, "Receipts", minutes=15001, expected=15000)


def test_a_conversation_that_read_two_projects_marks_both(place: DashboardHome) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    place.project("garden")
    place.launch("river", "Fitting the form", shop, blog)

    data = read(place)

    assert {item.name: item.under_work for item in data.projects} == {"shop": True, "blog": True, "garden": False}


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
@pytest.mark.parametrize("open_chat", [False, True])
def test_dashboard_projects_follow_the_same_chat_after_shortening_and_reopening(place: DashboardHome, tool: str, open_chat: bool) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    stores = place.stores
    environment = {"LEGION_HOME": str(place.home)}
    thread = "fixture-thread"
    event = {"sessionId": thread} if tool == "copilot" else {"hook_event_name": "SessionStart", "session_id": thread}

    def start_window(launch: GuardianLaunch, source: str) -> GuardianLaunch:
        publish_launch(place.home, launch)
        write_guardian_registration(place.home, launch.repo, pid=os.getpid(), tool=tool, account=launch.account, launch_id=launch.launch_id, guardian=launch.guardian)
        environment["LEGION_LAUNCH_ID"] = launch.launch_id
        assert "start overseer" in mode_text(environment, event | {"source": source})
        current = read_guardian_launch(place.home, launch.launch_id)
        assert current is not None
        return current

    def projects(launch: GuardianLaunch) -> list[Path]:
        return next(chat.projects for chat in read(place).guardians[0].conversations if chat.id == launch.conversation_id)

    if open_chat:
        launch = start_open_chat(shop, tool, guardian="river", stores=stores)
    else:
        account = f"{tool}-a"
        session = stores.sessions.create_session("river", tool, account, shop)
        launch = start_window(GuardianLaunch(tool, account, uuid4().hex, "river", shop, session.id, conversation_id=session.conversations[0].id), "startup")
    assert projects(launch) == []

    for path in (shop, blog):
        asyncio.run(read_context(stores, launch, str(path), 1, None, None))
    assert projects(launch) == [blog, shop]
    reads = Reads(stores.sessions, launch)
    assert reads.repositories() == {shop, blog}

    if not open_chat and tool != "copilot":
        if tool == "claude":
            event["session_id"] = "compacted-thread"
        assert "start overseer" in mode_text(environment, event | {"source": "compact"})
        current = read_guardian_launch(place.home, launch.launch_id)
        assert current is not None
        launch = current
    else:
        # Open chats and Copilot do not signal compaction to Legion. Exercise the reset directly.
        reads.reset()
    assert reads.repositories() == set()
    assert projects(launch) == [blog, shop]

    if open_chat:
        continued = GuardianCaller(stores.sessions, environment).find(launch.call_id)
        assert continued is not None
        assert projects(continued) == [blog, shop]
        fresh = start_open_chat(shop, tool, session=launch.session_id, stores=stores)
    else:
        reads.discard()
        launch_path(place.home, launch.launch_id).unlink()
        continued = start_window(replace(launch, launch_id=uuid4().hex), "resume")
        assert projects(continued) == [blog, shop]
        if tool != "copilot":
            asyncio.run(read_context(stores, continued, str(blog), 1, None, None))
            assert projects(continued) == [blog]
        # A missing saved chat can start a new tool thread in the same Legion conversation record.
        event["sessionId" if tool == "copilot" else "session_id"] = "fresh-thread"
        fresh = start_window(replace(continued, launch_id=uuid4().hex, thread="" if tool == "codex" else "fresh-thread"), "startup")
    assert projects(fresh) == []


def test_the_first_project_read_after_compaction_replaces_saved_projects(place: DashboardHome) -> None:
    place.guardian("River")
    shop, blog, garden = place.project("shop"), place.project("blog"), place.project("garden")
    launch = replace(place.launch("river", "Payment page"), thread="fixture-thread")
    publish_launch(place.home, launch)
    env = {"LEGION_HOME": str(place.home), "LEGION_LAUNCH_ID": launch.launch_id}
    compact = {"hook_event_name": "SessionStart", "source": "compact", "session_id": launch.thread}

    def shown() -> list[Path]:
        return read(place).guardians[0].conversations[0].projects

    asyncio.run(read_context(place.stores, launch, str(shop), 1, None, None))
    for _ in range(2):
        assert "start overseer" in mode_text(env, compact)
    assert shown() == [shop]
    asyncio.run(read_context(place.stores, launch, None, 1, None, None))
    assert shown() == [shop]
    asyncio.run(read_context(place.stores, launch, str(blog), 1, None, None))
    assert shown() == [blog]
    asyncio.run(read_context(place.stores, launch, str(garden), 1, None, None))
    assert shown() == [blog, garden]


def test_clear_starts_a_window_with_no_projects(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    launch = replace(place.launch("river", "Payment page"), thread="fixture-thread")
    publish_launch(place.home, launch)
    place.read_places(launch, shop)
    env = {"LEGION_HOME": str(place.home), "LEGION_LAUNCH_ID": launch.launch_id}

    assert "start overseer" in mode_text(env, {"hook_event_name": "SessionStart", "source": "clear", "session_id": "fresh-thread"})
    assert read(place).guardians[0].conversations[0].projects == []


def test_a_window_without_a_tool_thread_keeps_projects_only_for_its_launch(place: DashboardHome) -> None:
    place.guardian("River")
    launch = place.launch("river", "Payment page", place.project("shop"))
    fresh = replace(launch, launch_id=uuid4().hex)
    publish_launch(place.home, fresh)
    write_guardian_registration(place.home, fresh.repo, pid=os.getpid(), tool=fresh.tool, account=fresh.account, launch_id=fresh.launch_id, guardian=fresh.guardian)

    assert read(place).guardians[0].conversations[0].projects == []


def test_a_project_read_after_session_deletion_leaves_no_record(place: DashboardHome) -> None:
    place.guardian("River")
    launch = place.launch("river", "Payment page")
    sessions = place.stores.sessions
    sessions.delete(launch.session_id)

    sessions.add_conversation_project(launch, place.project("shop"))

    assert not list(sessions.sessions_folder().rglob("*.txt"))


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
    assert read(place).guardians[0].conversations[0].projects == []
    for page in range(2, first.pages + 1):
        read_place(page, first.tag)
    assert listed.read_text(encoding="utf-8") == str(shop)
    assert [item.path for item in read(place).projects] == [shop]
    assert read(place).guardians[0].conversations[0].projects == [shop]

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
    rows = browser_read(place, repo_key(shop))["display"]["project"]["in_work"]["milestones"]
    assert (overview.goal, overview.milestone) == ("First", "Catalogue")
    assert [row["title"] for row in rows] == ["Catalogue", "Payment"]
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

    active = browser_read(place, repo_key(shop))["display"]["project"]["in_work"]
    assert [row["id"] for row in active["goals"]] == [f"goal:{GOAL}", f"goal:{second}"]
    assert active["goals"][1]["parts"][0]["title"] == "Newest task"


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
    browser = browser_read(place, repo_key(shop))
    card = browser["data"]["projects"][0]
    shown = browser["display"]["project"]
    assert (card["goal"], card["milestone"]) == expected
    assert shown["in_work"]["goals"][0]["title"] == expected[0]
    assert shown["in_work"]["milestones"][0]["title"] == expected[1]
    if newest == "planned":
        assert [row["title"] for row in shown["in_work"]["milestones"]] == ["Self repair", "Payment"]
        assert [row["id"] for row in shown["goals_page"]["rows"]] == [f"goal:{key}" for key in (run_goal, fallback_goal, GOAL)]
        assert [part["title"] for part in shown["in_work"]["goals"][0]["parts"]] == ["Earlier repair", "Self repair"]
        assert shown["in_work"]["milestones"][0]["state"] == "in work"

    command = ["--home", str(place.home), "dashboard", "--project", str(shop)]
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
    display = browser_read(place, repo_key(shop))["display"]["project"]
    in_work = display["in_work"]
    assert bool(in_work.get("goals")) is has_goal
    [milestone] = in_work["milestones"]
    assert milestone["id"] == f"milestone:{SMALL_GOAL}/{MILESTONE}"
    assert milestone["waiting"] == "Confirm the examples."
    assert not milestone.get("goal")
    heading = project(read(place), "shop")
    assert (heading.goal, heading.milestone) == (None, "Publish the guide")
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
    in_work = selected["display"]["project"]["in_work"]
    expected = ["Publish the guide"]
    if active_goal:
        expected = ["Payment", "Publish the guide"] if state is None else ["Publish the guide", "Payment"]
    assert [row["title"] for row in in_work["milestones"]] == expected
    assert bool(in_work.get("goals")) is active_goal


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
        elif n >= 5:
            write_tasks(folder, GOAL, key, [("1", f"Step {n}", "active", None)])
    place.guardian("River")
    place.run("guide", "river", shop, "Check the guide", task_key=f"{keys[0]}/2")

    key = repo_key(shop)
    rows = browser_read(place, key)["display"]["project"]["in_work"]["milestones"]
    assert [row["title"] for row in rows] == [f"Release {n}" for n in range(size)]
    assert rows[0]["place"] == f"{key}/goals/milestone:{GOAL}/{keys[0]}"
    assert rows[0]["goal"]["title"] == "Shop goal"
    assert not any(part["kind"] == "closing" for part in rows[0]["parts"])
    assert [row["note"] for row in rows[5:]] == [f"0 of 1 tasks · now: Step {n}" for n in range(5, size)]

    if size == 1:
        assert rows[0]["note"] == "30 of 32 tasks · now: Check the guide"
        assert {part["title"] for part in rows[0]["parts"]} >= {"Examples", "Finished 1", "Finished 29", "Check the guide"}
        return
    for row, message in zip(rows[:3], ["1 of 3 tasks · now: Check the guide", "1 of 1 tasks · last checks", "Review the examples."], strict=True):
        assert row["note"] == message
    assert rows[2]["waiting"] == "Review the examples."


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
    rows = browser["display"]["project"].get("in_work", {}).get("milestones", [])
    expected = (["Payment"] if running else []) + (["Packaging"] if other_milestone else [])
    assert [row["title"] for row in rows] == expected
    goal = "Spring shop" if running else "Release goal" if other_milestone else None
    overview = project(read(place), "shop")
    assert (overview.goal, overview.milestone) == (goal, expected[0] if expected else None)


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
    browser = browser_read(place, repo_key(shop))
    project_view = browser["display"]["project"]
    assert not project_view.get("in_work", {}).get("milestones")
    task_address = f"{repo_key(shop)}/goals/task:{GOAL}/{MILESTONE}/1"
    goal = browser_read(place, task_address)["display"]["project"]["goals_page"]["preview"]
    assert goal["lines"]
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

    page = DashboardReport(place.stores, stopped, project=shop)
    data = page.read().data
    assert data.projects[0].letters is None
    assert data.letters is None
    assert (START_HINT in str(data.problems[0].fix)) == (words == "Not available, the Legion service is stopped")


def test_dashboard_waits_for_a_busy_journal(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.run("form", "river", place.project("shop"), "Build the card form")
    journal = dispatch_journal(place.home)
    connected = Event()
    connect = sqlite3.connect

    def connect_reader(database: str, **options: Any) -> sqlite3.Connection:
        connection = connect(database, **options)
        if database == journal.as_uri() + "?mode=ro":
            assert options["timeout"] == 1
            connected.set()
        return connection

    with closing(connect(journal)) as holder, ThreadPoolExecutor(max_workers=1) as worker:
        holder.execute("BEGIN EXCLUSIVE")
        monkeypatch.setattr(sqlite3, "connect", connect_reader)
        reading = worker.submit(read, place)
        try:
            eventually(lambda: connected.is_set() or reading.done(), "journal reader connected", timeout=5)
            assert connected.is_set()
            with pytest.raises(TimeoutError):
                reading.result(timeout=0.1)  # wait-ok: Keep the journal locked long enough to observe the reader waiting.
        finally:
            holder.rollback()
        data = reading.result(timeout=5)
    assert data.known
    assert [run.id for run in data.runs or []] == ["form"]


def test_unsealed_project_of_a_visible_run_is_named(place: DashboardHome) -> None:
    shop = place.root / "shop"
    shop.mkdir()
    place.run("form", "river", shop, "Build the card form")

    data = read(place)
    assert [run.id for run in data.runs or []] == ["form"]
    assert [guardian.id for guardian in data.guardians] == ["river"]
    assert [project.path for project in data.projects] == [shop]
    assert any(problem.id == repo_key(shop) and problem.message == "Folder has no .legion" for problem in data.problems)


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

    command = ["--home", str(place.home), "dashboard", "--project", str(shop)]
    assert run([*command, "--json"]) == 0
    raw = answer(capsys.readouterr().out)
    messages = [problem["message"] for problem in raw["problems"]]
    assert all(any(message.startswith(f"{file}: ") for message in messages) for file in files)
    assert f"{files[0]}: title: Field required" in messages
    assert any("the id does not match the folder" in message for message in messages) is mixed
    assert any(message.endswith(f"the order names {Path(files[0]).parent.name}, which is not an open item") for message in messages) is mixed
    assert ("goals/order.json: the order names 20260502-110000-0000, which is not an open item" in messages) is mixed


def test_a_linked_roadmap_folder_stands_at_its_project(place: DashboardHome) -> None:
    blog = place.project("blog", "Release 2")
    goals = blog / ".legion/state/goals"
    write_json(goals / "order.json", ["outside"])
    shutil.move(goals, place.root / "elsewhere")
    make_link(goals, place.root / "elsewhere")

    assert {problem.message for problem in read(place).problems} == {"goals: links are not followed", "goals/order.json: links are not followed"}


def test_damaged_roadmaps_stand_at_their_own_projects(place: DashboardHome) -> None:
    projects = [place.project("blog", "Release 2"), place.project("shop", "Spring shop")]
    for project in projects:
        write_json(project / f".legion/state/goals/{GOAL}/goal.json", {})
    summary = "The roadmap has damaged files. Ask your Guardian."
    problems = browser_read(place)["data"]["problems"]
    assert sorted((problem["id"], problem["message"]) for problem in problems) == sorted((repo_key(project), summary) for project in projects)


def test_only_the_full_session_list_warns_about_old_damage(place: DashboardHome) -> None:
    place.guardian("River")
    old = place.chat("river", "Yesterday", minutes=1440)
    store = place.stores.sessions
    (store.sessions_folder() / old.id / "session.json").write_text("{", encoding="utf-8")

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


def test_a_damaged_conversation_of_a_deleted_guardian_is_shown(place: DashboardHome) -> None:
    session = place.chat("gone", "Release notes")
    folder = place.stores.sessions.sessions_folder() / session.id / "conversations"
    next(folder.glob("*.json")).write_text("{", encoding="utf-8")

    data = read(place)
    assert not data.known
    assert any(problem.about == "sessions" and problem.id == "gone" and session.id in problem.message for problem in data.problems)


@pytest.mark.parametrize("damage", ["relative", "wrong-project", "encoding"])
def test_a_damaged_conversation_project_makes_no_project_quiet(place: DashboardHome, damage: str) -> None:
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    launch = place.launch("river", "Payment page", shop, blog)
    folder = place.stores.sessions.sessions_folder() / launch.session_id / "projects"
    entry = next(folder.rglob(f"{repo_key(shop)}.txt"))
    entry.write_bytes({"relative": b"shop", "wrong-project": str(blog).encode(), "encoding": b"\xff"}[damage])

    data = read(place)

    assert {item.name: item.under_work for item in data.projects} == {"shop": None, "blog": True}
    assert data.guardians[0].conversations[0].projects == [blog]
    (problem,) = data.problems
    assert (problem.about, problem.id) == ("sessions", "river")
    assert "Repair the conversation project file" in problem.message


def test_a_linked_project_record_is_reported_and_never_opened(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    place.guardian("River")
    shop = place.project("shop")
    launch = place.launch("river", "Payment page", shop)
    folder = place.stores.sessions.sessions_folder() / launch.session_id / "projects"
    entry = next(folder.rglob(f"{repo_key(shop)}.txt"))
    entry.unlink()
    target = place.root / "outside"
    target.mkdir()
    make_link(entry, target)
    opened = Path.open

    def refuse_link(path: Path, *args: Any, **kwargs: Any) -> Any:
        assert path != entry
        return opened(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse_link)
    place.read_places(launch, shop)

    data = read(place)
    assert data.guardians[0].conversations[0].projects == []
    assert project(data, "shop").under_work is None
    assert "Repair the conversation project file" in data.problems[0].message


def test_a_project_moved_behind_a_link_does_not_make_work_unknown(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop", listed=False)
    garden = place.project("garden")
    launch = place.launch("river", "Payment page", shop)
    moved = shop.rename(place.root / "moved")
    make_link(shop, moved)
    asyncio.run(read_context(place.stores, launch, str(moved), 1, None, None))

    data = read(place)
    assert data.guardians[0].conversations[0].projects == [moved]
    assert project(data, garden.name).under_work is False
    assert not data.problems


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
    assert project(read(place), "shop").under_work is False

    command = ["--home", str(place.home), "dashboard"]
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


def test_unreadable_guardian_list_leaves_work_visible(place: DashboardHome) -> None:
    place.project("shop")
    roster = place.home / ".legion/guardians"
    roster.parent.mkdir(parents=True, exist_ok=True)
    roster.touch()
    data = read(place)
    (problem,) = data.problems
    assert problem.about == "guardians"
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
    browser_read(place, f"{owner}/artifacts", status=500)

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


@pytest.mark.parametrize("page", ["goals", "backlog"])
def test_an_unreadable_project_list_has_no_count(place: DashboardHome, page: str) -> None:
    shop = place.project("shop")
    folder = shop / ".legion/state"
    damaged = folder / f"goals/{GOAL}/goal.json" if page == "goals" else folder / f"backlog/{GOAL}.json"
    write_json(damaged, {})
    address = f"{repo_key(shop)}/{page}"
    display = browser_read(place, address)["display"]["project"]
    assert "badge" not in display["goals_page" if page == "goals" else "backlog"]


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


def test_browser_command_explains_how_to_start_the_stopped_service(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    opener = Mock()
    monkeypatch.setattr(webbrowser, "open", opener)
    command = ["--home", str(place.home), "dashboard"]
    assert run(command) == 1
    message = capsys.readouterr().err
    assert "service register" in message
    opener.assert_not_called()


@pytest.mark.parametrize("option", ["--text", "--html", "--width", "--no-color"])
def test_dashboard_refuses_removed_options(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], option: str) -> None:
    opener = Mock()
    monkeypatch.setattr(webbrowser, "open", opener)
    assert run(["--home", str(place.home), "dashboard", option]) == 2
    assert f"No such option '{option}'" in capsys.readouterr().err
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
    assert message.startswith("Error: Could not open the default browser.")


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
    reading = browser_read(place, f"{address}/{key}")
    milestone = reading["display"]["project"]["goals_page"].get("milestone")
    closing = [line for line in milestone["lines"] if line["kind"] == "closing"] if milestone else []
    assert [line["tone"] for line in closing] == (["to come"] * 5 if expected == ["after the tasks"] else expected)
    if len(closing) == 5:
        assert [row["title"] for row in closing] == list(CLOSING_STEPS)
        assert [row["notes"][0] for row in closing] == [
            "Do we need all of it, and does it fit together?",
            "What can go without losing anything?",
            "Fresh eyes decide if the result is good and complete.",
            "What did we learn for next time?",
            "Write down what came out.",
        ]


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
    assert [row["title"] for row in backlog["rows"]] == ["Idea 4", "Idea 3", "Idea 2", "Idea 1", "Idea 0"]
    assert [(entry["id"], entry["count"]) for entry in backlog["filters"]] == [("all", 5), ("new", 2), ("older", 2)]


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


def test_goals_preview_distinguishes_damaged_milestones_from_empty(place: DashboardHome) -> None:
    shop = place.project("shop", "Spring shop")
    folder = shop / ".legion/state/goals" / GOAL / "milestones" / MILESTONE
    write_json(folder / "milestone.json", {})
    address = f"{repo_key(shop)}/goals"
    page = browser_read(place, f"{address}/goal:{GOAL}")["display"]["project"]["goals_page"]
    assert page["rows"][0]["tally"] == "Not known"
    assert page["preview"]["lines"][0]["title"] == "Not known"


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

    backlog_address = f"{key}/backlog"
    [browser_row] = browser_read(place, backlog_address)["display"]["project"]["backlog"]["rows"]
    assert browser_row["artifacts"] == "1 artifact"
    artifacts = browser_read(place, f"{key}/artifacts")["display"]["artifacts"]["rows"]
    old = next(pack for pack in artifacts if pack["title"] == "Old notes")
    assert [user["title"] for user in old["usedBy"]] == ["Old idea"]


@pytest.mark.parametrize(("kind", "identifier"), [("goal", GOAL), ("task", f"{MILESTONE}/1"), ("backlog", GOAL)])
def test_a_work_item_lists_its_packs_after_it_is_closed(place: DashboardHome, kind: str, identifier: str) -> None:
    shop = place.project("shop")
    pack = artifact(shop)
    archive_work(shop, kind, identifier, artifacts=(pack.name,))
    rows = browser_read(place, f"{repo_key(shop)}/history")["display"]["history"]["rows"]
    assert [linked["title"] for linked in rows[0]["packs"]] == ["Evidence"]


def test_history_uses_its_header_even_when_another_item_has_the_same_id(place: DashboardHome) -> None:
    shop = place.project("shop", "Shop goal", "Payment")
    attach_pack(shop, MILESTONE, artifact(shop, "Live evidence"))
    archived = artifact(shop, "Past evidence", identifier="20260501-100300-a003")
    archive_work(shop, "milestone", MILESTONE, artifacts=(archived.name,))
    rows = browser_read(place, f"{repo_key(shop)}/history")["display"]["history"]["rows"]
    assert [linked["title"] for linked in rows[0]["packs"]] == ["Past evidence"]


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

    place.stores.guardians.edit_guardian("river", lambda guardian: replace(guardian, name="Brook"))

    rows = browser_read(place, "guardian:river/artifacts")["display"]["artifacts"]["rows"]
    assert [artifact["title"] for artifact in rows] == ["Evidence"]


def test_an_opened_pack_shows_names_and_sizes_and_reads_no_file(place: DashboardHome, monkeypatch: pytest.MonkeyPatch) -> None:
    shop = place.project("shop")
    (artifact(shop) / "note.txt").write_bytes(b"Private fixture")
    address = f"{repo_key(shop)}/artifacts"
    read_file = Mock(side_effect=AssertionError("The file was not opened"))
    monkeypatch.setattr(Packs, "read", read_file)
    display = browser_read(place, address)["display"]["artifacts"]
    assert display["rows"][0]["files"][0]["size"] == 15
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


def test_markdown_artifact_files_do_not_use_the_owners_words_cache() -> None:
    owner_words = "# Saved words"
    _text_parts.markdown_parts(owner_words)
    before = _text_parts.markdown_parts.cache_info()
    assert _text_parts.file_parts("fixture.md", "# Artifact cache fixture", markdown=True) == [["h4", None, "Artifact cache fixture"]]
    assert _text_parts.markdown_parts.cache_info() == before
    _text_parts.markdown_parts(owner_words)
    assert _text_parts.markdown_parts.cache_info().hits == before.hits + 1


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
def test_a_document_opens_as_it_was_committed(document_repo: tuple[DashboardHome, Path], monkeypatch: pytest.MonkeyPatch) -> None:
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
        monkeypatch.setattr(_file_kinds, "FILE_LIMIT", 1)
        refused = asyncio.run(door.file(Request({"type": "http", "query_string": query}), FileQuery(place=file["address"], download=True)))
    assert response.status_code == 200
    assert b"Committed text" in bytes(response.body)
    assert refused.status_code == 413
    assert json.loads(bytes(refused.body))["detail"] == "This file is too large to download here. Get the committed file from the project's repository."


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
    assert "project_documents" not in report(place, project=repo).read().data.model_dump(mode="json")
    with ThreadPoolExecutor() as worker:
        door = DashboardDoor(place.stores, place.inbox, worker, monotonic, limits_worker=worker, file_worker=worker)
        for address, expected in ((f"{key}/artifacts/{PACK}/evidence.txt", 200), (f"{key}/artifacts/docs/note.txt", 404)):
            query = urlencode({"place": address}).encode()
            assert asyncio.run(door.file(Request({"type": "http", "query_string": query}), FileQuery(place=address))).status_code == expected
    assert commands == []
    document_page(place, repo)
    assert commands == ["ls-tree"]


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


@pytest.mark.parametrize("service", ["ready", "stopped", "browser failed"])
def test_dashboard_menu_returns_to_start(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, service: str) -> None:
    opener = Mock(return_value=service == "ready")
    monkeypatch.setattr(webbrowser, "open", opener)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    if service != "stopped":
        monkeypatch.setattr(ServiceFolder, "held", lambda _: True)
        monkeypatch.setattr(ServiceFolder, "read", lambda _: state)
        monkeypatch.setattr(
            httpx.HTTPTransport,
            "handle_request",
            lambda _, request: httpx.Response(200, json={"code": "dc-" + "b" * 64}) if request.url.path == "/dashboard/code" else httpx.Response(404),
        )

    page = start_page(place.stores, "legion", no_color=True, launch=lambda *_: pytest.fail("Dashboard launched a session"))
    back = "" if service == "ready" else "\x1b"
    with terminal(monkeypatch, "\x1b[B" * 5 + "\r" + back + "\x1b[B" * 4 + "\r", rows=45) as screen:
        assert page.show() == 0
    output = screen.getvalue()
    if service == "stopped":
        opener.assert_not_called()
        assert "The dashboard needs the Legion service." in output
        assert "service register" in output
    else:
        opener.assert_called_once()
        url = urlsplit(opener.call_args.args[0])
        assert url.path == "/dashboard"
        assert parse_qs(url.fragment)["by"] == ["project"]
        if service == "browser failed":
            assert "Could not open the default browser." in output
            assert "Check your default browser settings and try again." in output
