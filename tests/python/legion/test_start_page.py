import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import StringIO
from pathlib import Path
from threading import Event, Lock
from typing import cast

import click
import pytest
from cli_runner import run, terminal
from legion.cli import main
from legion.reports._limits_view import remaining_capacity_cell
from legion.cli._page_builders import start_page
from legion.cli._status_page import StatusPage
from legion.reports._status import StatusReport as StatusPageReport
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Lines,
    Renderer,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._home import settings_path
from legion.core._settings_io import load
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    read_guardian_launch,
)
from legion.core._launch_writer import publish_launch
from legion.core._settings_models import Agent
from legion.services import limits, status
from legion.services.dashboard._tokens import TokenStore
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow
from legion.services.sessions._session_store import SessionStore
from legion.services.status._models import ServiceReading, ServiceStatus, StatusReport
from legion.services.stores import Stores
from prompt_toolkit.application import get_app_session
from prompt_toolkit.application.current import get_app_or_none
from prompt_toolkit.input import PipeInput
from vt_screen import shown
from waiting import eventually


CHANNELS_REMOVED = "Legion removed the old channel settings and kept a copy. To connect Telegram again, open Channels."


def test_authorization_follows_inbox_with_a_token_count(tmp_path: Path) -> None:
    store = TokenStore(tmp_path)
    store.create("Phone", "read")
    page = start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: 0)
    names = [entry.name for entry in page.entries]
    entry = page.entries[names.index("Inbox") + 1]
    assert entry.name == "Authorization"
    assert entry.preview is not None
    assert entry.preview().text == "1 token"
    store.create("Tablet", "read and answer")
    assert entry.preview().text == "2 tokens"


@pytest.mark.parametrize("retired", [[{"kind": "example"}], [], "wrong type"])
def test_opening_legion_removes_retired_channels_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, retired: object) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    settings = {"schemaVersion": 1, "agents": [], "knowledgeEnabled": False}
    original = json.dumps({**settings, "channels": retired}).encode()
    path.write_bytes(original)
    with terminal(monkeypatch, "\x1b[A\r", columns=130) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    assert CHANNELS_REMOVED in screen.getvalue()
    assert json.loads(path.read_bytes()) == settings
    assert load(tmp_path).agents == []
    backup = tmp_path / ".legion/backup"
    copies = list(backup.iterdir())
    assert len(copies) == 2
    assert (backup / "personalisation.last-good.json").read_bytes() == path.read_bytes()
    [retired_copy] = backup.glob("*-personalisation.json")
    assert retired_copy.read_bytes() == original
    before = {file: (file.read_bytes(), file.stat().st_mtime_ns) for file in [path, *copies]}
    with terminal(monkeypatch, "\x1b[A\r", columns=130) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    assert CHANNELS_REMOVED not in screen.getvalue()
    assert {file: (file.read_bytes(), file.stat().st_mtime_ns) for file in [path, *backup.iterdir()]} == before


