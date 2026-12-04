import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

from legion.core import _process
from legion.core._detach import DetachError, spawn_detached

from detach_fake import wait_for
from detach_job import kill_on_close_job

FAKE = Path(__file__).with_name("detach_fake.py")
WINDOWS = sys.platform == "win32"
TIMEOUT = 15


@pytest.mark.parametrize("missing_executable", [True, False], ids=["missing-executable", "empty-command"])
def test_spawn_refuses_invalid_command(tmp_path: Path, missing_executable: bool) -> None:
    command = [str(tmp_path / "missing executable")] if missing_executable else []
    with pytest.raises(DetachError) as error:
        spawn_detached(command, cwd=tmp_path, stdin=None, stdout=tmp_path / "stdout", stderr=tmp_path / "stderr", environment=os.environ)
    assert len(str(error.value).splitlines()) == 1
    if not missing_executable:
        assert str(error.value) == "runner command is empty"


def test_spawn_with_unreadable_identity_still_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deny_identity(pid: int) -> psutil.Process:
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr(psutil, "Process", deny_identity)
    (tmp_path / "release").touch()
    command = [sys.executable, str(FAKE), "runner", str(tmp_path)]
    identity = spawn_detached(
        command,
        cwd=tmp_path,
        stdin=None,
        stdout=tmp_path / "stdout",
        stderr=tmp_path / "stderr",
        environment={**os.environ, "DETACH_TEST_VALUE": "detached log"},
    )
    assert identity is None
    wait_for(tmp_path / "finished")
    assert (tmp_path / "stderr").read_text(encoding="utf-8") == "detached log\n"


@pytest.mark.parametrize(
    "case",
    [
        "parent-exit",
        "end-tree",
        pytest.param("taskkill", marks=pytest.mark.skipif(not WINDOWS, reason="Windows tree kill")),
        pytest.param("killpg", marks=pytest.mark.skipif(WINDOWS, reason="POSIX process group")),
        pytest.param("job-allowed", marks=pytest.mark.skipif(not WINDOWS, reason="Windows job")),
        pytest.param("job-denied", marks=pytest.mark.skipif(not WINDOWS, reason="Windows job")),
        "stdio-eof",
    ],
)
def test_dispatcher_shutdown(tmp_path: Path, case: str) -> None:
    root = tmp_path / "run with spaces"
    root.mkdir()
    (root / "brief").write_bytes(b"member brief\n")
    with subprocess.Popen(
        [sys.executable, str(FAKE), "host", str(root), case],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        start_new_session=not WINDOWS,
    ) as host:
        try:
            _stop_dispatcher(host, root, case)
            if case == "job-denied":
                assert (root / "refused").read_text(encoding="utf-8").startswith("this host does not let a run outlive it:")
                assert not (root / "ready").exists()
                return
            assert not (root / "refused").exists(), (root / "refused").read_text(encoding="utf-8")
            assert not (root / "finished").exists()
            (root / "release").touch()
            result = subprocess.run([sys.executable, str(FAKE), "collect", str(root)], capture_output=True, check=False, timeout=TIMEOUT + 5)
            assert result.returncode == 0, result.stderr.decode(errors="replace")
            assert json.loads(result.stdout) == ["done", 0]
            assert (root / "stdout").read_text(encoding="utf-8") == ("" if case == "stdio-eof" else "member brief\n")
            assert (root / "stderr").read_text(encoding="utf-8") == "detached log\n"
        finally:
            (root / "exit-host").touch()
            (root / "release").touch()
            if host.poll() is None:
                host.kill()


def _stop_dispatcher(host: subprocess.Popen[bytes], root: Path, case: str) -> None:
    if case in ("parent-exit", "stdio-eof"):
        try:
            output, errors = host.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pytest.fail("dispatcher stdio stayed open with the runner held")
        assert host.returncode == 0, errors.decode(errors="replace")
        assert output.strip() == b"dispatcher stopped"
        wait_for(root / "ready")
        return

    wait_for(root / "host")
    pid = int((root / "host").read_text(encoding="ascii"))
    if case.startswith("job-"):
        with kill_on_close_job(pid, breakaway=case == "job-allowed"):
            (root / "launch").touch()
            wait_for(root / "launched")
            if case == "job-allowed":
                wait_for(root / "ready")
    else:
        wait_for(root / "launched")
        wait_for(root / "ready")
        if case == "end-tree":
            _process.end_tree(psutil.Process(pid))
        elif case == "taskkill":
            subprocess.run(
                [str(Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"), "/PID", str(pid), "/T", "/F"],
                check=True,
                capture_output=True,
                timeout=TIMEOUT,
            )
        else:
            assert sys.platform != "win32"
            os.killpg(host.pid, signal.SIGKILL)
    output, errors = host.communicate(timeout=TIMEOUT)
    assert not output, (output, errors)
