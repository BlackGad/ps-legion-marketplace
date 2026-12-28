import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO
from unittest.mock import MagicMock

import pytest
from app_fakes import make_link
from legion.host._host_client import read_service
from legion.services.installation import _handover, _uv_tool
from legion.services.status import status
from legion.services.stores import Stores
from ssh_fake import windows_executable
from waiting import eventually

WINDOWS = sys.platform == "win32"


@pytest.mark.skipif(not WINDOWS, reason="Windows locked files")
def test_purge_retries_after_a_locked_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "locked"
    file.touch()
    pauses: list[int] = []
    unlink = Path.unlink

    def unlink_after_pause(path: Path, missing_ok: bool = False) -> None:
        if path == file and not pauses:
            raise PermissionError("file is locked")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_after_pause)
    monkeypatch.setattr(_handover.time, "sleep", pauses.append)
    _handover.purge_folder(file)
    assert pauses == [1]
    assert not file.exists()


@pytest.mark.parametrize("root_link", [False, True])
def test_cleanup_only_purge_spares_link_targets(tmp_path: Path, root_link: bool) -> None:
    legion = tmp_path / ".legion %PATH%"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("owner", encoding="utf-8")
    make_link(legion if root_link else legion / "configuration/link", outside)
    _handover.purge_folder(legion)
    assert not os.path.lexists(legion)
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "owner"


def test_start_runs_base_python_detached_and_prepares_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(_handover.subprocess, "Popen", lambda command, **options: started.append((command, options)))
    log = tmp_path / ".legion/temp/uv-tool.log"
    stop = tmp_path / "stop"
    _handover.start(["uv", "tool", "uninstall", "legion"], [stop], purge=[tmp_path / ".legion"], log=log)
    ((command, options),) = started
    assert command[:3] == [getattr(sys, "_base_executable", sys.executable), "-I", "-c"]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    assert json.loads(command[4]) == [
        [os.getpid()],
        _handover.UV_WAIT_SECONDS,
        [str(stop)],
        [str(tmp_path / ".legion")],
        ["uv", "tool", "uninstall", "legion"],
        str(log),
        None,
        flags,
        None,
        None,
        None,
        None,
    ]
    assert options["stdin"] == options["stdout"] == options["stderr"] == subprocess.DEVNULL
    assert log.is_file()
    assert ("creationflags" in options) if WINDOWS else options["start_new_session"] is True


def test_cleanup_only_purge_starts_when_it_cannot_create_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / ".legion"
    folder.mkdir()
    (folder / "temp").touch()
    started: list[list[str]] = []
    monkeypatch.setattr(_handover.subprocess, "Popen", lambda command, **_options: started.append(command))

    _handover.start([], [], purge=[folder], log=folder / "temp/uv-tool.log")

    (command,) = started
    assert json.loads(command[4])[3:7] == [[str(folder)], [], None, None]