def test_opening_legion_keeps_other_settings_problems(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    original = b'\xef\xbb\xbf{\r\n  "channels": null,\r\n  "schemaVersion" : 1,\r\n  "agents" : false\r\n}\r\n'
    path.write_bytes(original)
    with terminal(monkeypatch, "\x1b[A\r", columns=150) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    assert CHANNELS_REMOVED in screen.getvalue()
    assert run(["--home", str(tmp_path), "status", "--json"]) == 0
    [issue] = json.loads(capsys.readouterr().out)["data"]["issues"]
    assert issue["message"] == "Your settings are damaged. Run legion install to put them back."
    assert json.loads(path.read_bytes()) == {"schemaVersion": 1, "agents": False}
    [copy] = (tmp_path / ".legion/backup").iterdir()
    assert copy.read_bytes() == original


def test_start_page_can_exit_after_repair_appears(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text('{"schemaVersion":1,"agents":false}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr("legion.services.installation._user_path.persistent_folders", list)
    started = Event()
    release = Event()

    def read_service(home: Path) -> ServiceReading:
        if home == tmp_path:
            started.set()
            release.wait()
        return ServiceReading(service=ServiceStatus(state="unavailable"))

    monkeypatch.setattr("legion.host._host_client.read_service", read_service)
    argv = ["--home", str(tmp_path)]
    with terminal(monkeypatch, None, answers="n\n", columns=130, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def leave() -> None:
            try:
                eventually(started.is_set, "background Status read started", timeout=5)
                assert "❯ + New session" in screen.getvalue()
                assert "1 thing needs your yes" not in screen.getvalue()
                release.set()
                eventually(lambda: "1 thing needs your yes" in screen.getvalue(), "Repair row appeared", timeout=5)
            finally:
                release.set()
                pipe.send_text("\x1b[A\r\x03")

        leaving = driver.submit(leave)
        assert run(argv) == 0
        leaving.result()

    start_output = capsys.readouterr().out
    assert run([*argv, "status", "--json"]) == 0
    [issue] = json.loads(capsys.readouterr().out)["data"]["issues"]
    assert issue["code"] == "settings.invalid"
    assert start_output == ""


def test_failed_channels_removal_is_visible_in_status_and_retried(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    original = b'{"schemaVersion":1,"channels":[],"agents":[]}'
    path.write_bytes(original)
    replace_path = Path.replace

    def blocked(source: Path, target: Path) -> Path:
        if target == path:
            raise PermissionError("fixture write denied")
        return replace_path(source, target)

    backup = tmp_path / ".legion/backup"
    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", blocked)
        for _ in range(2):
            assert run(["--home", str(tmp_path), "status", "--json"]) == 0
            output = capsys.readouterr()
            [issue] = json.loads(output.out)["data"]["issues"]
            assert issue["message"] == "An old setting is still in the file"
            assert output.err == ""
            assert path.read_bytes() == original
        assert list(backup.iterdir()) == []

    with terminal(monkeypatch, "\x1b[A\r", columns=130) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    assert CHANNELS_REMOVED in screen.getvalue()
    [copy] = backup.glob("*-personalisation.json")
    assert copy.read_bytes() == original


def test_member_start_leaves_retired_channels_for_owner_status(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    original = b'{"schemaVersion":1,"agents":[],"channels":[]}'
    path.write_bytes(original)
    words = ["--home", str(tmp_path)]
    with monkeypatch.context() as member:
        member.setenv("LEGION_ROLE", "member")
        assert run(words) == 1
        assert "Legion members cannot run legion commands" in capsys.readouterr().err
    assert path.read_bytes() == original
    assert not (tmp_path / ".legion/backup").exists()
    assert run([*words, "status", "--json"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["data"]["issues"] == []
    assert output.err.splitlines() == [CHANNELS_REMOVED]
    assert json.loads(path.read_bytes()) == {"schemaVersion": 1, "agents": []}
    [copy] = (tmp_path / ".legion/backup").glob("*-personalisation.json")
    assert copy.read_bytes() == original


def test_start_page_can_be_left_without_an_account_or_repository(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    monkeypatch.chdir(tmp_path)
    with terminal(monkeypatch, "\x1b\x1b\x1b[A\r", rows=24) as screen:
        assert run(["--home", str(home)]) == 0
    output = screen.getvalue()
    assert "❯ + New session" in output
    assert "◆ L E G I O N" in output
    assert "No sessions yet." in output
    assert "Continue on another account" not in output
    for label in ("Guardians", "Limits", "Status", "Dashboard", "Inbox", "Leave Legion?", "Exit"):
        assert label in output
    assert not home.exists()


@pytest.mark.parametrize("settings", ["fresh", "damaged", "missing"])
def test_start_lists_waiting_repairs_and_opens_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], settings: str) -> None:
    path = settings_path(tmp_path)
    copy = tmp_path / ".legion/backup/personalisation.last-good.json"
    if settings == "damaged":
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
    elif settings == "missing":
        copy.parent.mkdir(parents=True)
        copy.write_text('{"schemaVersion":1,"agents":[]}', encoding="utf-8")

    repair = settings != "fresh"
    assert run(["--home", str(tmp_path), "status"]) == 0
    status = capsys.readouterr().out
    assert ("Next: add your first account" in status) is not repair
    assert run(["--home", str(tmp_path), "status", "--json"]) == 0
    issues = json.loads(capsys.readouterr().out)["data"]["issues"]
    settings_issues = [issue for issue in issues if issue["code"] == "settings.invalid"]
    assert len(settings_issues) == int(repair)
    if repair:
        assert settings_issues[0]["fix"]["command"].endswith(" install")
        assert not settings_issues[0]["fix"]["needs_person"]
    if settings == "missing":
        assert not path.exists()
        assert copy.read_text(encoding="utf-8") == '{"schemaVersion":1,"agents":[]}'
    calls = []

    def install(args: list[str], *, standalone_mode: bool) -> int:
        assert not standalone_mode
        assert get_app_or_none() is None
        calls.append(args)
        return 0

    page = start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda _session, _account: 0)
    monkeypatch.setattr(main, "main", install)
    with terminal(monkeypatch, None, columns=130, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def choose() -> None:
            try:
                if repair:
                    eventually(lambda: "1 thing needs your yes" in screen.getvalue(), "Start has the background Status result")
                    pipe.send_text("\x1b[B\r")
                    return
                eventually(lambda: "New session" in screen.getvalue(), "Start is drawn")
            finally:
                pipe.send_text("\x1b\x1b\x1b[A\r")

        driving = driver.submit(choose)
        if repair:
            with pytest.raises(click.exceptions.Exit):
                page.show()
        else:
            assert page.show() == 0
        driving.result()
    assert ("1 thing needs your yes" in screen.getvalue()) is repair
    assert calls == ([["--home", str(tmp_path), "--no-color", "install"]] if repair else [])


def test_selecting_a_session_with_no_account_explains_how_to_choose_an_account(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review the work."]), "# River")
    session = SessionStore(tmp_path).create_session("river", "codex", "", tmp_path, open_chat=True)
    assert run(["--home", str(tmp_path), "--session", session.id]) == 1
    assert "Run `legion`, pick the session and choose an account." in capsys.readouterr().err


def test_start_page_keeps_sessions_visible_with_many_read_warnings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for index in range(12):
        folder = SessionStore(tmp_path).sessions_folder() / f"{index:04x}"
        folder.mkdir(parents=True)
        (folder / "session.json").write_text("{", encoding="utf-8")
    session = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)

    assert run(["--home", str(tmp_path), "session", "list"]) == 0
    warnings = capsys.readouterr().err.splitlines()
    assert len(warnings) == 12

    with terminal(monkeypatch, "\x1b[A\r", columns=100, rows=24) as screen:
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda _session, _account: 0).show() == 0
    output = screen.getvalue()
    for label in ("Sessions", session.id, "Legion views", "Exit"):
        assert label in output
    assert warnings[0].split(";", 1)[0] in output
    assert all(warning.split(";", 1)[0] not in output for warning in warnings[1:])
    assert "11 more: legion session list" in output


@pytest.mark.parametrize("width", [100, 40])
def test_show_all_uses_shared_rows_and_width_rules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, width: int) -> None:
    ids = []
    for index in range(6):
        entry = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path / f"repo-{index}")
        SessionStore(tmp_path).edit_session(entry.id, lambda session, number=index: replace(session, title=f"Sample work {number}", pinned=number == 0))
        ids.append(entry.id)
    argv = ["--home", str(tmp_path)]
    with terminal(monkeypatch, "\x1b[A\r", columns=width, rows=60) as recent:
        assert run(argv) == 0
    output = recent.getvalue()
    assert "Show all" in output
    assert output.index(ids[0]) < output.index(ids[-1])
    assert ids[1] not in output
    if width == 100:
        assert "Last activity" in output
    else:
        assert f"{ids[0]} •" in output
    assert "Sample work 0" in output

    with terminal(monkeypatch, None, columns=width, rows=60) as full, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def open_all() -> None:
            try:
                eventually(lambda: "Show all" in full.getvalue(), "Start shows the recent rows", timeout=5)
                pipe.send_text("\x1b[B" * 7 + "\r")
                eventually(lambda: "All sessions" in full.getvalue() and ids[1] in full.getvalue(), "All sessions includes the older row", timeout=5)
            finally:
                pipe.send_text("\x1b" + "\x1b[A" * 8 + "\r")

        driving = driver.submit(open_all)
        assert run(argv) == 0
        driving.result()


def test_enter_selects_a_session_and_shows_activity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    launch_id = "1" * 32
    selected = []

    def launch(session_id: str | None, _account: Agent | None) -> int:
        selected.append(session_id)
        return 0

    publish_launch(
        tmp_path,
        GuardianLaunch(
            session.conversations[0].tool,
            session.conversations[0].account,
            launch_id,
            guardian=session.guardian,
            repo=tmp_path,
            session_id=session.id,
            conversation_id=session.conversations[0].id,
        ),
    )
    with terminal(monkeypatch, "\x1b[B\x1b[B\r", rows=24) as screen:
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=launch).show() == 0
    assert "active just now" in screen.getvalue()
    assert selected == [session.id]


@pytest.mark.parametrize("width", [40, 100])
def test_start_shows_an_account_continuation_entry_below_new_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, width: int) -> None:
    SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    with terminal(monkeypatch, None, columns=width, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def read_start() -> list[str]:
            try:
                eventually(lambda: "[Esc] Leave" in screen.getvalue(), "Start menu")
                return shown(screen.getvalue(), width, 30)
            finally:
                pipe.send_text("\x1b[A\r")

        reading = driver.submit(read_start)
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: pytest.fail("unexpected launch")).show() == 0

    rows = reading.result()
    new = next(index for index, row in enumerate(rows) if "❯ + New session" in row)
    assert not rows[new + 1].strip()
    assert rows[new + 2].strip() == "Continue on another account"


def test_account_continuation_lists_all_sessions_newest_first_and_launches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    sessions = [store.create_session("river", "codex", "codex-a", tmp_path) for _ in range(6)]
    store.pin_session(sessions[0].id, True)
    for at, session in enumerate(sessions, 1):
        [record] = store.sessions_folder().joinpath(session.id).rglob(f"{session.conversations[0].id}.json")
        os.utime(record, (at * 1000, at * 1000))
    settings = settings_path(tmp_path)
    settings.parent.mkdir(parents=True)
    account = {"id": "claude-a", "tool": "claude", "configDir": str(tmp_path / "claude")}
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [account]}), encoding="utf-8")
    monkeypatch.setattr(limits, "limits", lambda *_args, **_kwargs: [])

    def launch(session_id: str | None, selected: Agent | None) -> int:
        assert session_id == sessions[0].id
        assert selected is not None
        assert selected.id == "claude-a"
        return 7

    with terminal(monkeypatch, None, columns=100, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def choose() -> str:
            pipe.send_text("\x1b[B\r")
            try:
                eventually(lambda: "[Enter] Choose account" in screen.getvalue(), "session list")
                return screen.getvalue().split("\x1b[?1049l")[-1]
            finally:
                pipe.send_text("\x1b[B" * 5 + "\r\r\x03")

        choosing = driver.submit(choose)
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=launch).show() == 7

    picker = choosing.result()
    assert "Continue on another account ─" in picker
    newest_first = [session.id for session in reversed(sessions)]
    row_ids = [row.lstrip("❯ ").partition(" ")[0] for row in shown(picker, 100, 30)]
    assert [session_id for session_id in row_ids if session_id in newest_first] == newest_first
    assert "[Enter] Choose account" in picker
    assert all(label not in picker for label in ("[R]", "[P]", "[X]"))
    assert f"{sessions[0].id} / Continue on another account" in screen.getvalue()


