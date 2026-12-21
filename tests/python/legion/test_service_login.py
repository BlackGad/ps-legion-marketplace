import base64
import json
import plistlib
import re
import subprocess
from pathlib import Path
from unittest.mock import Mock

import psutil
import pytest

from legion.host import _login_windows
from legion.host._login import LoginSettings
from legion.host._login_linux import SystemdLogin
from legion.host._login_macos import LaunchdLogin
from legion.host._login_windows import TaskSchedulerLogin


class Tool:
    def __init__(self, *codes: int) -> None:
        self.codes = iter(codes)
        self.calls: list[list[str]] = []
        self.inputs: list[str] = []

    def __call__(self, args: list[str], *, input_text: str = "") -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        self.inputs.append(input_text)
        return subprocess.CompletedProcess(args, next(self.codes), "", "")


def settings(tmp_path: Path) -> LoginSettings:
    python = tmp_path / "Python env" / "python.exe"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.touch()
    return LoginSettings(tmp_path / "Légion & home", python)


def test_systemd_registration(tmp_path: Path) -> None:
    config = settings(tmp_path)
    tool = Tool(0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    login = SystemdLogin(config, tmp_path, tool)
    assert login.register().code == 0
    assert login.status() == "enabled"
    unit = login.path.read_text(encoding="utf-8")
    assert "Restart=on-failure" in unit
    assert json.dumps(str(config.home), ensure_ascii=False) in unit
    assert login.register(running=True).message.startswith("skip: ")
    assert login.unregister().code == 0
    assert login.status() == "disabled"
    assert login.unregister().message.startswith("skip: ")
    assert [args[2] for args in tool.calls] == [
        "show",
        "daemon-reload",
        "enable",
        "is-failed",
        "start",
        "show",
        "is-enabled",
        "show",
        "is-enabled",
        "show",
        "disable",
        "daemon-reload",
        "show",
    ]


def test_systemd_no_session_leaves_no_unit(tmp_path: Path) -> None:
    login = SystemdLogin(settings(tmp_path), tmp_path, Tool(1))
    assert login.register().code == 2
    assert not login.path.exists()


@pytest.mark.parametrize("disable_code", [0, 1])
def test_systemd_start_failure_rolls_back(tmp_path: Path, disable_code: int) -> None:
    tool = Tool(0, 0, 0, 1, 1, disable_code, 0)
    login = SystemdLogin(settings(tmp_path), tmp_path, tool)
    assert login.register().code == 2
    assert tool.calls[-2] == ["systemctl", "--user", "disable", "--now", login.path.name]
    assert tool.calls[-1] == ["systemctl", "--user", "daemon-reload"]
    assert not login.path.exists()


def test_systemd_repairs_stale_definition_and_restarts_failed_unit(tmp_path: Path) -> None:
    config = settings(tmp_path)
    tool = Tool(*([0] * 13))
    login = SystemdLogin(config, tmp_path, tool)
    stale = SystemdLogin(LoginSettings(config.home, tmp_path / "missing % Python"), tmp_path, tool)
    login.path.parent.mkdir(parents=True)
    login.path.write_text(stale.definition(), encoding="utf-8")
    assert login.status() == "broken"
    assert login.register().code == 0
    assert login.path.read_text(encoding="utf-8") == login.definition()
    assert login.register().code == 0
    assert [args[2] for args in tool.calls] == [
        "show",
        "is-enabled",
        "show",
        "is-enabled",
        "daemon-reload",
        "is-failed",
        "reset-failed",
        "restart",
        "show",
        "is-enabled",
        "is-failed",
        "reset-failed",
        "restart",
    ]


def test_systemd_status_reports_unavailable_without_user_session(tmp_path: Path) -> None:
    login = SystemdLogin(settings(tmp_path), tmp_path, Tool(1))
    login.path.parent.mkdir(parents=True)
    login.path.write_text(login.definition(), encoding="utf-8")
    assert login.status() == "unavailable"


@pytest.mark.parametrize("code", [0, 1])
def test_systemd_stop_keeps_unit(tmp_path: Path, code: int) -> None:
    tool = Tool(code)
    login = SystemdLogin(settings(tmp_path), tmp_path, tool)
    assert login.stop().message.startswith("skip: ")
    login.path.parent.mkdir(parents=True)
    login.path.write_text(login.definition(), encoding="utf-8")

    assert login.stop().code == (0 if code == 0 else 2)
    assert tool.calls == [["systemctl", "--user", "stop", login.path.name]]
    assert login.path.read_text(encoding="utf-8") == login.definition()


@pytest.mark.parametrize(("codes", "expected"), [((0,), 0), ((5, 113), 0), ((5, 5), 2)])
def test_launchd_stop_keeps_plist(tmp_path: Path, codes: tuple[int, ...], expected: int) -> None:
    tool = Tool(*codes)
    login = LaunchdLogin(settings(tmp_path), tmp_path, 42, tool)
    assert login.stop().message.startswith("skip: ")
    login.path.parent.mkdir(parents=True)
    login.path.write_bytes(login.definition())

    assert login.stop().code == expected
    assert [args[1:] for args in tool.calls] == [["bootout", login.target], *([["print", login.target]] if len(codes) == 2 else [])]
    assert login.path.read_bytes() == login.definition()


def test_launchd_registration(tmp_path: Path) -> None:
    config = settings(tmp_path)
    tool = Tool(0, 113, 113, 0, 0, 0)
    login = LaunchdLogin(config, tmp_path, 42, tool)
    assert login.register().code == 0
    plist = plistlib.loads(login.path.read_bytes())
    assert plist["ProgramArguments"] == [str(config.python), "-m", "legion.host", "run", "--home", str(config.home)]
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["ThrottleInterval"] >= 10
    assert login.register(running=True).message.startswith("skip: ")
    assert login.unregister().code == 0
    assert login.unregister().message.startswith("skip: ")
    assert tool.calls == [
        ["/bin/launchctl", "print", "gui/42"],
        ["/bin/launchctl", "bootout", f"gui/42/{config.name}"],
        ["/bin/launchctl", "print", f"gui/42/{config.name}"],
        ["/bin/launchctl", "bootstrap", "gui/42", str(login.path)],
        ["/bin/launchctl", "print", f"gui/42/{config.name}"],
        ["/bin/launchctl", "bootout", f"gui/42/{config.name}"],
    ]


def test_launchd_failed_bootstrap_removes_plist(tmp_path: Path) -> None:
    login = LaunchdLogin(settings(tmp_path), tmp_path, 42, Tool(0, 113, 113, 5))
    assert login.register().code == 2
    assert not login.path.exists()


def test_launchd_repairs_stale_definition_and_starts_existing_job(tmp_path: Path) -> None:
    config = settings(tmp_path)
    tool = Tool(0, 0, 0, 0, 0)
    login = LaunchdLogin(config, tmp_path, 42, tool)
    stale = LaunchdLogin(LoginSettings(config.home, tmp_path / "missing Python"), tmp_path, 42, tool)
    login.path.parent.mkdir(parents=True)
    login.path.write_bytes(stale.definition())
    assert login.status() == "broken"
    assert login.register().code == 0
    assert login.path.read_bytes() == login.definition()
    assert login.register().code == 0
    assert [args[1] for args in tool.calls] == ["print", "bootout", "bootstrap", "print", "kickstart"]


def test_task_scheduler_registration(tmp_path: Path) -> None:
    config = settings(tmp_path)
    config.python.with_name("pythonw.exe").touch()
    tool = Tool(0, 3, 0, 3)
    login = TaskSchedulerLogin(config, tool)
    xml = login.definition()
    assert re.search(r"<RegistrationInfo><Description>Legion service at login \([0-9a-f]{12}\)</Description></RegistrationInfo>", xml)
    assert login.definition() == xml
    moved_python = TaskSchedulerLogin(LoginSettings(config.home, config.python.parent / "moved" / config.python.name), tool)
    assert re.findall(r"<Description>(.*?)</Description>", moved_python.definition()) != re.findall(r"<Description>(.*?)</Description>", xml)
    assert "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>" in xml
    assert "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in xml
    assert "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" in xml
    assert "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" in xml
    assert "pythonw.exe" in xml
    assert str(config.home).replace("&", "&amp;") in xml
    assert login.register().code == 0
    assert login.register(running=True).message.startswith("skip: ")
    assert login.unregister().code == 0
    assert login.unregister().message.startswith("skip: ")
    assert all(Path(args[0]).name == "powershell.exe" and args[1:3] == ["-NoProfile", "-NonInteractive"] for args in tool.calls)
    assert base64.b64decode(tool.inputs[0]).decode() == xml
    register = base64.b64decode(tool.calls[0][-1]).decode("utf-16-le")
    assert "$task.Definition.RegistrationInfo.Description -ceq" in register
    assert ".NewTask(" not in register
    assert "$folder.RegisterTask($name, $xml, 6, $sid, $null, 3, $null)" in register
    assert "$task.Run($null)" in register
    unregister = base64.b64decode(tool.calls[2][-1]).decode("utf-16-le")
    assert unregister.index("$task.Enabled = $false") < unregister.index("$task.Stop(0)") < unregister.index("$folder.DeleteTask($name, 0)")


@pytest.mark.parametrize("command", ["register", "unregister"])
def test_task_scheduler_failure_includes_hresult(tmp_path: Path, command: str) -> None:
    config = settings(tmp_path)
    config.python.with_name("pythonw.exe").touch()
    login = TaskSchedulerLogin(config, Tool(2147942405))
    result = getattr(login, command)()
    assert result.code == 2
    assert "HRESULT -2147024891" in result.message


@pytest.mark.parametrize("path", ["home", "python"])
@pytest.mark.parametrize("pattern", ["%name%", "$("])
def test_task_scheduler_refuses_expanded_paths(tmp_path: Path, path: str, pattern: str) -> None:
    config = settings(tmp_path / pattern if path == "python" else tmp_path)
    if path == "home":
        config = LoginSettings(config.home / pattern, config.python)
    config.python.with_name("pythonw.exe").touch()
    login = TaskSchedulerLogin(config, Tool())
    assert login.register().code == 2
    assert "contains" in login.register().message


@pytest.mark.parametrize(("code", "status"), [(0, "enabled"), (3, "disabled"), (5, "broken"), (2147942405, "unavailable (HRESULT -2147024891)")])
def test_task_scheduler_status(tmp_path: Path, code: int, status: str) -> None:
    assert TaskSchedulerLogin(settings(tmp_path), Tool(code)).status() == status


@pytest.mark.parametrize(("code", "expected"), [(0, 0), (3, 0), (2147942405, 2)])
def test_task_scheduler_stop_keeps_task(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, expected: int) -> None:
    tool = Tool(code)
    monkeypatch.setattr(psutil, "process_iter", lambda: iter(()))
    assert TaskSchedulerLogin(settings(tmp_path), tool).stop().code == expected
    script = base64.b64decode(tool.calls[0][-1]).decode("utf-16-le")
    assert "$task.Stop(0)" in script
    assert "$task.GetInstances(0).Count" in script
    assert "$task.Enabled =" not in script
    assert "DeleteTask" not in script


@pytest.mark.parametrize("exits", [True, False])
def test_task_scheduler_stop_waits_for_surviving_supervisor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exits: bool) -> None:
    config = settings(tmp_path)
    parent = Mock(spec=psutil.Process)
    parent.name.return_value = "pythonw.exe"
    parent.username.return_value = psutil.Process().username()
    parent.cmdline.return_value = ["pythonw.exe", *config.arguments(), "--supervise"]
    other = Mock(spec=psutil.Process)
    other.name.return_value = "pythonw.exe"
    other.username.return_value = parent.username.return_value
    other.cmdline.return_value = ["pythonw.exe", *LoginSettings(tmp_path / "other", config.python).arguments(), "--supervise"]
    waited = Mock(return_value=([parent], []) if exits else ([], [parent]))
    monkeypatch.setattr(psutil, "process_iter", lambda: iter((parent, other)))
    monkeypatch.setattr(psutil, "wait_procs", waited)

    assert TaskSchedulerLogin(config, Tool(0)).stop().code == (0 if exits else 2)
    parent.terminate.assert_called_once_with()
    other.terminate.assert_not_called()
    waited.assert_called_once_with([parent], timeout=5)


@pytest.mark.parametrize(
    ("child_exits", "result", "restarts"),
    [([1, 15, 0], 0, 2), ([1, 1, 1, 1, 1], 1, 4), ([0], 0, 0)],
)
def test_windowless_parent_restarts_failures_but_respects_clean_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, child_exits: list[int], result: int, restarts: int) -> None:
    config = settings(tmp_path)
    exits = iter(child_exits)
    waits: list[float] = []

    def child(args: list[str], *, check: bool) -> subprocess.CompletedProcess[str]:
        assert args == [str(config.python), *config.arguments()]
        assert not check
        return subprocess.CompletedProcess(args, next(exits))

    monkeypatch.setattr(subprocess, "run", child)
    monkeypatch.setattr(_login_windows, "sleep", waits.append)
    assert _login_windows.supervise(config) == result
    assert waits == [2] * restarts
