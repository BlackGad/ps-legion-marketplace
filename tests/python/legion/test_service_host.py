import asyncio
import logging
import os
import stat
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing, nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from filelock import FileLock
from legion.core._launch_record import launch_path
from legion.host.__main__ import main
from legion.host._container import build_container
from legion.host._door import make_app
from missing_safe import MissingSafe
from legion.host._health import Health
from legion.host._host import Host
from legion.host._host_client import HostClient
from legion.host._letter_lines import LetterLines
from legion.host._menu_replies import MenuReplies
from legion.host._post_door import PostDoor
from legion.host._post_maintenance import PostMaintenance
from legion.host._post_notices import PostNotices
from legion.host._program_events import ProgramEvents
from legion.host._runner import Ready
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.host._skill_channels import SkillChannels
from legion.services.stores import Stores
from pydantic import SecretStr
from post_fixtures import caller, mailbox


class FakeRunner:
    def __init__(self) -> None:
        self.serve: Callable[[Callable[[int], ServiceState], Ready], None] = lambda _make_state, _ready: None

    def handle_interrupts(self) -> nullcontext[None]:
        return nullcontext()


@pytest.mark.parametrize("direct", [False, True])
def test_a_line_that_disconnects_after_ready_leaves_its_notice(tmp_path: Path, direct: bool) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "target"))

    async def waiting() -> bool:
        return True

    async def check() -> None:
        lines = LetterLines()
        lines.start()
        conversations = frozenset({launch.conversation_id})
        if not direct:
            lines.remember(launch.session_id, conversations)
        first = lines.stream(launch, waiting)
        assert await anext(first) == "ready\n"
        if direct:
            assert lines.deliver(launch.conversation_id, conversations)
        await first.aclose()

        async with asyncio.timeout(1):
            assert [event async for event in lines.stream(launch, waiting)] == ["ready\n", "wake\n"]
        lines.stop()

    asyncio.run(check())


@pytest.mark.parametrize("already_open", [False, True])
def test_only_an_eligible_conversation_takes_the_notice(tmp_path: Path, already_open: bool) -> None:
    stores = Stores(tmp_path)
    repo = mailbox(tmp_path, "target")
    session = stores.sessions.create_session("keeper", "claude", "fixture-account", repo)
    eligible = caller(tmp_path, repo, session=session)
    alternate = stores.sessions.create_conversation(session.id, eligible.tool, eligible.account, repo)
    other = replace(eligible, launch_id="b" * 32, conversation_id=alternate.id)
    notices = PostNotices(stores.sessions, lambda *_: False)

    async def has_letter() -> bool:
        return True

    async def no_letter() -> bool:
        return False

    async def check() -> None:
        lines = notices.lines
        lines.start()

        async with aclosing(lines.stream(other, no_letter)) as other_line, aclosing(lines.stream(eligible, has_letter)) as eligible_line:
            if already_open:
                assert await anext(other_line) == "ready\n"
            notices.queue([eligible])
            await asyncio.sleep(0)  # wait-ok: run the queued notice callback
            if not already_open:
                assert await anext(other_line) == "ready\n"
            async with asyncio.timeout(1):
                assert [event async for event in eligible_line] == ["ready\n", "wake\n"]
        lines.stop()

    asyncio.run(check())


