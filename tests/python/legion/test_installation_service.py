import shutil
import sys
import sysconfig
import venv
from collections.abc import Sequence
from pathlib import Path

import pytest

from legion.core._run import RunResult, run_command
from legion.core import _service_contract
from legion.services.installation import _constraints, _installed_host, _uv_tool


class InstalledTool:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.home = root / "home with spaces"
        self.home.mkdir()
        self.plugin = root / "plugin"
        self.plugin.mkdir()
        (self.plugin / "plugin.json").write_text('{"name": "legion", "version": "1.2.3"}', encoding="utf-8")
        self.python = root / "legion" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        self.events: list[str] = []
        self.version = ""
        self.has_host = False
        self.bare_python = False
        self.ready = False
        self.available = True
        self.broken = False
        self.fail = ""
        monkeypatch.setattr(_uv_tool, "login_fenced", lambda: False)
        monkeypatch.setattr(_uv_tool, "find_uv", lambda: "uv")
        monkeypatch.setattr(_uv_tool, "run_command", self.run)
        monkeypatch.setattr(_constraints, "run_command", self.run)
        # The fixture only resolves a fake uv tool directory and uses a dummy interpreter file.
        monkeypatch.setattr(_installed_host, "run_command", self.run)

    def seed(self, *, host: bool = True, version: str = "1.0.0") -> None:
        self.version = version
        self.has_host = self.ready = host
        self.bare_python = False
        self.python.parent.mkdir(parents=True, exist_ok=True)
        self.python.touch()

    def run(self, command: str, args: Sequence[str], **_options: object) -> RunResult:
        output = ""
        code = 0
        if command == str(self.python):
            if self.bare_python:
                return run_command(command, args)
            code = self.run_host(args)
        else:
            assert command == "uv"
            match list(args):
                case ["tool", "list"]:
                    output = f"legion v{self.version}" if self.version else ""
                case ["tool", "dir"]:
                    output = str(self.root)
                case ["tool", "dir", "--bin"]:
                    output = str(self.root / "bin")
                case ["export", *_]:
                    assert "host" in args
                case ["tool", "install", spec, *_]:
                    assert spec.endswith("[mcp,host]")
                    self.events.append("install")
                    if self.fail == "install":
                        code = 2
                    else:
                        self.seed(version="1.2.3")
                        self.ready = False
                case ["tool", "uninstall", "legion"]:
                    self.events.append("uninstall")
                case _:
                    pytest.fail(f"Unexpected uv arguments {args}")
        return RunResult(exit_code=code, output=output, error="", timed_out=False)

    def run_host(self, args: Sequence[str]) -> int:
        if list(args[:4]) == ["-I", "-B", "-c", _installed_host.DESCRIPTOR_PROBE]:
            return 0
        if "-c" in args:
            assert not self.has_host or self.broken
            return 0 if self.has_host else 3
        assert args[:4] == ["-I", "-B", "-m", "legion.host"]
        assert args[5:] == ["--home", str(self.home)]
        verb = args[4]
        if not self.has_host or self.broken:
            return 1
        if verb == "check":
            if not self.available:
                return _service_contract.CHECK_UNAVAILABLE
            return _service_contract.CHECK_CURRENT if self.ready else _service_contract.CHECK_REGISTER
        self.events.append(verb)
        if not self.available and verb == "register":
            return _service_contract.CHECK_UNAVAILABLE
        if self.fail == verb or not self.available:
            return _service_contract.COMMAND_FAILED
        if verb == "register":
            self.ready = True
        return 0


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> InstalledTool:
    return InstalledTool(tmp_path, monkeypatch)


@pytest.mark.parametrize("previous", ["none", "legacy", "running"])
def test_install_service(tool: InstalledTool, previous: str) -> None:
    expected = ["install", "register"]
    if previous != "none":
        tool.seed(host=previous == "running")
    if previous == "running":
        expected.insert(0, "stop")
    _uv_tool.install(tool.plugin, tool.home, updating=previous != "none", progress=lambda _line: None)
    assert tool.events == expected


