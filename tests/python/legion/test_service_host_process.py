import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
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
    if sys.platform == "win32":
        # Keep the virtual environment while bypassing its Windows redirector process.
        env["__PYVENV_LAUNCHER__"] = sys.executable
    return env


def python_executable() -> str:
    return getattr(sys, "_base_executable", sys.executable) if sys.platform == "win32" else sys.executable


def command(env: dict[str, str], verb: str) -> subprocess.CompletedProcess[str]:
    if verb == "stop":
        # The subprocess tests a terminal host with no login job. Keep the real manager fenced.
        code = """
from unittest.mock import Mock
from ps.di import Priority
from ps.service import Service, ServiceStatus
from legion.host import _container
from legion.host.__main__ import main
build_container = _container.build_container

def fake_login(home):
    container = build_container(home)
    manager = Mock(spec=Service)
    manager.status.return_value = ServiceStatus.NOT_REGISTERED
    container.register(Service, priority=Priority.HIGH).factory(lambda: manager)
    return container

_container.build_container = fake_login
raise SystemExit(main())
"""
        arguments = ["-c", code, verb]
    else:
        arguments = ["-m", "legion.host", verb]
    return subprocess.run([python_executable(), *arguments], env=env, capture_output=True, text=True, timeout=15, check=False)


@contextmanager
def running_host(env: dict[str, str]) -> Iterator[subprocess.Popen[str]]:
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    with subprocess.Popen([python_executable(), "-m", "legion.host", "run"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=flags) as process:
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
    assert command(service_env, "stop").stdout.strip() == "skip: Legion service (already stopped)"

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