@pytest.mark.parametrize(("exit_code", "purge"), [(0, False), (2, False), (0, True), (2, True), (None, True), ("missing", True)])
def test_handover_result_controls_purge(tmp_path: Path, exit_code: int | str | None, purge: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    purge_root = tmp_path / ".legion"
    log = tmp_path / _uv_tool.HANDOVER_LOG
    log.parent.mkdir(parents=True)
    stop = tmp_path / "stop"
    stop.touch()
    command = ["fake-uv", "tool", "uninstall" if purge else "install", "legion"]

    def run(arguments: list[str], *, stdout: TextIO, stderr: TextIO, **_options: object) -> subprocess.CompletedProcess[bytes]:
        assert arguments == command
        assert stdout is stderr
        if exit_code == "missing":
            raise FileNotFoundError("uv is missing")
        assert isinstance(exit_code, int)
        print("uv output", file=stdout)
        print("uv error", file=stderr)
        return subprocess.CompletedProcess(arguments, exit_code)

    pids = [os.getpid()] if exit_code is None else []
    monkeypatch.setattr(sys, "argv", ["handover", json.dumps([pids, 0, [str(stop)], [str(purge_root)] if purge else [], command, str(log), None, 0, None, None, None, None])])
    monkeypatch.setattr(subprocess, "run", run)
    assert _handover.main() == (exit_code if isinstance(exit_code, int) else 1)
    assert not stop.exists()
    assert purge_root.exists() is (not purge or exit_code != 0)
    monkeypatch.setattr(shutil, "which", lambda *_args, **_kwargs: None)
    issues = status(Stores(tmp_path), read_service).issues
    if exit_code == 0:
        assert issues == []
    else:
        [issue] = issues
        assert issue.fix is not None
        if purge:
            assert issue.code == "version.removal_failed"
            assert issue.message == "Legion could not finish uninstalling."
            assert issue.fix.command is None
        else:
            assert issue.code == "version.handover_failed"
            assert issue.message == "Legion could not finish updating."
            assert issue.fix.command is not None
            assert issue.fix.command.endswith(" install")
    if purge_root.exists():
        output = log.read_text(encoding="utf-8")
        if exit_code is None:
            assert "Timed out waiting for the legion command to exit" in output
        elif exit_code == "missing":
            assert "legion removal failed: uv is missing" in output
        else:
            assert "uv output" in output
            assert "uv error" in output
            assert f"exited {exit_code}" in output
        prefix = _handover.REMOVAL_FAILURE_PREFIX if purge else _handover.FAILURE_PREFIX
        assert (prefix in output) is (exit_code != 0)


@pytest.mark.parametrize("receipt_fails", [False, True])
def test_update_handover_reports_completion_after_recording_the_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, receipt_fails: bool) -> None:
    log = tmp_path / _uv_tool.HANDOVER_LOG
    log.parent.mkdir(parents=True)
    receipt = tmp_path / "source"
    if receipt_fails:
        receipt.mkdir()
    command = ["fake-uv", "tool", "install", "legion"]
    monkeypatch.setattr(sys, "argv", ["handover", json.dumps([[42], 10, [], [], command, str(log), [str(receipt), "test source"], 0, "1.2.3", None, None, None])])

    def wait(pid: int, _deadline: float) -> None:
        assert pid == 42
        assert log.read_text(encoding="utf-8") == "Waiting for the Legion command to exit...\n"

    def start(arguments: list[str], **options: object) -> MagicMock:
        assert arguments == command
        assert options["stdout"] == subprocess.PIPE
        assert options["stderr"] == subprocess.STDOUT
        assert log.read_text(encoding="utf-8").splitlines()[-1] == "Installing Legion 1.2.3..."
        process = MagicMock()
        process.__enter__.return_value = process
        process.communicate.return_value = (b"uv progress\n", None)
        process.wait.return_value = 0
        return process

    monkeypatch.setattr(_handover, "_wait_for_exit", wait)
    monkeypatch.setattr(subprocess, "Popen", start)
    assert _handover.main() == int(receipt_fails)
    output = log.read_text(encoding="utf-8")
    assert "uv progress" not in output
    last_line = output.splitlines()[-1]
    if receipt_fails:
        assert last_line.startswith(f"{_handover.FAILURE_PREFIX} could not record the installed source")
        assert _uv_tool.handover_failed(tmp_path)
    else:
        assert last_line == "Legion updated."
        assert receipt.read_text(encoding="utf-8") == "test source"
        assert not _uv_tool.handover_failed(tmp_path)