def test_unreadable_launch_note_leaves_healthy_calls_and_lines_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stores = Stores(tmp_path)
    repo = mailbox(tmp_path, "target")
    healthy = caller(tmp_path, repo)
    ended = caller(tmp_path, repo)
    unreadable = launch_path(tmp_path, "0" * 32)
    unreadable.mkdir()
    launch_path(tmp_path, ended.launch_id).unlink()
    glob = Path.glob

    def unreadable_first(path: Path, pattern: str) -> Iterator[Path]:
        matches = glob(path, pattern)
        if path == unreadable.parent and pattern == "*.launch":
            return iter(sorted(matches))
        return matches

    notices = PostNotices(stores.sessions, lambda *_: False)

    async def check_minute(maintenance: PostMaintenance) -> None:
        loop = asyncio.get_running_loop()
        clock = loop.time
        elapsed = 0

        async def advance(_seconds: float) -> None:
            nonlocal elapsed
            elapsed += 60

        lines = notices.lines
        lines.start()
        async with aclosing(lines.stream(ended, AsyncMock(return_value=False))) as stream:
            assert await anext(stream) == "ready\n"
            with monkeypatch.context() as patch:
                patch.setattr(loop, "time", lambda: clock() + elapsed)
                patch.setattr(asyncio, "sleep", advance)
                with pytest.raises(asyncio.CancelledError):
                    await maintenance.maintain()
            assert lines.deliver(ended.conversation_id, frozenset({ended.conversation_id}))
            assert await anext(stream) == "wake\n"
        lines.stop()

    with ThreadPoolExecutor(max_workers=1) as workers:
        door = PostDoor(stores, None, workers, notices=notices)
        with monkeypatch.context() as patch:
            patch.setattr(Path, "glob", unreadable_first)
            assert door.caller.service_call(healthy.call_id) == healthy
        skills = Mock(spec=SkillChannels)
        skills.expire.side_effect = asyncio.CancelledError
        maintenance = PostMaintenance(door, ProgramEvents(), Mock(spec=MenuReplies), skills)
        asyncio.run(check_minute(maintenance))


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def host(tmp_path: Path, runner: FakeRunner) -> Host:
    return Host(ServiceFolder(tmp_path), runner)


