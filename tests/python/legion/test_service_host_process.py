import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from pathlib import Path

import httpx
import psutil
import pytest
from legion.core._launch_record import launch_path
from legion.core._launch_writer import publish_launch
from legion.core._process import end_tree
from legion.core._stop_event import clear_stop, stop_all
from legion.hook._hook import mode_text
from legion.host._post_client import PostClient, post_http
from legion.host._service_folder import ServiceFolder
from legion.services.post.letters import Mailbox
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


@contextmanager
def letter_hook(env: dict[str, str], launch_id: str = "", *, thread: str = "fixture-thread", session_field: str = "session_id", **markers: str) -> Iterator[subprocess.Popen[str]]:
    program = Path(sys.prefix) / ("Scripts/legion.exe" if sys.platform == "win32" else "bin/legion")
    with subprocess.Popen(
        [str(program), "--home", env["LEGION_HOME"], "_wait-letters"],
        env={name: value for name, value in env.items() if name != "LEGION_HOME"} | {"LEGION_LAUNCH_ID": launch_id} | markers,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdin is not None
            process.stdin.write(json.dumps({"hook_event_name": "Stop", "stop_hook_active": True, session_field: thread}))
            process.stdin.close()
            process.stdin = None
            yield process
        finally:
            if process.poll() is None:
                end_tree(psutil.Process(process.pid))
            process.wait(timeout=10)


def hook_ended(process: subprocess.Popen[str], code: int, stderr: str = "") -> None:
    assert process.communicate(timeout=10) == ("", stderr)
    assert process.returncode == code


@pytest.mark.parametrize("pending", ["same", "taken", "alternate"])
def test_letter_hook_replaces_the_old_line_and_only_reports_new_letters(service_env: dict[str, str], pending: str) -> None:
    run_letter_probe(service_env, "exercise_letter_hook", pending)


def run_letter_probe(service_env: dict[str, str], probe: str, *arguments: str) -> None:
    service_env["PYTHONPATH"] = os.pathsep.join((service_env["PYTHONPATH"], str(Path(__file__).parent)))
    result = subprocess.run(
        [python_executable(), "-c", f"import os, sys; from test_service_host_process import {probe}; {probe}(dict(os.environ), *sys.argv[1:])", *arguments],
        env=service_env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout


def exercise_letter_hook(service_env: dict[str, str], pending: str) -> None:
    if sys.platform == "win32":
        service_env["__PYVENV_LAUNCHER__"] = sys.executable
    tmp_path = Path(service_env["LEGION_HOME"])
    source = caller(tmp_path, mailbox(tmp_path, "source", "sender"), guardian="sender")
    repo = mailbox(tmp_path, "target")
    session = SessionStore(tmp_path).create_session("keeper", "claude", "fixture-account", repo)
    recipient = caller(tmp_path, repo, session=session)
    folder = ServiceFolder(tmp_path)
    pointer = "A letter arrived. Read it with inbox and take it before working.\n"

    with post_http(10) as http:

        def open_line(call_id: str = recipient.call_id) -> AbstractContextManager[httpx.Response]:
            state = folder.read()
            headers = {"Authorization": state.authorization, "Legion-Call-Id": call_id}
            return http.stream("GET", f"http://{state.address}/post/guardian/events", headers=headers)

        sender = PostClient(http, tmp_path, source)
        destination = Mailbox(guardian="keeper")
        with running_host(service_env):
            state = folder.read()
            refused = http.get(f"http://{state.address}/post/guardian/events", headers={"Authorization": state.authorization})
            assert refused.status_code == 403
            with open_line() as probe:
                assert probe.status_code == 200
                lines = probe.iter_lines()
                assert next(lines) == "ready"
                with letter_hook(service_env, recipient.launch_id) as old:
                    assert list(lines) == ["close"]
                    with letter_hook(service_env, recipient.launch_id) as newest:
                        hook_ended(old, 0)
                        first = sender.send(destination, "First letter", [], "first", None)
                        hook_ended(newest, 2, pointer)

            sessions = SessionStore(tmp_path)
            conversation = sessions.create_conversation(session.id, recipient.tool, recipient.account, repo)
            other = replace(recipient, launch_id="a" * 32, conversation_id=conversation.id)
            publish_launch(tmp_path, other)
            sessions.touch_conversation(session.id, recipient.conversation_id)

            second = sender.send(destination, "Second letter", [], "second", None)
            if pending == "taken":
                reader = PostClient(http, tmp_path, recipient)
                reader.take(first.letter_id)
                reader.take(second.letter_id)
                with open_line() as probe, letter_hook(service_env, recipient.launch_id) as next_hook:
                    assert list(probe.iter_lines()) == ["ready", "close"]
                    sender.send(destination, "New letter", [], "new", None)
                    hook_ended(next_hook, 2, pointer)
            else:
                target = other if pending == "alternate" else recipient
                with letter_hook(service_env, target.launch_id) as next_hook:
                    hook_ended(next_hook, 2, pointer)
            assert sender.send(destination, "Second letter", [], "second", None).letter_id == second.letter_id

            with open_line() as probe, letter_hook(service_env, recipient.launch_id) as idle:
                assert list(probe.iter_lines()) == ["ready", "close"]
                assert stop_all(tmp_path) == []
                hook_ended(idle, 0)
                clear_stop(tmp_path)

            with open_line(other.call_id) as probe, letter_hook(service_env, other.launch_id) as alternate:
                assert list(probe.iter_lines()) == ["ready", "close"]
                sessions.touch_conversation(session.id, recipient.conversation_id)
                assert sessions.read(session.id).conversations[0].id == recipient.conversation_id
                sender.send(destination, "Letter for the open conversation", [], "alternate", None)
                hook_ended(alternate, 2, pointer)
            launch_path(tmp_path, other.launch_id).unlink()

            assert command(service_env, "stop").returncode == 0

        # A new service does not replay waiting mail.
        with running_host(service_env), open_line() as probe, letter_hook(service_env, recipient.launch_id) as reconnecting:
            lines = probe.iter_lines()
            assert next(lines) == "ready"
            assert list(lines) == ["close"]
            assert command(service_env, "stop").returncode == 0
            with running_host(service_env):
                sender.send(destination, "Third letter", [], "third", None)
                hook_ended(reconnecting, 2, pointer)


def test_letter_hook_stays_quiet_for_members_and_foreign_sessions(service_env: dict[str, str], tmp_path: Path) -> None:
    repo = mailbox(tmp_path, "target")
    session = SessionStore(tmp_path).create_session("keeper", "claude", "fixture-account", repo)
    recipient = caller(tmp_path, repo, session=session)
    without_address = caller(tmp_path, repo, session=session)
    publish_launch(tmp_path, replace(without_address, session_id="", conversation_id=""))
    for launch_id, markers in (
        (recipient.launch_id, {"LEGION_ROLE": "member"}),
        (recipient.launch_id, {"LEGION_TASK": "fixture-task"}),
        ("f" * 32, {}),
        ("", {}),
        (without_address.launch_id, {}),
    ):
        with letter_hook(service_env, launch_id, **markers) as hook:
            hook_ended(hook, 0)


def test_letter_hook_rejects_an_inherited_launch_for_another_thread(service_env: dict[str, str], tmp_path: Path) -> None:
    repo = mailbox(tmp_path, "target")
    session = SessionStore(tmp_path).create_session("keeper", "claude", "fixture-account", repo)
    recipient = caller(tmp_path, repo, session=session)
    publish_launch(tmp_path, replace(recipient, thread="fixture-thread"))
    with letter_hook(service_env, recipient.launch_id, thread="foreign-thread") as hook:
        hook_ended(hook, 0)


def test_copilot_letter_waiter_accepts_the_thread_recorded_after_clear(service_env: dict[str, str]) -> None:
    run_letter_probe(service_env, "exercise_copilot_clear")


def exercise_copilot_clear(service_env: dict[str, str]) -> None:
    if sys.platform == "win32":
        service_env["__PYVENV_LAUNCHER__"] = sys.executable
    tmp_path = Path(service_env["LEGION_HOME"])
    repo = mailbox(tmp_path, "target")
    session = SessionStore(tmp_path).create_session("keeper", "copilot", "fixture-account", repo)
    recipient = caller(tmp_path, repo, session=session)
    environment = service_env | {"LEGION_LAUNCH_ID": recipient.launch_id}
    for source, thread in (("startup", "fixture-thread"), ("new", "cleared-thread")):
        assert recipient.call_id in mode_text(environment, {"source": source, "sessionId": thread})

    with letter_hook(service_env, recipient.launch_id, session_field="sessionId") as old:
        hook_ended(old, 0)

    source = caller(tmp_path, mailbox(tmp_path, "source", "sender"), guardian="sender")
    with running_host(service_env), post_http(10) as http, letter_hook(service_env, recipient.launch_id, thread="cleared-thread", session_field="sessionId") as restarted:
        PostClient(http, tmp_path, source).send(Mailbox(guardian="keeper"), "New letter", [], "new", None)
        hook_ended(restarted, 2, "A letter arrived. Read it with inbox and take it before working.\n")


def test_letter_hook_stops_retrying_when_its_launch_note_disappears(service_env: dict[str, str], tmp_path: Path) -> None:
    repo = mailbox(tmp_path, "target")
    recipient = caller(tmp_path, repo)
    note = launch_path(tmp_path, recipient.launch_id)
    with letter_hook(service_env, recipient.launch_id) as hook:
        eventually(lambda: any(note.parent.glob("*.pid")), "the letter hook to register")
        note.unlink()
        hook_ended(hook, 0)


def test_service_closes_the_letter_line_of_a_crashed_launcher(service_env: dict[str, str], tmp_path: Path) -> None:
    recipient = caller(tmp_path, mailbox(tmp_path, "target"))
    note = launch_path(tmp_path, recipient.launch_id)
    launcher = """
import os
from pathlib import Path
from threading import Event
from legion.core._stop_event import registered

with registered(Path(os.environ["LEGION_HOME"]), account=("codex", "fixture-account"), launch_id=os.environ["FIXTURE_LAUNCH"]):
    Event().wait()
"""
    probe = """
import os
from pathlib import Path
from legion.host._post_client import post_http
from legion.host._service_folder import ServiceFolder

home = Path(os.environ["LEGION_HOME"])
state = ServiceFolder(home).read()
headers = {"Authorization": state.authorization, "Legion-Call-Id": os.environ["FIXTURE_CALL"]}
with post_http(75) as http, http.stream("GET", f"http://{state.address}/post/guardian/events", headers=headers) as response:
    assert response.status_code == 200
    lines = response.iter_lines()
    assert next(lines) == "ready"
    (home / "line-ready").touch()
    assert list(lines) == ["close"]
"""
    with running_host(service_env), subprocess.Popen([python_executable(), "-c", launcher], env=service_env | {"FIXTURE_LAUNCH": recipient.launch_id}) as fake:
        try:
            eventually((note.parent / f"{fake.pid}.pid").is_file, "the fake launcher to register")
            with subprocess.Popen([python_executable(), "-c", probe], env=service_env | {"FIXTURE_CALL": recipient.call_id}) as line:
                try:
                    eventually((tmp_path / "line-ready").is_file, "the letter line to open")
                    fake.kill()
                    fake.wait(timeout=10)  # wait-ok: the fake launcher was just killed
                    assert line.wait(timeout=75) == 0  # wait-ok: the service checks launches once a minute
                    assert not note.exists()
                finally:
                    if line.poll() is None:
                        line.kill()
        finally:
            if fake.poll() is None:
                fake.kill()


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
notices = PostNotices(stores.sessions, wake)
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