def test_account_continuation_esc_returns_through_single_session_list_to_menu_entry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    with terminal(monkeypatch, "\x1b[B\r\r\x1b\x1b", columns=80, rows=30) as screen, pytest.raises(KeyboardInterrupt):
        start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: pytest.fail("unexpected launch")).show()

    _, picker, accounts, returned_picker, start, _ = screen.getvalue().split("\x1b[?1049l")
    for page in (picker, returned_picker):
        assert "Continue on another account ─" in page
        assert f"❯ {session.id}" in page
        assert "[Enter] Choose account" in page
    assert f"{session.id} / Continue on another account" in accounts
    assert "❯ Continue on another account" in start


@pytest.mark.parametrize(("columns", "shows_earlier"), [(60, False), (80, True), (100, True)])
def test_account_shortcut_keeps_the_session_and_selects_an_account(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, columns: int, shows_earlier: bool) -> None:
    store = SessionStore(tmp_path)
    session = store.create_session("river", "codex", "codex-a", tmp_path)
    # Two records saved within one clock tick have no order.
    [first] = store.sessions_folder().glob("*/conversations/*.json")
    os.utime(first, (1, 1))
    store.create_conversation(session.id, "codex", "codex-b", tmp_path)
    account = {"id": "claude-a", "tool": "claude", "configDir": str(tmp_path / "claude")}
    settings = settings_path(tmp_path)
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [account]}), encoding="utf-8")
    monkeypatch.setattr(limits, "limits", lambda *_args, **_kwargs: [])

    def launch(session_id: str | None, selected: Agent | None) -> int:
        assert session_id == session.id
        assert selected is not None
        assert selected.id == "claude-a"
        return 0

    with terminal(monkeypatch, None, columns=columns, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def choose() -> None:
            try:
                eventually(lambda: session.id in screen.getvalue(), "Start shows the session", timeout=5)
            finally:
                pipe.send_text("\x1b[B\x1b[Ba\r")

        choosing = driver.submit(choose)
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=launch).show() == 0
        choosing.result()
    assert ("↳ codex-a" in screen.getvalue()) == shows_earlier
    assert f"{session.id} / Continue on another account" in screen.getvalue()


