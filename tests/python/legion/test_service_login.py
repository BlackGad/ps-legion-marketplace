import base64
import json
import plistlib
import subprocess
from pathlib import Path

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
    return LoginSettings(tmp_path / "Légion & home", tmp_path / "Python env" / "python.exe")


def test_systemd_registration(tmp_path: Path) -> None:
    config = settings(tmp_path)
    tool = Tool(0, 0, 0, 0, 0, 0, 0, 0, 0)
    login = SystemdLogin(config, tmp_path, tool)
    assert login.register().code == 0
    assert login.enabled()
    unit = login.path.read_text(encoding="utf-8")
    assert "Restart=on-failure" in unit
    assert json.dumps(str(config.home), ensure_ascii=False) in unit
    assert login.register().message.startswith("skip: ")
    assert login.unregister().code == 0
    assert not login.enabled()
    assert login.unregister().message.startswith("skip: ")
    assert [args[2] for args in tool.calls] == [
        "show",
        "daemon-reload",
        "enable",
        "start",
        "is-enabled",
        "is-enabled",
        "show",
        "disable",
        "daemon-reload",
    ]


def test_systemd_no_session_leaves_no_unit(tmp_path: Path) -> None:
    login = SystemdLogin(settings(tmp_path), tmp_path, Tool(1))
    assert login.register().code == 2
    assert not login.path.exists()


def test_systemd_start_failure_rolls_back(tmp_path: Path) -> None:
    tool = Tool(0, 0, 0, 1, 0, 0)
    login = SystemdLogin(settings(tmp_path), tmp_path, tool)
    assert login.register().code == 2
    assert tool.calls[-2] == ["systemctl", "--user", "disable", "--now", login.path.name]
    assert tool.calls[-1] == ["systemctl", "--user", "daemon-reload"]
    assert not login.path.exists()


def test_launchd_registration(tmp_path: Path) -> None:
    config = settings(tmp_path)
    tool = Tool(0, 0, 0)
    login = LaunchdLogin(config, tmp_path, 42, tool)
    assert login.register().code == 0
    plist = plistlib.loads(login.path.read_bytes())
    assert plist["ProgramArguments"] == [str(config.python), "-m", "legion.host", "run", "--home", str(config.home)]
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["ThrottleInterval"] >= 10
    assert login.register().message.startswith("skip: ")
    assert login.unregister().code == 0
    assert login.unregister().message.startswith("skip: ")
    assert tool.calls == [
        ["/bin/launchctl", "print", "gui/42"],
        ["/bin/launchctl", "bootstrap", "gui/42", str(login.path)],
        ["/bin/launchctl", "bootout", f"gui/42/{config.name}"],
    ]


def test_launchd_failed_bootstrap_removes_plist(tmp_path: Path) -> None:
    login = LaunchdLogin(settings(tmp_path), tmp_path, 42, Tool(0, 5))
    assert login.register().code == 2
    assert not login.path.exists()


def test_task_scheduler_registration(tmp_path: Path) -> None:
    config = settings(tmp_path)
    config.python.parent.mkdir()
    config.python.with_name("pythonw.exe").touch()
    tool = Tool(0, 3, 0, 3)
    login = TaskSchedulerLogin(config, tool)
    xml = login.definition()
    assert "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>" in xml
    assert "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in xml
    assert "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" in xml
    assert "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" in xml
    assert "pythonw.exe" in xml
    assert str(config.home).replace("&", "&amp;") in xml
    assert login.register().code == 0
    assert login.register().message.startswith("skip: ")
    assert login.unregister().code == 0
    assert login.unregister().message.startswith("skip: ")
    assert all(args[:3] == ["powershell.exe", "-NoProfile", "-NonInteractive"] for args in tool.calls)
    assert base64.b64decode(tool.inputs[0]).decode() == xml
    register = base64.b64decode(tool.calls[0][-1]).decode("utf-16-le")
    assert "$folder.RegisterTask($name, $xml, 2, $sid, $null, 3, $null)" in register
    assert "$task.Run($null)" in register
    unregister = base64.b64decode(tool.calls[2][-1]).decode("utf-16-le")
    assert unregister.index("$task.Enabled = $false") < unregister.index("$task.Stop(0)") < unregister.index("$folder.DeleteTask($name, 0)")


def test_task_scheduler_failure_is_not_a_skip(tmp_path: Path) -> None:
    login = TaskSchedulerLogin(settings(tmp_path), Tool(1))
    assert login.unregister().code == 2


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