def test_host_publishes_private_state_only_when_ready_and_removes_it(tmp_path: Path, host: Host, runner: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    state = tmp_path / ".legion/service/state.json"
    stores = Stores(tmp_path)

    def serve(make_state: Callable[[int], ServiceState], ready: Ready) -> None:
        assert not state.exists()
        publication = make_state(9090)
        ready(publication)
        if os.name != "nt":
            assert stat.S_IMODE(state.stat().st_mode) == 0o600
        shutdowns: list[bool] = []
        with (
            ThreadPoolExecutor(max_workers=1) as workers,
            TestClient(
                make_app(publication, lambda: shutdowns.append(True), PostDoor(stores, None, workers, notices=PostNotices(stores.sessions, lambda *_: False)), safe=MissingSafe()),
                base_url="http://127.0.0.1:9090",
            ) as client,
        ):
            headers = {"Authorization": host.folder.read().authorization}
            assert client.get("/unknown").status_code == 403
            assert client.get("/unknown", headers=headers).status_code == 404
            assert client.get("/status", headers=[*headers.items(), *headers.items()]).status_code == 403
            assert client.post("/stop", headers={**headers, "Origin": ""}).status_code == 403
            assert client.post("/stop", headers={**headers, "Host": "localhost:9090"}).status_code == 403
            assert client.post("/stop", headers=[*headers.items(), ("Host", "127.0.0.1:9090"), ("Host", "other")]).status_code == 403
            assert not shutdowns
            response = client.get("/status", headers=headers)
            assert response.status_code == 200
            assert response.json()["pid"] == 42
            assert "key" not in response.json()
            assert client.get("/docs", headers=headers).status_code == 404
            assert client.get("/redoc", headers=headers).status_code == 404
            assert client.get("/openapi.json", headers=headers).status_code == 404
            assert client.head("/status", headers=headers).status_code == 405
            assert client.post("/stop", headers=headers).status_code == 204
            assert shutdowns == [True]

            def request_to_door(request: httpx.Request) -> httpx.Response:
                return client.request(request.method, request.url, headers=request.headers)

            status_client = httpx.Client(transport=httpx.MockTransport(request_to_door))
            with monkeypatch.context() as patch:
                patch.setattr(httpx, "Client", Mock(return_value=status_client))
                status = HostClient(host.folder).status()
            assert status.code == 0
            assert "version 1.2.3, PID 42" in status.message

    runner.serve = serve
    result = host.run(pid=42, version="1.2.3")
    assert result.code == 0
    assert not state.exists()
    log = host.folder.log.read_text(encoding="utf-8")
    assert [line.split(" ", 2)[-1] for line in log.splitlines()] == ["Legion service started", "Legion service stopped"]


def test_status_and_stop_ignore_state_without_a_held_lock(tmp_path: Path, host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    state = tmp_path / ".legion/service/state.json"
    state.parent.mkdir(parents=True)
    host.folder.lock.touch()
    host_client = HostClient(host.folder)
    state.write_text("{}", encoding="utf-8")

    def unexpected_request(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("an unlocked state file should never be contacted")

    client = httpx.Client(transport=httpx.MockTransport(unexpected_request))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    assert host_client.status().code == 1
    assert host_client.stop().message == "skip: Legion service (already stopped)"
    assert state.exists()


def test_status_and_stop_say_to_try_again_during_start(host: Host) -> None:
    host.folder.path.mkdir(parents=True)
    host_client = HostClient(host.folder)
    with FileLock(host.folder.lock, preserve_lock_file=True):
        for result in (host_client.status(), host_client.stop()):
            assert result.code == 2
            assert result.message == "Legion service is starting. Try again."


def test_status_exits_two_when_interrupted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["legion.host", "status"])
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setattr(HostClient, "status", Mock(side_effect=KeyboardInterrupt))
    assert main() == 2
    assert capsys.readouterr().out.strip() == "Legion service command was interrupted"


def test_run_succeeds_when_log_cannot_open(host: Host, runner: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    host.folder.log.mkdir(parents=True)
    parser_log = logging.getLogger("python_multipart.multipart")
    monkeypatch.setattr(parser_log, "disabled", False)

    def serve(make_state: Callable[[int], ServiceState], ready: Ready) -> None:
        assert parser_log.disabled
        ready(make_state(9090))
        assert host.folder.state.exists()

    runner.serve = serve
    assert host.run(pid=42, version="1.2.3").code == 0
    assert not parser_log.disabled
    assert not host.folder.state.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX service folder permissions")
@pytest.mark.parametrize("mode", [0o720, 0o702])
def test_run_refuses_a_service_folder_writable_by_others(host: Host, mode: int) -> None:
    host.folder.path.mkdir(parents=True)
    host.folder.path.chmod(mode)
    assert host.run(pid=42, version="1.2.3").code == 1
    assert not host.folder.lock.exists()


def test_run_waits_for_a_brief_lock_holder(host: Host) -> None:
    host.folder.path.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with FileLock(host.folder.lock, preserve_lock_file=True):
            running = pool.submit(host.run, pid=42, version="1.2.3")
            # Give run time to reject the held lock before releasing it.
            try:
                running.result(timeout=0.2)  # wait-ok: exercise the transient lock hold
            except TimeoutError:
                pass
            else:
                raise AssertionError("run refused while another command briefly held the lock")
        assert running.result(timeout=2).code == 0


def test_door_disables_telemetry_even_when_automatic_setup_is_requested(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    now = datetime(2026, 1, 1, tzinfo=UTC)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=now, version="1.2.3"), key=SecretStr("a" * 64))
    stores = Stores(tmp_path)
    with ThreadPoolExecutor(max_workers=1) as workers:
        app = make_app(state, lambda: None, PostDoor(stores, None, workers, notices=PostNotices(stores.sessions, lambda *_: False)), safe=MissingSafe())

    for signal in ("tracing", "metrics", "logs", "auto_configure"):
        assert app._telemetry.get(signal) is False


def test_container_builds_service_host_for_the_selected_home(tmp_path: Path) -> None:
    with build_container(tmp_path) as container:
        host = container.require(Host)
        assert host is container.require(Host)
        assert host.folder.state == tmp_path / ".legion/service/state.json"
        assert host.folder is container.require(ServiceFolder)
        assert container.require(HostClient).folder is host.folder