@pytest.mark.parametrize("columns", [50, 80, 120])
@pytest.mark.parametrize(("sessions", "keys"), [(1, "\x1b[B" * 2), (6, "\x1b[B" * 7 + "\r")], ids=["start", "all"])
def test_session_keys_say_that_it_can_continue_on_another_account(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, columns: int, sessions: int, keys: str) -> None:
    for _ in range(sessions):
        SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)

    with terminal(monkeypatch, keys, columns=columns, rows=30) as screen, pytest.raises(KeyboardInterrupt):
        start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: 0).show()

    # The last page as it stood before the terminal left it, with the wrapped key line joined again.
    text = " ".join(" ".join(shown(screen.getvalue().split("\x1b[?1049l")[-2], columns, 30)).split())
    assert ("All sessions" in screen.getvalue()) == (sessions > 1)
    assert "[A] Continue on another account" in text


def test_account_page_says_how_to_add_an_account_when_there_is_no_other(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    settings = settings_path(tmp_path)
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [{"id": "codex-a", "tool": "codex", "configDir": str(tmp_path / "codex")}]}), encoding="utf-8")

    with terminal(monkeypatch, "\x1b[B\x1b[Ba", columns=80, rows=30) as screen, pytest.raises(KeyboardInterrupt):
        start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: 0).show()

    assert "No other account is available." in screen.getvalue()
    assert "Run legion account add to see the tools." in screen.getvalue()


