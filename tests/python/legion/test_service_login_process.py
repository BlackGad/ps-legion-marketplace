import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic
from typing import Optional
from uuid import uuid4

import psutil
import pytest
from waiting import eventually

from legion.host.__main__ import main
from legion.host._login import LoginSettings, run_tool
from legion.host._login_windows import TaskSchedulerLogin

if sys.platform != "win32":
    import pwd


pytestmark = pytest.mark.integration


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows Task Scheduler")
def test_task_scheduler_missing_entry_is_disabled(tmp_path: Path) -> None:
    login = TaskSchedulerLogin(LoginSettings(tmp_path / uuid4().hex, Path(sys.executable)), run_tool)
    assert login.status() == "disabled"


def host_command(env: dict[str, str], command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "legion.host", command], env=env, capture_output=True, text=True, timeout=45, check=False)


def windows_host_processes(env: dict[str, str]) -> bool:
    powershell = Path(os.environ["SYSTEMROOT"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = """
$ErrorActionPreference = 'Stop'
$pattern = [regex]::Escape(' -m legion.host run --home "' + $env:LEGION_HOME + '"') + '( |$)'
$hosts = Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
    Where-Object { $_.CommandLine -match $pattern }
if ($hosts) { exit 3 }
"""
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )
    assert result.returncode in (0, 3), f"Windows process query failed ({result.returncode})"
    return result.returncode == 3


@pytest.mark.skipif(
    os.environ.get("LEGION_TEST_LOGIN_START") != "1" or os.environ.get("GITHUB_ACTIONS") != "true",
    reason="real login entries are exercised only by the hosted process job",
)
@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_login_restarts_after_kill_and_stays_stopped(platform: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    if sys.platform != platform:
        pytest.skip(f"requires {platform}")
    home = tmp_path / "Légion home"
    home.mkdir()
    env = {**os.environ, "LEGION_HOME": str(home), "LEGION_TEST_SERVICE_LOOPBACK": "1"}
    entry: Optional[Path] = None
    if sys.platform != "win32":
        # launchd and the systemd user manager read the runner's actual config directory.
        user_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        env["HOME"] = str(user_home)
        env.pop("XDG_CONFIG_HOME", None)
        name = LoginSettings(home, Path(sys.executable)).name
        if sys.platform == "darwin":
            entry = user_home / "Library" / "LaunchAgents" / f"{name}.plist"
        else:
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
            entry = user_home / ".config" / "systemd" / "user" / f"{name}.service"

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
        os.kill(first, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
        second = eventually(lambda: healthy_pid(first), "a different host answers after the crash")
        log = home / ".legion/service/service.log"
        starts = log.read_text(encoding="utf-8").count("Legion service started")
        process = psutil.Process(second)
        delay = 10 if sys.platform == "darwin" else 2
        with monkeypatch.context() as stop_env:
            stop_env.setattr(sys, "argv", ["legion.host", "stop"])
            for key in ("LEGION_HOME", "HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"):
                if key in env:
                    stop_env.setenv(key, env[key])
                else:
                    stop_env.delenv(key, raising=False)
            killed_at = monotonic()
            process.kill()
            process.wait(timeout=delay)
            assert monotonic() - killed_at < delay, "stop must be requested inside the restart delay"
            # Invoke the command with imports already warm so interpreter startup cannot spend the retry gap.
            assert main() == 0, capsys.readouterr().out
        if sys.platform == "win32":
            assert not windows_host_processes(env), "no Windows host or supervisor should remain after stop"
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
        if sys.platform == "win32":
            assert windows_host_processes(env), "Windows process query should see the running host"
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
    assert entry is None or not entry.exists()
    if sys.platform == "win32":
        eventually(lambda: not windows_host_processes(env), "no Windows host or supervisor process remains for this home")
    if sys.platform == "linux" and entry is not None:
        assert not (entry.parent / "default.target.wants" / entry.name).is_symlink()