@pytest.mark.integration
@pytest.mark.parametrize("action", ["install", "update", "replace", "uninstall"])
def test_tool_without_service_libraries(tool: InstalledTool, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    environment = tool.python.parent.parent
    venv.EnvBuilder().create(environment)
    site = Path(sysconfig.get_path("purelib", vars={"base": str(environment)}))
    source = Path(_installed_host.__file__).resolve().parents[3]
    (site / "legion.pth").write_text(f"{source}\n", encoding="utf-8")
    if action != "uninstall":
        # The base install carries ps.di but lacks ps.service. Removal also covers a missing ps namespace.
        shutil.copytree(Path(sysconfig.get_path("purelib")) / "ps/di", site / "ps/di")
    tool.bare_python = True
    tool.version = "1.2.3" if action in ("install", "update") else "1.0.0"
    monkeypatch.setattr(_uv_tool, "reachable", lambda: True)

    if action == "uninstall":
        if sys.platform == "win32":
            monkeypatch.setattr(_uv_tool._handover, "start", lambda *_args, **_options: tool.events.append("uninstall"))
        _uv_tool.uninstall(tool.home)
        assert tool.events == ["uninstall"]
    else:
        _uv_tool.install(tool.plugin, tool.home, updating=action != "install", progress=lambda _line: None)
        assert tool.events == ["install", "register"]


@pytest.mark.parametrize("failure", ["stop", "install", "register"])
def test_install_service_failure(tool: InstalledTool, failure: str) -> None:
    tool.seed()
    tool.fail = failure
    lines: list[str] = []
    if failure == "register":
        _uv_tool.install(tool.plugin, tool.home, updating=True, progress=lines.append)
        assert any(f"legion --home '{tool.home}' service register" in line for line in lines)
    else:
        with pytest.raises(_uv_tool.UvToolError, match="could not confirm" if failure == "stop" else "uv tool install exited"):
            _uv_tool.install(tool.plugin, tool.home, updating=True, progress=lines.append)
    assert tool.events == (["stop"] if failure == "stop" else ["stop", "install", "register"])


def test_install_skips_registration_when_the_new_host_reports_no_login_session(tool: InstalledTool, monkeypatch: pytest.MonkeyPatch) -> None:
    tool.available = False
    monkeypatch.setattr(_uv_tool, "reachable", lambda: True)
    lines: list[str] = []
    assert _uv_tool.install(tool.plugin, tool.home, progress=lines.append).state == "installed"
    assert _uv_tool.install(tool.plugin, tool.home, progress=lines.append).state == "already done"
    assert tool.events == ["install", "register"]
    assert lines.count(_service_contract.SKIP_LOGIN_START) == 2
    assert all("service register" not in line for line in lines)


@pytest.mark.parametrize("fail", [False, True])
def test_uninstall_confirms_service_removal_first(tool: InstalledTool, monkeypatch: pytest.MonkeyPatch, fail: bool) -> None:
    tool.seed()
    if sys.platform == "win32":
        monkeypatch.setattr(_uv_tool._handover, "start", lambda *_args, **_options: tool.events.append("uninstall"))
    if fail:
        tool.fail = "unregister"
        with pytest.raises(_uv_tool.UvToolError, match="could not confirm"):
            _uv_tool.uninstall(tool.home)
    else:
        _uv_tool.uninstall(tool.home)
    assert tool.events == (["unregister"] if fail else ["unregister", "uninstall"])


def test_uninstall_preview_leaves_the_service_in_place(tool: InstalledTool) -> None:
    tool.seed()
    preview = _uv_tool.uninstall(tool.home, dry_run=True)
    assert preview is not None
    assert any("remove it from login start" in line for line in preview.lines)
    assert tool.events == []


@pytest.mark.parametrize("missing_uv", [False, True])
def test_unconfirmed_service_removal_keeps_data(tool: InstalledTool, monkeypatch: pytest.MonkeyPatch, missing_uv: bool) -> None:
    tool.seed()
    data = tool.home / ".legion"
    (data / "service").mkdir(parents=True)
    if missing_uv:
        monkeypatch.setattr(_uv_tool, "find_uv", lambda: None)
    else:
        tool.broken = True
    with pytest.raises(_uv_tool.UvToolError, match="Restore uv" if missing_uv else "could not confirm"):
        _uv_tool.uninstall(tool.home, purge=[data])
    assert data.is_dir()
    assert not (data / "run/stop").exists()


@pytest.mark.parametrize("updating", [False, True])
@pytest.mark.parametrize("available", [False, True])
def test_repeat_service_setup(tool: InstalledTool, monkeypatch: pytest.MonkeyPatch, updating: bool, available: bool) -> None:
    tool.seed(version="1.2.3")
    tool.ready = False
    tool.available = available
    monkeypatch.setattr(_uv_tool, "reachable", lambda: True)
    lines: list[str] = []
    first = _uv_tool.install(tool.plugin, tool.home, updating=updating, progress=lines.append)
    repeat = _uv_tool.install(tool.plugin, tool.home, updating=updating, progress=lines.append)
    assert first.state == ("service setup finished" if available else "already done")
    assert repeat.state == "already done"
    assert tool.events == (["register"] if available else [])
    if not available:
        assert len(lines) == 2
        assert lines == [_service_contract.SKIP_LOGIN_START, _service_contract.SKIP_LOGIN_START]