@pytest.mark.parametrize(
    ("tool", "used", "expected"),
    [
        ("codex", {"5h": "12%", "7d": "30%"}, "70% left"),
        ("codex", {"5h": "70%", "7d": "40%"}, "30% left"),
        ("copilot", {"session": "90%", "weekly": "40%", "included": "25%"}, "75% left"),
        ("codex", {"5h": "unknown"}, "not known"),
    ],
)
def test_account_page_capacity(tool: str, used: dict[str, str], expected: str) -> None:
    report = AccountLimits(account=f"{tool}-a", tool=tool, state="current", running=0, rows=[LimitRow(window=window, used=value) for window, value in used.items()])
    assert expected in Renderer().inline([remaining_capacity_cell(report)])


@pytest.mark.parametrize("width", [24, 80])
def test_danger_box_lists_each_link_on_its_own_line(width: int) -> None:
    box = DangerBox("Delete this Guardian?", {"Guardian": "River"}, "This cannot be undone.", "delete", "Will also be deleted", {"Links": Cell("One / outside", below=[Cell("Two / reviews")])})
    output = StringIO()
    Renderer(width=width).write(View([box]), output)
    rows = output.getvalue().splitlines()
    [first] = [row for row in rows if "One / outside" in row]
    [second] = [row for row in rows if "Two / reviews" in row]
    assert rows.index(first) < rows.index(second)
    assert output.getvalue().count("Links") == 1


def test_delete_selects_the_next_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    next_row, deleted, newest = (store.create_session("river", "codex", "codex-a", tmp_path) for _ in range(3))
    # Sessions made in the same clock tick are ordered by their random IDs, so give each its own time.
    for at, session in enumerate((next_row, deleted, newest), 1):
        [record] = store.sessions_folder().joinpath(session.id).rglob(f"{session.conversations[0].id}.json")
        os.utime(record, (at * 1000, at * 1000))

    def launch(session_id: str | None, _account: Agent | None) -> int:
        assert session_id == next_row.id
        return 0

    with terminal(monkeypatch, "\x1b[B" * 3 + "xyes\r\r", rows=30):
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=launch).show() == 0
    assert list((SessionStore(tmp_path).sessions_folder() / deleted.id).iterdir()) == []


