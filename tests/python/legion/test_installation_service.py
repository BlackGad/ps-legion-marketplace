import os
import re
import shutil
import subprocess
import sys
import sysconfig
import venv
from collections.abc import Sequence
from pathlib import Path

import pytest
from cli_runner import run, terminal
from fake_cli import write_shim
from ssh_fake import windows_executable

from legion.core._run import RunResult, run_command
from legion.core import _service_contract
from legion.services.installation import _constraints, _installed_host, _uv_tool
from legion.host._service_folder import ServiceFolder


class InstalledTool:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.home = root / "home with spaces"
        self.home.mkdir()
        self.plugin = root / "plugin"
        self.plugin.mkdir()
        (self.plugin / "plugin.json").write_text('{"name": "legion", "version": "1.2.3"}', encoding="utf-8")
        self.tools = root / "tools"
        self.tools.mkdir()
        self.launcher = root / "bin" / ("legion.exe" if sys.platform == "win32" else "legion")
        self.python = self.tools / "legion" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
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
        (self.python.parent.parent / "uv-receipt.toml").touch()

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
                    if any(path.is_dir() and not re.fullmatch(r"[a-zA-Z0-9]+(?:[._-]+[a-zA-Z0-9]+)*", path.name) for path in self.tools.iterdir()):
                        code = 2
                    elif self.version:
                        output = f"legion v{self.version}"
                case ["tool", "dir"]:
                    output = str(self.tools)
                case ["tool", "dir", "--bin"]:
                    output = str(self.root / "bin")
                case ["export", *_]:
                    assert "host" in args
                case ["tool", "install", spec, *_]:
                    assert spec.endswith("[mcp,host]")
                    self.events.append("install")
                    if self.fail == "install" or self.launcher.exists():
                        code = 2
                    else:
                        self.seed(version="1.2.3")
                        self.broken = False
                        self.ready = False
                        if self.fail != "launcher":
                            script = self.root / "installed_version.py"
                            script.write_text("print('legion 1.2.3')\n", encoding="utf-8")
                            self.launcher.parent.mkdir(exist_ok=True)
                            if sys.platform == "win32":
                                windows_executable(self.launcher, [sys.executable, str(script)])
                            else:
                                write_shim(self.launcher.parent, "legion", script)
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
@pytest.mark.parametrize("action", ["install", "update", "replace", "uninstall", "repair missing legion"])
def test_tool_without_service_libraries(tool: InstalledTool, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    environment = tool.python.parent.parent
    venv.EnvBuilder().create(environment)
    (environment / "uv-receipt.toml").touch()
    site = Path(sysconfig.get_path("purelib", vars={"base": str(environment)}))
    source = Path(_installed_host.__file__).resolve().parents[3]
    if action != "repair missing legion":
        (site / "legion.pth").write_text(f"{source}\n", encoding="utf-8")
    if action not in ("uninstall", "repair missing legion"):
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


@pytest.mark.integration
def test_update_protects_a_running_service_when_its_package_is_missing(tool: InstalledTool) -> None:
    tool.seed(host=False)
    service = ServiceFolder(tool.home)
    service.prepare()
    with service.acquire(), pytest.raises(_uv_tool.UvToolError, match="Sign out or restart the computer"):
        _uv_tool.install(tool.plugin, tool.home, updating=True, progress=lambda _line: None)
    assert tool.events == []


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell bootstrap and uv layout")
@pytest.mark.parametrize("updating", [False, True])
@pytest.mark.parametrize("previous", [False, True])
def test_bootstrap_recovers_a_missing_or_damaged_launcher(tmp_path: Path, pwsh_path: Path, monkeypatch: pytest.MonkeyPatch, updating: bool, previous: bool) -> None:
    repo = Path(__file__).resolve().parents[3]
    home = Path(os.environ["HOME"])
    tool = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    bin_dir = Path(os.environ["UV_TOOL_BIN_DIR"])
    launcher = bin_dir / "legion.exe"
    python = tool / "Scripts/python.exe"
    venv.EnvBuilder().create(tool)
    (tool / "uv-receipt.toml").touch()
    shutil.rmtree(tool / "Lib")

    version_script = tmp_path / "version.py"
    version_script.write_text(f"import subprocess\nraise SystemExit(subprocess.call([{str(python)!r}, '-I', '-c', 'from legion import VERSION; print(VERSION)']))\n", encoding="utf-8")
    windows_executable(launcher, [sys.executable, str(version_script)])
    saved_launcher = tmp_path / "launcher.exe"
    shutil.copyfile(launcher, saved_launcher)
    broken = subprocess.run([str(launcher), "--version"], capture_output=True, text=True, check=False, timeout=120)
    assert broken.returncode
    assert "No module named 'legion'" in broken.stderr
    if not previous:
        launcher.unlink()
        shutil.rmtree(tool)

    uv_script = tmp_path / "uv.py"
    output_file = tmp_path / "install-progress.txt"
    uv_script.write_text(
        f"""\
import os, shutil, sys, venv
from pathlib import Path

args = sys.argv[1:]
tool, launcher = Path({str(tool)!r}), Path({str(launcher)!r})
if args[:1] == ['run']:
    from legion.cli import main
    from legion.services.installation import _uv_tool
    # Check the installed interpreter, with login start still fenced in the child.
    _uv_tool.login_fenced = lambda: False
    # The other repair checks pass: the version probe is what calls for replacement.
    _uv_tool.InstalledHost.descriptors_damaged = lambda self: False
    _uv_tool.InstalledHost.check = lambda self: 0
    main(args[args.index('legion') + 1:])
elif args[:2] == ['tool', 'install']:
    if os.environ.get('FIXTURE_UV_INSTALL_FAILURE'):
        sys.path.insert(0, {str(Path(__file__).parent)!r})
        from waiting import eventually
        print('Preparing uv tool command...', file=sys.stderr, flush=True)
        eventually(lambda: b'Preparing uv tool command...' in Path({str(output_file)!r}).read_bytes(), 'install to show uv progress before uv exits', timeout=10)
        print('warning: the tool folder is not on your PATH', file=sys.stderr)
        print('error: Could not resolve demo at https://fixture.invalid/private', file=sys.stderr)
        raise SystemExit(1)
    print('Resolving fixture dependencies...', file=sys.stderr)
    venv.EnvBuilder().create(tool)
    package = tool / 'Lib/site-packages/legion'
    package.mkdir()
    (package / '__init__.py').write_text('VERSION = "repaired"', encoding='ascii')
    (package / 'host.py').write_text('raise SystemExit(11)', encoding='ascii')
    shutil.copyfile({str(saved_launcher)!r}, launcher)
elif args == ['tool', 'dir']:
    print(tool.parent)
elif args == ['tool', 'dir', '--bin']:
    print(launcher.parent)
elif args == ['tool', 'list']:
    if tool.is_dir():
        print('legion v{_uv_tool.plugin_version(repo / "plugins/legion")}')
elif args == ['tool', 'update-shell']:
    pass
else:
    assert args == ['--version'] or args[:2] == ['python', 'find'] or args[0] == 'export', args
""",
        encoding="utf-8",
    )
    windows_executable(bin_dir / "uv.exe", [sys.executable, str(uv_script)])
    monkeypatch.setenv("PATH", os.pathsep.join((str(bin_dir), str(Path(os.environ["SYSTEMROOT"]) / "System32"))))
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    bootstrap = tmp_path / "bootstrap.ps1"
    line = _uv_tool.bootstrap_recovery(updating=updating).split("`")[1]
    bootstrap.write_text(
        "param($Installer, $HomeRoot)\n"
        "Set-Variable HOME $HomeRoot -Force\n"
        "function Get-FixtureInstaller($Url) {\n"
        "  if ($Url -notlike 'https://raw.githubusercontent.com/*/install.ps1') { throw 'unexpected download' }\n"
        "  '& $Installer @args'\n"
        "}\n"
        "Set-Alias irm Get-FixtureInstaller -Force\n"
        f"{line}\n"
        "exit $LASTEXITCODE\n",
        encoding="utf-8",
    )
    command = [str(pwsh_path), "-NoProfile", "-NonInteractive", "-File", str(bootstrap), str(repo / "install.ps1"), str(home)]
    first_install = not updating and not previous
    log = home / _uv_tool.HANDOVER_LOG
    if first_install:
        assert not (home / ".legion").exists()
        with monkeypatch.context() as failure, output_file.open("wb") as stderr:
            failure.setenv("FIXTURE_UV_INSTALL_FAILURE", "1")
            failed = subprocess.run(command, input="y\n", stdout=subprocess.PIPE, stderr=stderr, text=True, encoding="utf-8", check=False, timeout=60)
        progress = output_file.read_text(encoding="utf-8")
        assert failed.returncode == 1, failed.stdout + progress
        assert "Preparing uv tool command..." in progress
        reason = "uv reported: Could not resolve demo at [path hidden]."
        failure_line = log.read_text(encoding="utf-8").splitlines()[-1]
        assert reason in failure_line
        assert "is not on your PATH" not in progress
        assert "https://fixture.invalid/private" not in progress
        assert not launcher.exists()

    result = subprocess.run(command, input="y\n", capture_output=True, text=True, encoding="utf-8", check=False, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("Legion updated." if updating else "legion command") in result.stdout
    assert ("Resolving fixture dependencies..." in result.stderr) == (not updating)
    repaired = subprocess.run([str(launcher), "--version"], capture_output=True, text=True, check=True, timeout=120)
    assert repaired.stdout.strip() == "repaired"
    if first_install:
        assert "Install completed." in result.stdout
        retry_output = (result.stdout + result.stderr).lower()
        assert "already installed" not in retry_output
        assert "already set up" not in retry_output
        assert "damaged" not in retry_output
        assert log.read_text(encoding="utf-8").splitlines()[-1] == _uv_tool._handover.INSTALL_COMPLETE
        assert not _uv_tool.handover_failed(home)
        monkeypatch.chdir(tmp_path)
        with terminal(monkeypatch, "\x1b\x1b\x1b[A\r", columns=150, rows=24) as screen:
            assert run(["--home", str(home)]) == 0
        output = screen.getvalue()
        assert "No sessions yet." in output
        assert "your yes" not in output.lower()
        assert "damaged" not in output.lower()
        assert "Legion could not finish installing" not in output


@pytest.mark.parametrize("failure", ["stop", "install", "register"])
def test_install_service_failure(tool: InstalledTool, failure: str) -> None:
    tool.seed()
    tool.fail = failure
    if failure == "install":
        script = tool.root / "version.py"
        script.write_text("print('legion 1.0.0')\n", encoding="utf-8")
        bin_dir = tool.root / "bin"
        bin_dir.mkdir()
        if sys.platform == "win32":
            windows_executable(bin_dir / "legion.exe", [sys.executable, str(script)])
        else:
            write_shim(bin_dir, "legion", script)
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


@pytest.mark.parametrize("truncated", [False, True])
def test_bootstrap_update_replaces_an_unusable_launcher_at_the_current_version(tool: InstalledTool, monkeypatch: pytest.MonkeyPatch, truncated: bool) -> None:
    tool.seed(version="1.2.3")
    if truncated:
        tool.launcher.parent.mkdir()
        tool.launcher.write_bytes(b"truncated launcher")
    monkeypatch.setenv("LEGION_BOOTSTRAP_POWERSHELL" if sys.platform == "win32" else "LEGION_BOOTSTRAP_PATH", "1")
    result = _uv_tool.install(tool.plugin, tool.home, updating=True, progress=lambda _line: None)
    assert result.state in ("installed", "not on PATH")
    assert tool.events == ["stop", "install", "register"]


def test_update_repairs_a_host_that_cannot_import_a_dependency(tool: InstalledTool) -> None:
    tool.seed()
    tool.broken = True
    _uv_tool.install(tool.plugin, tool.home, updating=True, progress=lambda _line: None)
    assert tool.events == ["install", "register"]


@pytest.mark.parametrize("updating", [False, True])
@pytest.mark.parametrize("previous", [False, True])
def test_replacement_rolls_back_when_the_new_version_does_not_start(tool: InstalledTool, updating: bool, previous: bool) -> None:
    old_tool = tool.python.parent.parent
    if previous:
        tool.seed()
        script = tool.root / "previous.py"
        script.write_text("print('legion 1.0.0')\n", encoding="utf-8")
        tool.launcher.parent.mkdir()
        if sys.platform == "win32":
            windows_executable(tool.launcher, [sys.executable, str(script)])
        else:
            write_shim(tool.launcher.parent, "legion", script)
        (old_tool / "previous-version").touch()
    tool.fail = "launcher"

    with pytest.raises(_uv_tool.UvToolError, match="The new Legion version does not start") as failed:
        _uv_tool.install(tool.plugin, tool.home, updating=updating, progress=lambda _line: None)

    if previous:
        assert (old_tool / "previous-version").is_file()
        assert subprocess.check_output([str(tool.launcher), "--version"], text=True, timeout=120).strip() == "legion 1.0.0"
        assert f"Run `legion {'update' if updating else 'install'}` again." in str(failed.value)
    else:
        assert not old_tool.exists()
        assert not tool.launcher.exists()
        assert _uv_tool.bootstrap_recovery(updating=updating) in str(failed.value)
    assert not _uv_tool._handover.has_saved_files(old_tool, tool.launcher)


def test_uv_can_list_tools_while_legion_is_saved(tool: InstalledTool) -> None:
    tool.seed()

    def install() -> int:
        assert not tool.python.exists()
        assert tool.run("uv", ["tool", "list"]).exit_code == 0
        return 2

    assert _uv_tool._handover.replace_tool(tool.tools / "legion", tool.launcher, install) == 2
    assert tool.python.exists()


@pytest.mark.parametrize("updating", [False, True])
def test_only_an_update_can_replace_a_launcher_without_its_tool(tool: InstalledTool, updating: bool) -> None:
    tool.launcher.parent.mkdir()
    if updating:
        tool.launcher.write_bytes(b"original launcher")
        _uv_tool.install(tool.plugin, tool.home, updating=True, progress=lambda _line: None)
        assert tool.events == ["install", "register"]
    else:
        called = tool.root / "foreign-launcher-ran"
        script = tool.root / "foreign.py"
        script.write_text(f"from pathlib import Path\nPath({str(called)!r}).touch()\n", encoding="utf-8")
        if sys.platform == "win32":
            windows_executable(tool.launcher, [sys.executable, str(script)])
        else:
            write_shim(tool.launcher.parent, "legion", script)
        original = tool.launcher.read_bytes()
        with pytest.raises(_uv_tool.UvToolError, match="uv tool install exited") as failed:
            _uv_tool.install(tool.plugin, tool.home, progress=lambda _line: None)
        assert tool.launcher.read_bytes() == original
        assert not called.exists()
        assert failed.value.recovery
        assert "-Update" not in failed.value.recovery
        assert "--update" not in failed.value.recovery
