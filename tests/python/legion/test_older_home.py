# A person walks from an older home to a working one, without opening a file.
import json
import os
import re
from pathlib import Path

import pytest
from cli_runner import run, terminal
from legion.reports import _proofs
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_store import SessionStore
from legion.services.status._models import Proof, ServiceReading, ServiceStatus
from older_home import GUARDIAN, make_older_home
from test_lifecycle import Lifecycle, lifecycle, recorded_tool_commands
from test_proofs_process import status_test
from test_service_host_process import running_host, service_env

__all__ = ["lifecycle", "recorded_tool_commands", "service_env"]

# What a screen says when it sends the person to a file. An install plan may name the files that it changes itself.
SENDS_TO_A_FILE = re.compile(r"File: |\b(edit|restore|replace|move|fix|check|remove|delete)\b[^\n]*\.(json|md|toml|sqlite3)\b", re.IGNORECASE)


@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_start_new_session_and_status_on_an_older_home(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    home = lifecycle.home
    make_older_home(home)
    lifecycle.enable("claude")
    running = ServiceReading(service=ServiceStatus(state="running"), post_available=True, channels=[])
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: running)
    # The proofs start processes. The test below runs them on the same older home.
    monkeypatch.setattr(_proofs, "run_proofs", lambda *_: [Proof(name="Post", works=True)])

    installed = lifecycle.install().output

    # Start, New session, the old Guardian, its name and its duty. Then the tool opens.
    with terminal(monkeypatch, "\r\r\r\r", columns=200, rows=60) as screen:
        assert run(["--home", str(home)]) == 0
    started = screen.getvalue()

    status = lifecycle.invoke("status").output
    report = json.loads(lifecycle.invoke("status", "--json").stdout)["data"]

    assert "Legion removed the old channel settings and kept a copy." in installed
    assert "Guardian duty" in started
    guardian = GuardianStore(home).list_guardians().guardians[GUARDIAN]
    assert guardian is not None
    assert guardian.duties == ["developer"]
    assert [session.guardian for session in SessionStore(home).list_sessions(pytest.fail)] == [GUARDIAN]
    assert report["issues"] == []
    assert [line for screen in (installed, started, status) for line in screen.splitlines() if SENDS_TO_A_FILE.search(line)] == []


@pytest.mark.integration
def test_the_proofs_work_on_an_older_home(service_env: dict[str, str], tmp_path: Path) -> None:
    make_older_home(tmp_path)
    env = service_env | {name: os.environ[name] for name in ("PATH", "UV_CACHE_DIR")}
    with running_host(env):
        proofs = status_test(env)
    assert proofs == [Proof(name=name, works=True) for name in ("Post", "Start hook", "Legion's tools")]