@pytest.mark.parametrize(("keys", "pinned"), [("p", True), ("pp", False)])
def test_pin_keeps_the_selected_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keys: str, pinned: bool) -> None:
    first = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    other = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    SessionStore(tmp_path).edit_session(other.id, lambda session: replace(session, pinned=True))
    selected = []

    def launch(session_id: str | None, _account: Agent | None) -> int:
        selected.append(session_id)
        return 0

    with terminal(monkeypatch, "prx" + "\x1b[B" * 3 + keys + "\r", rows=24, columns=100) as screen:
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=launch).show() == 0
    assert "[P] Unpin" in screen.getvalue()
    assert selected == [first.id]
    assert SessionStore(tmp_path).read(first.id).pinned == pinned


@pytest.mark.parametrize(("keys", "expected"), [("r\x1b", "Old title"), ("r updated\r", "Old title updated")])
def test_rename_prefills_the_title_and_esc_cancels(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keys: str, expected: str) -> None:
    entry = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    SessionStore(tmp_path).edit_session(entry.id, lambda session: replace(session, title="Old title"))
    with terminal(monkeypatch, "\x1b[B" * 2 + keys + "\x1b[A" * 3 + "\r", rows=24) as screen:
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda _session, _account: pytest.fail("unexpected launch")).show() == 0
    assert "Rename session" in screen.getvalue()
    assert "Old title" in screen.getvalue()
    assert SessionStore(tmp_path).read(entry.id).title == expected


@pytest.mark.parametrize(("answer", "deletes"), [("\x1b", False), ("no\r\x1b", False), ("YES\r", True), (" yes \r", True), ("yes\r", True)])
def test_delete_asks_about_the_selected_session_and_leaves_its_launch_alone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: str, deletes: bool) -> None:
    entry = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    SessionStore(tmp_path).edit_session(entry.id, lambda session: replace(session, title="A long session title with several words to wrap"))
    SessionStore(tmp_path).save_handoff(entry.id, "## Now\nSome work.\n", tags=SessionStore(tmp_path).read_handoff(entry.id).tags)
    SessionStore(tmp_path).save_conversation_thread(entry.id, entry.conversations[0].id, "example-conversation")
    launch_id = "1" * 32
    publish_launch(
        tmp_path,
        GuardianLaunch(entry.conversations[0].tool, entry.conversations[0].account, launch_id, guardian=entry.guardian, repo=tmp_path, session_id=entry.id, conversation_id=entry.conversations[0].id),
    )
    environment = {LAUNCH_ID: launch_id}
    assert GuardianCaller(SessionStore(tmp_path), environment).find() is not None

    exits = "\x1b[A" * (1 if deletes else 3)
    with terminal(monkeypatch, "\x1b[B" * 2 + "x" + answer + exits + "\r", columns=34, rows=30) as screen:
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda _session, _account: pytest.fail("unexpected launch")).show() == 0
    for label in ("Delete this session?", "Title", "several words", "Guardian", "river", "Last activity", "This cannot be undone.", "Type yes to delete:"):
        assert label in screen.getvalue()
    assert read_guardian_launch(tmp_path, launch_id) is not None
    folder = SessionStore(tmp_path).sessions_folder() / entry.id
    if deletes:
        assert list(folder.iterdir()) == []
        with pytest.raises(ValueError, match=f"Session {entry.id} was removed"):
            GuardianCaller(SessionStore(tmp_path), environment).find()
        SessionStore(tmp_path).save_conversation_thread(entry.id, entry.conversations[0].id, "another-conversation")
        assert list(folder.iterdir()) == []
    else:
        assert SessionStore(tmp_path).read(entry.id).id == entry.id
        assert SessionStore(tmp_path).read_handoff(entry.id).state == "ok"


def test_back_leaves_limits_while_its_read_is_blocked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    started = Event()
    release = Event()
    finished = Event()

    def accounts(_home: Path | None) -> list[Agent]:
        started.set()
        release.wait()
        finished.set()
        return []

    monkeypatch.setattr(limits, "configured_accounts", accounts)
    try:
        with terminal(monkeypatch, "\x1b[B\x1b[B\x1b[B\r\x1b" + "\x1b[A" * 4 + "\r") as screen:
            assert run(["--home", str(tmp_path)]) == 0
        eventually(started.is_set, "limits read started")
        assert not finished.is_set()
        assert "Loading…" in screen.getvalue()
        assert "Limits ─" in screen.getvalue()
    finally:
        release.set()
    eventually(finished.is_set, "limits read finished")


