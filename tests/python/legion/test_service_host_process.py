import json
import os
import signal
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest
from ps.di import DI, Priority
from ps.service import Service, ServiceStatus
from legion.cli._finished_letters_option import FinishedLettersOption
from legion.cli._options_page import OptionsPage, Page
from legion.core._home import repo_key, settings_path
from legion.core._stop_event import registered
from legion.host import _container
from legion.host._health import Health
from legion.host._host_client import HostClient
from legion.host._result import Result
from legion.services.sessions._session_store import SessionStore
from post_fixtures import caller, mailbox
from waiting import eventually

pytestmark = pytest.mark.integration


@pytest.fixture
def service_env(tmp_path: Path) -> dict[str, str]:
    inherited = ("SYSTEMROOT", "WINDIR", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "PYTHON_TEST_SOCKET_RECORD")
    env = {name: os.environ[name] for name in inherited if name in os.environ}
    for name in ("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA"):
        env[name] = str(tmp_path)
    env["LEGION_HOME"] = str(tmp_path)
    env["LEGION_TEST_SERVICE_LOOPBACK"] = "1"
    env["LEGION_TEST_NO_LOGIN_START"] = "1"
    env["GIT_CEILING_DIRECTORIES"] = str(tmp_path)
    if sys.platform == "win32":
        # Keep the virtual environment while bypassing its Windows redirector process.
        env["__PYVENV_LAUNCHER__"] = sys.executable
    return env


def python_executable() -> str:
    return getattr(sys, "_base_executable", sys.executable) if sys.platform == "win32" else sys.executable


def command(env: dict[str, str], verb: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([python_executable(), "-m", "legion.host", verb], env=env, capture_output=True, text=True, timeout=15, check=False)


@contextmanager
def running_host(env: dict[str, str], *entry: str) -> Iterator[subprocess.Popen[str]]:
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    with subprocess.Popen([python_executable(), *(entry or ("-m", "legion.host", "run"))], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=flags) as process:
        try:

            def ready() -> bool:
                if process.poll() is not None:
                    pytest.fail("service process exited during startup")
                return command(env, "status").returncode == 0

            eventually(ready, "service health endpoint", timeout=20)
            yield process
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)


def test_service_refuses_second_copy_and_bad_requests_then_stops_and_restarts(service_env: dict[str, str], tmp_path: Path) -> None:
    state = tmp_path / ".legion/service/state.json"
    with running_host(service_env) as first:
        started = command(service_env, "status")
        assert started.returncode == 0
        assert f"PID {first.pid}" in started.stdout
        assert "running since" in started.stdout
        assert "version" in started.stdout
        duplicate = command(service_env, "run")
        assert duplicate.returncode == 1
        assert duplicate.stdout.strip() == "Legion service is already running"
        assert not duplicate.stderr
        probe = """
import json
import os
from pathlib import Path
import httpx

state = json.loads((Path(os.environ["LEGION_HOME"]) / ".legion/service/state.json").read_text(encoding="utf-8"))
url = f"http://127.0.0.1:{state['port']}/stop"
with httpx.Client(trust_env=False, timeout=3) as client:
    print(client.post(url, headers={"Authorization": "Bearer wrong"}).status_code)
    print(client.post(url, headers={"Authorization": "Bearer " + state["key"], "Origin": "https://example.test"}).status_code)
"""
        refused = subprocess.run([python_executable(), "-c", probe], env=service_env, capture_output=True, text=True, timeout=10, check=False)
        assert refused.returncode == 0
        assert refused.stdout.splitlines() == ["403", "403"]

        old_key = json.loads(state.read_bytes())["key"]
        stopped = command(service_env, "stop")
        assert stopped.returncode == 0
        assert stopped.stdout.strip() == "Legion service stopped"
        stdout, stderr = first.communicate(timeout=10)
        assert first.returncode == 0
        assert not state.exists()
        log = (state.parent / "service.log").read_text(encoding="utf-8")
        visible = stdout + stderr + started.stdout + started.stderr + stopped.stdout + stopped.stderr + refused.stderr + log
        if old_key in visible:
            pytest.fail("service key appeared in visible output")
    stopped = command(service_env, "stop")
    assert stopped.returncode == 0
    assert stopped.stdout.strip() == "skip: Legion service (already stopped)"

    with running_host(service_env) as second:
        if json.loads(state.read_bytes())["key"] == old_key:
            pytest.fail("service reused its previous key")
        assert command(service_env, "stop").returncode == 0
        assert second.wait(timeout=10) == 0  # wait-ok: explicit child exit after a successful stop


