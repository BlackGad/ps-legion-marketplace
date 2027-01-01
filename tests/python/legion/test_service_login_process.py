import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from contextlib import suppress
from pathlib import Path
from time import monotonic

import psutil
import pytest
from powershell_test import powershell_test_command
from ps.service import Service
from waiting import WaitTimeoutError, eventually

from legion.core._home import repo_key, resolve_directory
from legion.host.__main__ import main

if sys.platform != "win32":
    import pwd


pytestmark = pytest.mark.integration
hosted_login = pytest.mark.skipif(
    os.environ.get("LEGION_TEST_LOGIN_START") != "1" or os.environ.get("GITHUB_ACTIONS") != "true",
    reason="real login entries are exercised only by the hosted process job",
)
supported_login = pytest.mark.skipif(sys.platform not in ("win32", "darwin", "linux"), reason="requires a supported login manager")


def host_command(env: dict[str, str], command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "legion.host", command], env=env, capture_output=True, text=True, timeout=45, check=False)


def login_environment(home: Path) -> dict[str, str]:
    home.mkdir()
    env = {**os.environ, "LEGION_HOME": str(home), "LEGION_TEST_SERVICE_LOOPBACK": "1"}
    env.pop("LEGION_TEST_NO_LOGIN_START")
    if sys.platform != "win32":
        # launchd and the systemd user manager read the runner's actual config directory.
        env["HOME"] = pwd.getpwuid(os.getuid()).pw_dir
        if sys.platform == "linux":
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return env


def login_state(env: dict[str, str], home: Path) -> str:
    # For a host that did not come back. The test log is public: only the named fields of the login manager's answer go into it.
    name = f"org.legion.host.{repo_key(resolve_directory(home)).rsplit('-', 1)[-1]}"
    if sys.platform == "win32":
        script = f"""Get-ScheduledTask -TaskName '{name}.*' | ForEach-Object {{ "State: $($_.State)"; "LastTaskResult: $(($_ | Get-ScheduledTaskInfo).LastTaskResult)" }}"""
        command, field = ["powershell.exe", "-NoProfile", "-Command", powershell_test_command(script)], r"(State|LastTaskResult): "
    elif sys.platform == "darwin":
        # The job's own fields sit one tab in; its environment sits deeper.
        command, field = ["/bin/launchctl", "print", f"gui/{os.getuid()}/{name}"], r"\t(state|last exit code|runs) = "
    else:
        properties = "ActiveState,SubState,Result,ExecMainStatus,NRestarts"
        command, field = ["systemctl", "--user", "show", f"{name}.service", f"--property={properties}"], r"(ActiveState|SubState|Result|ExecMainStatus|NRestarts)="
    try:
        answer = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace", timeout=120, check=False)
    except Exception as error:
        return f"Login entry unknown: {type(error).__name__}"
    return "\n".join([f"Login entry (query exit {answer.returncode}):", *(line for line in answer.stdout.splitlines() if re.match(field, line))])


@hosted_login
@supported_login
def test_login_restarts_after_kill_and_stays_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "Légion home"
    env = login_environment(home)
    log = home / ".legion/service/service.log"
    answers: Counter[str] = Counter()

    def healthy_pid(previous: int = 0) -> int:
        status = host_command(env, "status")
        match = re.search(r"\bPID (\d+)\)", status.stdout)
        answers[f"exit {status.returncode}: {status.stdout}"] += 1
        if status.returncode == 0 and match and int(match[1]) != previous:
            assert "Start at login: enabled" in status.stdout
            return int(match[1])
        return 0

    try:
        registered = host_command(env, "register")
        assert registered.returncode == 0, registered.stdout
        first = eventually(healthy_pid, "registered host answers")
        killed = psutil.Process(first)
        killed.kill()
        try:
            second = eventually(lambda: healthy_pid(first), "a different host answers after the crash")
        except WaitTimeoutError as error:
            error.add_note(f"Killed PID {first}, still running: {killed.is_running()}. Status answers: {dict(answers)}")
            with suppress(OSError, ValueError):  # A missing or unreadable log keeps the restart failure.
                error.add_note(login_state(env, home))
                error.add_note(log.read_text(encoding="utf-8")[-2000:])
            raise
        starts = log.read_text(encoding="utf-8").count("Legion service started")
        process = psutil.Process(second)
        delay = 10 if sys.platform == "darwin" else 2
        with monkeypatch.context() as stop_env:
            for key in ("LEGION_HOME", "HOME", "XDG_RUNTIME_DIR", "LEGION_TEST_NO_LOGIN_START"):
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
        stopped = host_command(env, "stop")
        assert stopped.returncode == 0, stopped.stdout
        assert not (log.parent / "state.json").exists()
        assert log.read_text(encoding="utf-8").splitlines()[-1].endswith("Legion service stopped")
        assert host_command(env, "register").returncode == 0
        eventually(healthy_pid, "register starts the host after a clean stop")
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