def test_start_page_shows_names_and_refreshes_after_the_status_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    GuardianStore(home).create_guardian(Guardian("river", "River", ["Review changes"]), "# River")
    report = status.status(Stores(home), stopped_service)
    started = Event()
    release = Event()
    reading = Lock()
    overlaps = []

    def read(stores: Stores, _read_service: object, **_options: str) -> StatusReport:
        if stores.home != home:
            # A page of an earlier test can still be reading in the background.
            return report
        if not reading.acquire(blocking=False):
            overlaps.append("status")
            return report
        started.set()
        release.wait()
        reading.release()
        return report

    monkeypatch.setattr(status, "status", read)
    with terminal(monkeypatch, None, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def check() -> None:
            try:
                eventually(started.is_set, "status read started", timeout=5)
                eventually(lambda: "River" in screen.getvalue(), "Guardian name appeared while status waits", timeout=5)
                assert "1 problem" not in screen.getvalue()
                pipe.send_text("\x1b[B\r")
                eventually(lambda: "Guardians ─" in screen.getvalue(), "Guardians report opened", timeout=5)
                pipe.send_text("\x1b")
                eventually(lambda: screen.getvalue().count("Legion views ─") >= 2, "start page reopened", timeout=5)
                release.set()
                eventually(lambda: "1 problem" in screen.getvalue(), "problem count appeared", timeout=5)
                assert overlaps == []
            finally:
                release.set()
                pipe.send_text("\x1b[A\x1b[A\r\x03")

        checking = driver.submit(check)
        assert start_page(Stores(home), "legion", no_color=True, launch=lambda _session, _account: 0).show() == 0
        checking.result()


def test_stopped_service_counts_as_a_problem(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", stopped_service)
    with terminal(monkeypatch, None, rows=17) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def exit_after_count() -> None:
            try:
                eventually(lambda: "1 problem" in screen.getvalue(), "problem beside Status", timeout=5)
            finally:
                pipe.send_text("\x1b[A\r")

        checking = driver.submit(exit_after_count)
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda _session, _account: 0).show() == 0
        checking.result()


def test_failed_preview_keeps_the_start_page_usable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    failed = Event()

    def read(*_args: object, **_kwargs: object) -> StatusReport:
        failed.set()
        raise RuntimeError("preview read failed")

    monkeypatch.setattr(status, "status", read)
    with terminal(monkeypatch, None) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def exit_after_failure() -> None:
            try:
                eventually(failed.is_set, "preview attempted", timeout=5)
            finally:
                pipe.send_text("\x1b[A\r")

        checking = driver.submit(exit_after_failure)
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda _session, _account: 0).show() == 0
        checking.result()

    assert "Legion views" in screen.getvalue()
    assert "preview read failed" not in screen.getvalue()
    assert capsys.readouterr().err == ""


def test_report_scrolls_on_the_first_down_press(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, None, rows=15) as screen, ThreadPoolExecutor(max_workers=1) as keys:
        pipe = cast(PipeInput, get_app_session().input)

        def move() -> None:
            try:
                eventually(lambda: "I" * 12 in screen.getvalue(), "first report screen", timeout=5)
                assert "J" * 12 not in screen.getvalue()
                pipe.send_text("\x1b[B")
                eventually(lambda: "J" * 12 in screen.getvalue(), "new line after one Down", timeout=5)
            finally:
                pipe.send_text("\r")

        driving = keys.submit(move)
        Page(View([Section("Report")])).show(lambda: View([Lines([chr(65 + n % 26) * 12 for n in range(60)])]))
        driving.result()


def test_report_error_leaves_the_page_once(monkeypatch: pytest.MonkeyPatch) -> None:
    def report() -> View:
        raise ValueError("fixture report failed")

    with terminal(monkeypatch, None) as screen, pytest.raises(ValueError, match="fixture report failed"):
        Page(View([Section("Report")])).show(report)
    assert screen.getvalue().count("\x1b[?1049l") == 1


@pytest.mark.parametrize(("steps", "report"), [(6, "Next: add your first account"), (7, "Nothing is running.")])
def test_start_page_opens_the_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, steps: int, report: str) -> None:
    home = tmp_path / "home"
    SessionStore(home).create_session("river", "fixture", "sample", tmp_path)
    before = {p.relative_to(home): p.read_bytes() if p.is_file() else None for p in home.rglob("*")}
    monkeypatch.chdir(tmp_path)
    with terminal(monkeypatch, None, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: "❯ + New session" in screen.getvalue(), "start page", timeout=5)
                pipe.send_text("\x1b[B" * steps + "\r")
                eventually(lambda: report in "\n".join(shown(screen.getvalue(), 100, 30)), "finished report", timeout=5)
            finally:
                pipe.send_text("\x1b\x1b\r")

        driving = driver.submit(visit)
        assert run(["--home", str(home)]) == 0
        driving.result()
    assert {p.relative_to(home): p.read_bytes() if p.is_file() else None for p in home.rglob("*")} == before