@pytest.mark.parametrize(("install_exit", "register_exit"), [(0, 0), (0, 2), (2, 0), (2, 2), (0, 11), (2, 11)])
def test_handover_registers_after_uv_even_on_failure(tmp_path: Path, install_exit: int, register_exit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "handover.log"
    stopped = tmp_path / "stop"
    stopped.touch()
    warning = "Try legion service register later."
    skip = "skip: Legion service login start is unavailable"
    register = {
        "command": ["installed-python", "-m", "legion.host", "register"],
        "unavailable_code": 11,
        "skip": skip,
        "warning": warning,
        "timeout": 45,
    }
    install = ["uv", "tool", "install", "legion"]
    monkeypatch.setattr(sys, "argv", ["handover", json.dumps([[], 10, [str(stopped)], [], install, str(log), None, 0, "1.2.3", register, None, None])])
    commands: list[list[str]] = []

    def start(arguments: list[str], **_options: object) -> MagicMock:
        commands.append(arguments)
        process = MagicMock()
        process.__enter__.return_value = process
        process.communicate.return_value = (b"", None)
        process.wait.return_value = install_exit
        return process

    def run(arguments: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(arguments)
        assert not stopped.exists()
        assert "Legion updated." not in log.read_text(encoding="utf-8")
        return subprocess.CompletedProcess(arguments, register_exit)

    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.setattr(subprocess, "run", run)
    assert _handover.main() == install_exit
    assert commands == [install, register["command"]]
    lines = log.read_text(encoding="utf-8").splitlines()
    assert (skip in lines) is (install_exit == 0 and register_exit == 11)
    assert (warning in lines) is (install_exit == 0 and register_exit == 2)
    assert (lines[-1] == "Legion updated.") is (install_exit == 0)


@pytest.mark.integration
def test_uv_handover_waits_for_exit_before_running_uv(tmp_path: Path) -> None:
    folder = tmp_path / "constraints %PATH%"
    folder.mkdir()
    log = tmp_path / "uv.log"
    ready = tmp_path / "ready"
    result_file = tmp_path / "uv ran"
    code = """
import sys
from pathlib import Path
from legion.services.installation import _handover
log, folder, ready, result_file = map(Path, sys.argv[1:])
command = [sys.executable, "-c", "import sys; from pathlib import Path; Path(sys.argv[1]).write_text(sys.argv[2]); print('uv output')", str(result_file), "legion[mcp] & 100% !x!"]
_handover.start(command, [folder], purge=[], log=log)
ready.touch()
sys.stdin.read()
"""
    command = [sys.executable, "-c", code, str(log), str(folder), str(ready), str(result_file)]
    environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=environment) as parent:
        try:
            eventually(lambda: ready.exists() or parent.poll() is not None, "handover parent to report readiness or exit")
            if not ready.exists():
                _, errors = parent.communicate(timeout=30)
                pytest.fail(f"Handover parent did not report readiness: {errors.decode(errors='replace')}")
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                assert folder.is_dir()
                assert not result_file.exists()
                time.sleep(0.05)  # wait-ok: sample for premature handover throughout the observation window
        finally:
            if parent.poll() is None:
                parent.communicate(timeout=30)
    eventually(lambda: not folder.exists(), "handover to remove the folder")
    assert result_file.read_text(encoding="utf-8") == "legion[mcp] & 100% !x!"
    assert "uv output" in log.read_text(encoding="utf-8")
    assert _handover.FAILURE_PREFIX not in log.read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.parametrize("state", ["failed", "install", "broken", "new version does not start", pytest.param("held", marks=pytest.mark.skipif(not WINDOWS, reason="Windows file sharing"))])
def test_handover_keeps_the_old_launcher_and_service_after_a_failed_install(tmp_path: Path, state: str) -> None:
    launcher_fails = state == "new version does not start"
    tool = tmp_path / "tools/legion"
    tool.mkdir(parents=True)
    version = tool / "version"
    version.write_text("0.55.0", encoding="ascii")
    stop = tmp_path / "stop"
    stop.touch()
    log = tmp_path / _uv_tool.HANDOVER_LOG
    log.parent.mkdir(parents=True)
    service = tmp_path / "registered"
    installer = tmp_path / "uv-ran"
    script = tmp_path / "legion.py"
    script.write_text(f"from pathlib import Path\nprint(Path({str(version)!r}).read_text(encoding='ascii'))\n", encoding="utf-8")
    launcher = tmp_path / ("legion.exe" if WINDOWS else "legion")
    if state == "broken":
        script.write_text("raise SystemExit(1)\n", encoding="utf-8")
    if WINDOWS:
        windows_executable(launcher, [sys.executable, str(script)])
    else:
        launcher.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(script)])} "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    old_launcher = launcher.read_bytes()
    new_launcher = tmp_path / "new" / launcher.name
    new_launcher.parent.mkdir()
    if WINDOWS:
        replacement_script = tmp_path / "replacement.py"
        replacement_script.write_text("raise SystemExit(1)\n" if launcher_fails else "print('0.55.1')\n", encoding="utf-8")
        windows_executable(new_launcher, [sys.executable, str(replacement_script)])
    else:
        new_launcher.write_text("#!/bin/sh\nexit 1\n" if launcher_fails else "#!/bin/sh\nprintf '%s\\n' 0.55.1\n", encoding="utf-8")
        new_launcher.chmod(0o755)

    replace = [
        sys.executable,
        "-c",
        f"""
import sys
from pathlib import Path
from shutil import copy2
tool, launcher, installer, new_launcher = map(Path, {list(map(str, (tool, launcher, installer, new_launcher)))!r})
assert not tool.exists() and not launcher.exists()
tool.mkdir()
(tool / 'version').write_text('partial install', encoding='ascii')
copy2(new_launcher, launcher)
installer.touch()
if {state in ("failed", "broken")}:
    print('progress only\\n' * 20, end='')
    print('Could not fetch https://fixture-user:fixture-password@example.invalid/pkg?token=fixture-key', flush=True)
    print(r'error: failed to remove directory `C:\\Users\\fixture-owner\\uv\\legion\\Scripts`: Access is denied. (os error 5)', file=sys.stderr)
raise SystemExit({0 if launcher_fails else 2})
""",
    ]
    register = [
        sys.executable,
        "-c",
        f"""
from pathlib import Path
import subprocess
assert not Path({str(stop)!r}).exists()
assert subprocess.check_output([{str(launcher)!r}, '--version'], text=True).strip() == '0.55.0'
Path({str(service)!r}).touch()
""",
    ]
    recovery = _uv_tool.bootstrap_recovery(updating=state != "install")
    registration = {"command": register, "unavailable_code": 11, "skip": "unavailable", "warning": "Try legion service register later.", "timeout": 10}
    payload = [[], 10, [str(stop)], [], replace, str(log), None, 0, None if state == "install" else "0.55.1", registration, [str(tool), str(launcher)], recovery]
    script_path = Path(_handover.__file__)
    command = [sys.executable, "-I", str(script_path), json.dumps(payload)]
    with version.open("rb") if state == "held" else open(os.devnull, "rb"):
        result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)

    assert not stop.exists()
    assert installer.exists() is (state != "held")
    output = log.read_text(encoding="utf-8")
    if launcher_fails:
        assert result.returncode == 1, result.stderr
        assert f"{_handover.FAILURE_PREFIX} The new Legion version does not start" in output
        assert recovery in output
        assert "Legion updated." not in output
        assert not service.exists()
        assert (tool.parent / _handover.SAVED_TOOL_FOLDER / "saved/legion/version").read_text(encoding="ascii") == "0.55.0"
        assert (launcher.parent / _handover.SAVED_TOOL_FOLDER / "saved" / launcher.name).read_bytes() == old_launcher
        return
    assert result.returncode == (1 if state == "held" else 2), result.stderr
    assert launcher.read_bytes() == old_launcher
    assert service.exists() is (state != "broken")
    assert version.read_text(encoding="ascii") == "0.55.0"
    assert not list(tmp_path.rglob(_handover.SAVED_TOOL_FOLDER))
    if state == "held":
        assert "The installed files were left in place" in output
    assert (recovery in output) is (state == "broken")
    assert ("Run `legion update` again." in output) is (state in ("failed", "held"))
    assert ("Run `legion install` again." in output) is (state == "install")
    assert "service register" not in output
    if state in ("failed", "broken"):
        outcome = "The previous version is back." if state == "failed" else "Legion could not put the previous version back into working order."
        next_step = "Run `legion update` again." if state == "failed" else recovery
        reason = r"uv reported: failed to remove directory `...\Scripts`: Access is denied. (os error 5)."
        close = "A program is probably still using Legion's files. Close open Legion sessions and any Claude, Codex or Copilot windows using Legion."
        message = f"Legion could not finish updating. {outcome} {reason} {close} {next_step}"
        [issue] = [issue for issue in status(Stores(tmp_path), read_service).issues if issue.code == "version.handover_failed"]
        assert issue.message == message
        assert issue.fix is not None
        assert issue.fix.command is None
        assert message in output
        assert "Could not fetch [URL hidden]" in output
        assert output.count("progress only") < 20
        for private in ("fixture-owner", "fixture-user", "fixture-password", "fixture-key"):
            assert private not in output
            assert private not in issue.message