@hosted_login
@pytest.mark.skipif(sys.platform != "win32", reason="Windows Task Scheduler sends CTRL_BREAK to the child process group")
@pytest.mark.parametrize("delay", [18, 25])
def test_windows_manager_allows_twenty_seconds_after_ctrl_break(tmp_path: Path, delay: int) -> None:
    probe = tmp_path / "probe.py"
    ready = tmp_path / "ready"
    signalled = tmp_path / "signalled"
    finished = tmp_path / "finished"
    probe.write_text(
        f"""
import signal
from os import getpid
from pathlib import Path
from time import sleep

def stop(sig, frame):
    Path({str(signalled)!r}).touch()
    sleep({delay})  # wait-ok: exercise the manager's shutdown allowance
    Path({str(finished)!r}).touch()
    raise SystemExit(0)

signal.signal(signal.SIGBREAK, stop)
Path({str(ready)!r}).write_text(str(getpid()), encoding="utf-8")
while True:
    sleep(0.1)  # wait-ok: remain available for CTRL_BREAK
""",
        encoding="utf-8",
    )
    name = f"org.legion.test.{repo_key(tmp_path).rsplit('-', 1)[-1]}"
    service = Service(name, [sys.executable, str(probe)])
    try:
        service.register()
        pid = int(eventually(lambda: ready.is_file() and ready.read_text(encoding="utf-8"), "Windows service probe to publish its PID"))
        service.stop()
        assert not psutil.pid_exists(pid)  # wait-ok: stop must return after process exit
        assert signalled.is_file()
        assert finished.is_file() is (delay < 20)
    finally:
        service.unregister()


@hosted_login
@supported_login
def test_installed_service_answers_from_a_new_process_after_reinstall(tmp_path: Path) -> None:
    home = tmp_path / "installed service home"
    env = login_environment(home)
    tool_dir = tmp_path / "tools"
    env.update({"UV_TOOL_DIR": str(tool_dir), "UV_TOOL_BIN_DIR": str(tmp_path / "bin"), "UV_PYTHON_DOWNLOADS": "never", "UV_PYTHON": getattr(sys, "_base_executable", sys.executable)})
    # The hosted job may fetch the locked wheels. The ordinary socket fence stays active.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env.pop(name, None)
        env.pop(name.lower(), None)
    assert shutil.which("uv", path=env["PATH"])
    installation = """
import sys
from pathlib import Path
from legion.services.installation import _uv_tool
root, home, receipt = sys.argv[1:]
result = _uv_tool.install(Path(root), Path(home), receipt=receipt, updating=receipt == "reinstalled", progress=print)
print(*result.lines)
"""
    plugin = Path(__file__).resolve().parents[3] / "plugins/legion"
    installed = tool_dir / "legion" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    def invoke(python: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([python, *arguments], env=env, capture_output=True, encoding="utf-8", timeout=180, check=False)

    def manage(command: str, python: str = str(installed)) -> subprocess.CompletedProcess[str]:
        return invoke(python, "-I", "-m", "legion.cli", "--home", str(home), "service", command)

    def healthy_pid(previous: int = 0) -> int:
        status = manage("status")
        match = re.search(r"\bPID (\d+)\)", status.stdout)
        if status.returncode == 0 and match and int(match[1]) != previous:
            assert "Start at login: enabled" in status.stdout
            return int(match[1])
        return 0

    try:
        first_install = invoke(sys.executable, "-c", installation, str(plugin), str(home), "first install")
        assert first_install.returncode == 0, first_install.stdout
        first = eventually(healthy_pid, "installed service answers", timeout=30)
        replaced = invoke(str(installed), "-I", "-c", installation, str(plugin), str(home), "reinstalled")
        assert replaced.returncode == 0, replaced.stdout
        if sys.platform == "win32":
            log = home / ".legion/temp/uv-tool.log"
            eventually(lambda: log.is_file() and "Legion updated." in log.read_text(encoding="utf-8"), "handover finishes the reinstall", timeout=300)
        eventually(lambda: healthy_pid(first), "service answers from a new process after reinstall", timeout=30)
    finally:
        cleanup_python = str(installed) if installed.is_file() else sys.executable
        removed = manage("unregister", cleanup_python)
        assert removed.returncode == 0, removed.stdout
        status = manage("status", cleanup_python)
        assert status.returncode == 1, status.stdout
        assert "Start at login: disabled" in status.stdout
        assert not (home / ".legion/service/state.json").exists()