def test_service_recovers_after_process_is_killed(service_env: dict[str, str], tmp_path: Path) -> None:
    state = tmp_path / ".legion/service/state.json"
    with running_host(service_env) as process:
        process.kill()
        process.wait(timeout=10)

    assert state.exists()
    status = command(service_env, "status")
    assert status.returncode == 1
    assert status.stdout.splitlines()[0] == "Legion service is not running"
    assert not status.stderr
    with running_host(service_env) as replacement:
        assert f"PID {replacement.pid}" in command(service_env, "status").stdout
        assert command(service_env, "stop").returncode == 0
        assert replacement.wait(timeout=10) == 0  # wait-ok: explicit child exit after a successful stop


def test_options_restarts_the_service_on_a_free_port(service_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    address = tmp_path / ".legion/service/address.json"
    with running_host(service_env) as original, ExitStack() as processes:
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            choice = free.getsockname()[1]
        login = Mock(spec=Service)
        login.status.return_value = ServiceStatus.REGISTERED
        login.stop.side_effect = lambda: command(service_env, "stop").check_returncode()
        login.register.side_effect = lambda: processes.enter_context(running_host(service_env))
        build_container = _container.build_container

        def with_fake_login(home: Path) -> DI:
            container = build_container(home)
            container.register(Service, priority=Priority.HIGH).factory(lambda: login)
            return container

        def health(client: HostClient) -> Health | Result:
            status = command(service_env, "status")
            return client.folder.read().health if status.returncode == 0 else Result(status.returncode, status.stdout.strip())

        monkeypatch.setattr(_container, "build_container", with_fake_login)
        monkeypatch.setattr(HostClient, "health", health)
        monkeypatch.setattr(Page, "read", lambda *_args, **_kwargs: str(choice))
        monkeypatch.setattr(Page, "watch", lambda _page, done, **_kwargs: done())
        page = OptionsPage(tmp_path, [], Mock(spec=FinishedLettersOption), color=False)
        assert page.change_port() == f"Legion restarted on port {choice}."
        assert json.loads(settings_path(tmp_path).read_bytes())["service_port"] == choice
        eventually(lambda: original.poll() == 0, "original service exited")
        assert json.loads(address.read_bytes()) == {"address": f"127.0.0.1:{choice}"}


@pytest.mark.parametrize("signal_name", ["CTRL_BREAK_EVENT"] if sys.platform == "win32" else ["SIGTERM", "SIGINT", "SIGHUP"])
def test_service_stops_cleanly_on_signal(service_env: dict[str, str], tmp_path: Path, signal_name: str) -> None:
    state = tmp_path / ".legion/service/state.json"
    with running_host(service_env) as process:
        process.send_signal(getattr(signal, signal_name))
        assert process.wait(timeout=10) == 0  # wait-ok: explicit child exit after sending a signal
        assert not state.exists()

    with running_host(service_env) as replacement:
        assert command(service_env, "stop").returncode == 0
        assert replacement.wait(timeout=10) == 0  # wait-ok: explicit child exit after a successful stop


_POST_PROBE = """
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx
from post_fixtures import CALL_HEADER, LETTERS, PARTS, pack
from legion.host._service_state import ServiceState

phase = sys.argv[1]
ids = json.load(sys.stdin)
home = Path(os.environ['LEGION_HOME'])
state = ServiceState.model_validate_json((home / '.legion/service/state.json').read_bytes())

def headers(name):
    return {CALL_HEADER: ids[name]}

with httpx.Client(base_url=f'http://{state.address}', headers={'Authorization': state.authorization}, trust_env=False, timeout=5) as client:
    assert client.get('/status').json()['post_available'] is (phase != 'unavailable')
    if phase == 'send':
        def send_without_receipt(name):
            # Close after acceptance headers without reading the receipt.
            with client.stream('POST', LETTERS, data=pack(home / 'target'), files=PARTS, headers=headers(name)) as response:
                assert response.status_code == 200

        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(send_without_receipt, ['sender', 'peer']))
        malformed = client.post(LETTERS, headers={**headers('sender'), 'Content-Type': 'multipart/form-data; boundary=b'}, content=b'wrong boundary')
        assert malformed.status_code == 400
    elif phase == 'wake':
        assert client.post(LETTERS, data=pack(home / 'target'), files=PARTS, headers=headers('sender')).status_code == 200
    elif phase == 'retry':
        response = client.post(LETTERS, data=pack(home / 'target'), files=PARTS, headers=headers('sender'))
        response.raise_for_status()
        print(response.json()['letter_id'])
        assert client.get(LETTERS, headers=headers('sender')).json() == []
    elif phase == 'take':
        pending = client.get(LETTERS, headers=headers('recipient')).json()
        assert len(pending) == 1 and pending[0]['letter_id'] == ids['letter']
        path = f"{LETTERS}/{ids['letter']}"
        response = client.get(path, headers=headers('recipient'))
        response.raise_for_status()
        expected = json.loads(pack(home / 'target')['metadata'])['manifest']
        for part in expected['parts']:
            part.update(type='application/octet-stream', voice=False)
        assert response.json()['manifest'] == expected
        assert response.json()['envelope'] == pending[0]
        downloaded = client.get(f'{path}/files/note', headers={**headers('recipient'), 'Range': 'bytes=1-'})
        assert downloaded.status_code == 206 and downloaded.content == PARTS['note'][1:]
        assert client.post(f'{path}/take', headers=headers('recipient')).json()['envelope']['state'] == 'taken'
    elif phase == 'finish':
        items = client.get(LETTERS, headers=headers('recipient')).json()
        assert len(items) == 1 and items[0]['state'] == 'taken'
        path = f"{LETTERS}/{items[0]['letter_id']}/done"
        settled = client.post(path, headers=headers('recipient')).json()
        assert settled['state'] == 'done' and settled['taken_session'] == items[0]['taken_session']
        assert client.post(path, headers=headers('recipient')).json() == settled
        assert client.get(LETTERS, headers=headers('recipient')).json() == []
    else:
        assert client.get(LETTERS, headers=headers('recipient')).status_code == 503
        assert client.get(LETTERS).status_code == 503
        assert client.get('/post/owner/channels/kinds').status_code == 503
        assert client.get('/channel').status_code == 503
"""


def test_post_replays_a_lost_receipt_and_resumes_taken_work(service_env: dict[str, str], tmp_path: Path) -> None:
    state = tmp_path / ".legion/service/state.json"
    source = mailbox(tmp_path, "source", "sender")
    target = mailbox(tmp_path, "target")
    sender = caller(tmp_path, source, guardian="sender").call_id
    service_env["PYTHONPATH"] = os.pathsep.join((service_env["PYTHONPATH"], str(Path(__file__).parent)))

    def probe(phase: str, **proof: str) -> str:
        result = subprocess.run([python_executable(), "-c", _POST_PROBE, phase], input=json.dumps(proof), env=service_env, capture_output=True, text=True, timeout=15, check=False)
        assert result.returncode == 0, f"fixture Post probe failed during {phase}"
        assert not result.stderr
        return result.stdout.strip()

    def stop_and_check(process: subprocess.Popen[str], *proof: str, available: bool = True) -> None:
        publication = json.loads(state.read_bytes())
        status = command(service_env, "status")
        assert status.returncode == 0
        assert f"Post: {'available' if available else 'unavailable'}" in status.stdout
        stopped = command(service_env, "stop")
        assert stopped.returncode == 0
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0
        assert not state.exists()
        if stderr:
            pytest.fail("service wrote to stderr during the Post exchange")
        log = (state.parent / "service.log").read_text(encoding="utf-8")
        visible = stdout + stderr + status.stdout + status.stderr + stopped.stdout + stopped.stderr + log
        for value in (publication["key"], "fixture private letter", "fixture-account", *proof):
            if value in visible:
                pytest.fail("private Post data appeared in service output")

    with running_host(service_env) as first:
        peer = caller(tmp_path, source, guardian="sender").call_id
        probe("send", sender=sender, peer=peer)
        stop_and_check(first, sender, peer)

    with running_host(service_env) as second:
        letter = probe("retry", sender=sender)
        recipient = caller(tmp_path, target)
        probe("take", recipient=recipient.call_id, letter=letter)
        stop_and_check(second, sender, recipient.call_id)

    with running_host(service_env) as third:
        session = SessionStore(tmp_path).read(recipient.session_id)
        resumed = caller(tmp_path, target, session=session).call_id
        probe("finish", recipient=resumed)
        stop_and_check(third, recipient.call_id, resumed)

    (state.parent / "post/index.sqlite3").write_bytes(b"unreadable Post index")
    with running_host(service_env) as fourth:
        resumed = caller(tmp_path, target).call_id
        probe("unavailable", recipient=resumed)
        stop_and_check(fourth, resumed, available=False)


_MCP_POST_PROBE = """
import asyncio
import json
import os
import sys
from pathlib import Path

from legion.core._launch_record import LAUNCH_ID
from legion.mcp.server import call

proof = json.load(sys.stdin)
home = Path(os.environ["LEGION_HOME"])

async def tool(name, **arguments):
    answer = await call(home, name, lambda _: arguments)
    if not answer.ok:
        raise RuntimeError(answer.error["message"])
    return answer.data

async def exercise():
    os.environ[LAUNCH_ID] = proof["source"]
    sent = await tool("inbox_write", action="send", guardian="keeper", repo=str(home / "recipient"), text="First line", files=[str(home / "outbound.bin")])
    letter_id = sent["letter_id"]
    del os.environ[LAUNCH_ID]
    recipient = {"session": proof["recipient"]}
    for _ in range(2):
        waiting = await tool("inbox", **recipient)
        assert [row["letter_id"] for row in waiting["letters"]] == [letter_id]
    taken = await tool("inbox_write", action="take", letter_id=letter_id, **recipient)
    assert taken["manifest"]["text"] == "First line"
    assert taken["envelope"]["taken_session"] == proof["recipient"][:4]
    await tool("inbox", action="save", letter_id=letter_id, part_id="0", path=str(home / "inbound.bin"), **recipient)
    await tool("inbox_write", action="answer", letter_id=letter_id, text="Received", **recipient)
    done = await tool("inbox_write", action="done", letter_id=letter_id, note="Complete", **recipient)
    assert done["state"] == "done"
    assert done["note"] == "Complete"
    os.environ[LAUNCH_ID] = proof["source"]
    finished = await tool("inbox_owner", action="finished", guardian="keeper")
    [completed] = finished["letters"]
    assert completed["letter_id"] == letter_id
    opened = await tool("inbox_owner", action="open", letter_id=letter_id)
    assert opened["manifest"]["text"] == "First line"
    assert opened["replies"][0]["first_line"] == "Received"
    reply = await tool("inbox")
    [row] = reply["letters"]
    assert row["reply_to"] == letter_id

    pending = await tool("inbox_write", action="send", repo=str(home / "recipient"), text="First place letter")
    del os.environ[LAUNCH_ID]
    place = await tool("context", path=str(home / "recipient"), **recipient)
    assert pending["letter_id"] in place
    assert "First place letter" in place

    (home / "recipient" / ".legion" / "configuration" / "project.json").unlink()
    rows = await tool("inbox_owner", action="list", **recipient)
    assert [row["letter_id"] for row in rows["letters"]] == [pending["letter_id"]]
    base = await tool("context", **recipient)
    assert f"1 letter in the Inbox needs you. IDs: {pending['letter_id']}" in base
    assert "First place letter" not in base

asyncio.run(exercise())
"""


def test_mcp_sessions_exchange_letters_and_files(service_env: dict[str, str], tmp_path: Path) -> None:
    source = caller(tmp_path, mailbox(tmp_path, "sender", "sender"), guardian="sender")
    recipient = caller(tmp_path, mailbox(tmp_path, "recipient"), open_chat=True)
    payload = bytes(range(256)) * 3000
    (tmp_path / "outbound.bin").write_bytes(payload)
    with running_host(service_env):
        proof = json.dumps({"source": source.launch_id, "recipient": recipient.call_id})
        result = subprocess.run([python_executable(), "-c", _MCP_POST_PROBE], env=service_env, input=proof, text=True, capture_output=True, timeout=30, check=False)
        assert result.returncode == 0, result.stderr.replace(recipient.call_id, "[call ID]")
        owner_env = {name: value for name, value in service_env.items() if name != "LEGION_HOME"}
        listed = subprocess.run(
            [python_executable(), "-m", "legion.cli", "--home", str(tmp_path), "inbox", "list", "--json"],
            env=owner_env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert listed.returncode == 0, listed.stderr
        [attention] = json.loads(listed.stdout)["data"]["letters"]
        assert attention["reason"] == "recipient is deleted"
    assert (tmp_path / "inbound.bin").read_bytes() == payload


_HANGING_WAKE = """
import os
from functools import partial
from pathlib import Path
from threading import Event

from legion.host._host import Host
from legion.host._post_notices import PostNotices
from legion.host._server import ServerRunner
from legion.host._system_safe import SystemSafe
from legion.host._service_folder import ServiceFolder
from post_fixtures import open_test_app, open_test_post
from legion.services.stores import Stores


def wake(_launch, _pointer, home, _warn):
    (home / "wake-started").touch()
    Event().wait()
    return False


home = Path(os.environ["LEGION_HOME"])
stores = Stores(home)
post = partial(open_test_post, home, session_exists=stores.sessions.session_exists)
notices = PostNotices(stores.sessions, wake, lambda _: True)
runner = ServerRunner(lambda state, stop, events: open_test_app(state, stop, stores, post(entries_ready=events.signal, letter_notice=notices.start), events, notices=notices, safe=SystemSafe()))
result = Host(ServiceFolder(home), runner).run(pid=os.getpid(), version="1.2.3")
raise SystemExit(result.code)
"""


def test_post_service_stops_with_a_hanging_wake(service_env: dict[str, str], tmp_path: Path) -> None:
    source = caller(tmp_path, mailbox(tmp_path, "source", "sender"), guardian="sender")
    caller(tmp_path, mailbox(tmp_path, "target"))
    service_env["PYTHONPATH"] = os.pathsep.join((service_env["PYTHONPATH"], str(Path(__file__).parent)))
    with running_host(service_env, "-c", _HANGING_WAKE) as process:
        sent = subprocess.run(
            [python_executable(), "-c", _POST_PROBE, "wake"],
            env=service_env,
            input=json.dumps({"sender": source.call_id}),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert sent.returncode == 0, "fixture Post send failed"
        eventually((tmp_path / "wake-started").is_file, "the hanging wake to start")
        assert command(service_env, "stop").returncode == 0
        assert process.wait(timeout=5) == 0  # wait-ok: explicit child exit after a successful stop


def test_program_exchanges_messages_and_files_across_restart_and_key_change(service_env: dict[str, str], tmp_path: Path) -> None:
    repo = mailbox(tmp_path, "bridge-repo")
    guardian = caller(tmp_path, repo)
    service_env["PYTHONPATH"] = os.pathsep.join((service_env["PYTHONPATH"], str(Path(__file__).parent)))
    with registered(tmp_path, account=(guardian.tool, guardian.account), launch_id=guardian.launch_id, guardian=guardian.guardian, repo=repo_key(repo)):
        result = subprocess.run(
            [
                python_executable(),
                "-c",
                "from program_probe import exercise_program; from pathlib import Path; import os; exercise_program(Path(os.environ['LEGION_HOME']), input())",
            ],
            input=guardian.call_id,
            env=service_env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, result.stderr
    assert not result.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="Windows open file sharing")
def test_service_restarts_and_republishes_address_held_by_reader(service_env: dict[str, str], tmp_path: Path) -> None:
    state = tmp_path / ".legion/service/state.json"
    discovery = state.with_name("address.json")
    with running_host(service_env) as first:
        reader = discovery.open("rb")
        with reader:
            old_address = json.load(reader)
            assert command(service_env, "stop").returncode == 0
            assert first.wait(timeout=10) == 0  # wait-ok: explicit child exit after a successful stop
            assert not state.exists()
            assert json.loads(discovery.read_bytes()) == old_address

            with running_host(service_env) as second:
                assert json.loads(discovery.read_bytes()) == old_address
                wanted = {"address": f"127.0.0.1:{json.loads(state.read_bytes())['port']}"}
                reader.close()
                eventually(lambda: json.loads(discovery.read_bytes()) == wanted, "the current discovery address")
                assert command(service_env, "stop").returncode == 0
                assert second.wait(timeout=10) == 0  # wait-ok: explicit child exit after a successful stop
                assert not discovery.exists()