def test_recovery_update_keeps_the_selected_release_track() -> None:
    recovery = _uv_tool.bootstrap_recovery()
    assert "-Update" in recovery or "--update" in recovery
    assert "-Ref" not in recovery
    assert " --main" not in recovery


@pytest.mark.skipif(not WINDOWS, reason="Windows held files")
def test_rollback_retries_a_held_file_in_the_new_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = tmp_path / "tools/legion"
    tool.mkdir(parents=True)
    old = tool / "old"
    old.touch()
    launcher = tmp_path / "legion"
    launcher.touch()
    rmtree = shutil.rmtree
    pauses: list[int] = []

    def temporarily_held(path: Path) -> None:
        if path == tool and not pauses:
            raise PermissionError("new tool file is held")
        rmtree(path)

    def install() -> int:
        assert not tool.exists()
        tool.mkdir()
        (tool / "partial").touch()
        return 2

    monkeypatch.setattr(shutil, "rmtree", temporarily_held)
    monkeypatch.setattr(_handover.time, "sleep", pauses.append)
    assert _handover.replace_tool(tool, launcher, install) == 2
    assert old.is_file()
    assert not (tool / "partial").exists()
    assert pauses == [1]


def test_failed_replacement_leaves_newer_files_when_its_saved_copy_is_gone(tmp_path: Path) -> None:
    tool = tmp_path / "tools/legion"
    tool.mkdir(parents=True)
    (tool / "old-version").touch()
    launcher = tmp_path / "bin/legion"
    launcher.parent.mkdir()
    launcher.write_bytes(b"old launcher")

    def install() -> int:
        # Another update finished and cleared the saved copies while this one was still in uv.
        for parent in (tool.parent, launcher.parent):
            shutil.rmtree(parent / _handover.SAVED_TOOL_FOLDER)
        tool.mkdir()
        (tool / "new-version").touch()
        launcher.write_bytes(b"new launcher")
        return 2

    assert _handover.replace_tool(tool, launcher, install, updating=True) == 2
    assert (tool / "new-version").is_file()
    assert launcher.read_bytes() == b"new launcher"