def test_first_session_restores_the_headings_after_scrolling(monkeypatch: pytest.MonkeyPatch) -> None:
    actions = [Action(str(index), Cell(f"{index:04d}"), lambda index=index: str(index), [Cell(chr(65 + index) * 12)]) for index in range(15)]
    page = Page(View([Section("All sessions")]), [ActionGroup(actions, "Sessions", ["ID", "Title"])])
    with terminal(monkeypatch, None, rows=12) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def scroll() -> None:
            try:
                eventually(lambda: "ID    Title" in screen.getvalue(), "column headings", timeout=5)
                pipe.send_text("\x1b[B" * 14)
                eventually(lambda: "O" * 12 in screen.getvalue(), "last session", timeout=5)
                start = len(screen.getvalue())
                pipe.send_text("\x1b[A" * 14)
                eventually(lambda: "Sessions" in screen.getvalue()[start:] and "Title" in screen.getvalue()[start:], "restored column headings", timeout=5)
            finally:
                pipe.send_text("\r")

        driving = driver.submit(scroll)
        action = page.choose(first=False)
        assert action is not None
        assert action() == "0"
        driving.result()


def test_status_command_and_page_show_the_same_issue(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("legion.host._host_client.read_service", stopped_service)
    words = ["--home", str(tmp_path)]
    assert run([*words, "status"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert "Legion service is not running" in output.out
    assert "service register" in output.out
    warning = "Not running"

    with terminal(monkeypatch, None, rows=40) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: "❯ + New session" in screen.getvalue(), "start page", timeout=5)
                start = len(screen.getvalue())
                pipe.send_text("\x1b[B" * 4 + "\r")
                eventually(lambda: warning in screen.getvalue() and "No accounts yet." in screen.getvalue(), "status page with its warning", timeout=5)
                shown = screen.getvalue()[start:]
                assert shown.index(warning) < shown.index("No accounts yet.")
            finally:
                pipe.send_text("\x1b\x1b\r")

        driving = driver.submit(visit)
        assert run(words) == 0
        driving.result()


def stopped_service(_home: Path) -> ServiceReading:
    return ServiceReading(service=ServiceStatus(state="stopped"), message="Legion service is not running")


def test_status_details_scroll_to_the_end_of_a_long_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    message = "Fixture first line. " + "word " * 160 + "Fixture last line."
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(), message=message))
    page = StatusPage(StatusPageReport(Stores(tmp_path)), lambda _: pytest.fail("no repair expected"), color=False)
    with terminal(monkeypatch, None, columns=40, rows=14) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: "Check failed" in screen.getvalue(), "Status issue", timeout=5)
                pipe.send_text("\r")
                try:
                    eventually(lambda: "Fixture first line." in screen.getvalue(), "the start of the error", timeout=5)
                    pipe.send_text("\x1b[B" * 40)
                    eventually(lambda: "Fixture last line." in screen.getvalue(), "the end of the error", timeout=5)
                finally:
                    before_back = len(screen.getvalue())
                    pipe.send_text("\r")
                    eventually(lambda: "Check failed" in screen.getvalue()[before_back:], "Status is open again", timeout=5)
            finally:
                pipe.send_text("\x1b")

        checking = driver.submit(visit)
        page.show()
        checking.result()


def test_status_page_keeps_the_whole_folder_in_a_narrow_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "a-legion-home-with-a-long-folder-name"
    home.mkdir()
    monkeypatch.setattr("legion.host._host_client.read_service", stopped_service)
    page = StatusPage(StatusPageReport(Stores(home)), lambda _: pytest.fail("no repair expected"), color=False)
    with terminal(monkeypatch, None, columns=40, rows=60) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: str(home.resolve()) in "".join(line.strip() for line in shown(screen.getvalue(), 40, 60)), "the whole folder", timeout=5)
            finally:
                pipe.send_text("\x1b")

        checking = driver.submit(visit)
        page.show()
        checking.result()
