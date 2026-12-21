import os
import re
import subprocess
import sys
from pathlib import Path
from time import monotonic

import psutil
import pytest
from waiting import eventually

from legion.host.__main__ import main

if sys.platform != "win32":
    import pwd


pytestmark = pytest.mark.integration


def host_command(env: dict[str, str], command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "legion.host", command], env=env, capture_output=True, text=True, timeout=45, check=False)


@pytest.mark.skipif(
    os.environ.get("LEGION_TEST_LOGIN_START") != "1" or os.environ.get("GITHUB_ACTIONS") != "true",
    reason="real login entries are exercised only by the hosted process job",
)
@pytest.mark.skipif(sys.platform not in ("win32", "darwin", "linux"), reason="requires a supported login manager")
def test_login_restarts_after_kill_and_stays_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "Légion home"
    home.mkdir()
    env = {**os.environ, "LEGION_HOME": str(home), "LEGION_TEST_SERVICE_LOOPBACK": "1"}
    if sys.platform != "win32":
        # launchd and the systemd user manager read the runner's actual config directory.
        env["HOME"] = pwd.getpwuid(os.getuid()).pw_dir
        if sys.platform == "linux":
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

    def healthy_pid(previous: int = 0) -> int:
        status = host_command(env, "status")
        match = re.search(r"\bPID (\d+)\)", status.stdout)
        if status.returncode == 0 and match and int(match[1]) != previous:
            assert "Start at login: enabled" in status.stdout
            return int(match[1])
        return 0

    try:
        registered = host_command(env, "register")
        assert registered.returncode == 0, registered.stdout
        first = eventually(healthy_pid, "registered host answers")
        psutil.Process(first).kill()
        second = eventually(lambda: healthy_pid(first), "a different host answers after the crash")
        log = home / ".legion/service/service.log"
        starts = log.read_text(encoding="utf-8").count("Legion service started")
        process = psutil.Process(second)
        delay = 10 if sys.platform == "darwin" else 2
        with monkeypatch.context() as stop_env:
            for key in ("LEGION_HOME", "HOME", "XDG_RUNTIME_DIR"):
                if key in env:
                    stop_env.setenv(key, env[key])
                else:
                    stop_env.delenv(key, raising=False)
            # Load the platform's login manager before starting the restart timer.
            stop_env.setattr(sys, "argv", ["legion.host", "status"])
            main()
            assert "Start at login: enabled" in capsys.readouterr().out
            stop_env.setattr(sys, "argv", ["legion.host", "stop"])
            killed_at = monotonic()
            process.kill()
            process.wait(timeout=delay)
            assert main() == 0, capsys.readouterr().out
            assert monotonic() - killed_at < delay, "stop must finish inside the restart delay"
        eventually(lambda: monotonic() >= killed_at + delay + 0.1, "one restart delay after the crash")
        status = host_command(env, "status")
        assert status.returncode == 1, status.stdout
        assert "Start at login: enabled" in status.stdout
        assert log.read_text(encoding="utf-8").count("Legion service started") == starts
        restarted = host_command(env, "register")
        assert restarted.returncode == 0, restarted.stdout
        assert not restarted.stdout.startswith("skip: "), restarted.stdout
        eventually(healthy_pid, "register starts the stopped host")
        repeated = host_command(env, "register")
        assert repeated.returncode == 0, repeated.stdout
        assert repeated.stdout.startswith("skip: "), repeated.stdout
    finally:
        first_error = sys.exception()
        try:
            removed = host_command(env, "unregister")
            assert removed.returncode == 0, removed.stdout
        except Exception as cleanup_error:
            if first_error is None:
                raise
            first_error.add_note(f"Unregister also failed: {cleanup_error}")
    repeated = host_command(env, "unregister")
    assert repeated.returncode == 0
    assert repeated.stdout.startswith("skip: ")
    status = host_command(env, "status")
    assert status.returncode == 1
    assert "Start at login: disabled" in status.stdout