@pytest.mark.integration
@pytest.mark.skipif(not WINDOWS, reason="Windows held files")
def test_success_retries_saved_file_cleanup_on_the_next_replacement(tmp_path: Path) -> None:
    tool = tmp_path / "tools/legion"
    tool.mkdir(parents=True)
    (tool / "version").write_text("old", encoding="ascii")
    launcher = tmp_path / "bin/legion.exe"
    launcher.parent.mkdir()
    script = tmp_path / "version.py"
    script.write_text(f"from pathlib import Path\nprint((Path({str(tool)!r}) / 'version').read_text(encoding='ascii'))\n", encoding="utf-8")
    windows_executable(launcher, [sys.executable, str(script)])
    executable = launcher.read_bytes()
    notes: list[str] = []

    def install() -> int:
        assert not tool.exists()
        tool.mkdir()
        (tool / "version").write_text("new", encoding="ascii")
        launcher.write_bytes(executable)
        return 0

    held = None

    def install_with_old_file_in_use() -> int:
        nonlocal held
        held = (tool.parent / _handover.SAVED_TOOL_FOLDER / "saved/legion/version").open("rb")
        return install()

    try:
        assert _handover.replace_tool(tool, launcher, install_with_old_file_in_use, updating=True, progress=notes.append) == 0
        assert _handover.has_saved_files(tool, launcher)
        assert notes == ["The previous Legion files are still saved. The next update will try to remove them."]
        assert subprocess.check_output([str(launcher), "--version"], text=True, timeout=10).strip() == "new"
    finally:
        if held is not None:
            held.close()

    assert _handover.replace_tool(tool, launcher, install, updating=True, progress=notes.append) == 0
    assert not list(tmp_path.rglob(_handover.SAVED_TOOL_FOLDER))
