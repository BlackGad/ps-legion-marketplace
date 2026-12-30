import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import BinaryIO, TextIO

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
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    if receipt_fails:
        receipt.mkdir()
    command = ["fake-uv", "tool", "install", "legion"]
    tool, launcher = tmp_path / "tool", tmp_path / "legion.exe"
    paths = list(map(str, (tool, launcher)))
    register = {"command": ["fake-register"], "unavailable_code": 11, "skip": "service login start is unavailable", "warning": "warning", "timeout": 10}
    monkeypatch.setattr(sys, "argv", ["handover", json.dumps([[42], 10, [str(temporary)], [], command, str(log), [str(receipt), "test source"], 0, "1.2.3", register, paths, None])])

    rmtree = shutil.rmtree

    def remove(path: Path) -> None:
        if path == temporary:
            raise PermissionError(13, "Permission denied")
        rmtree(path)

    def wait(pid: int, _deadline: float) -> None:
        assert pid == 42
        assert log.read_text(encoding="utf-8") == "Waiting for the Legion command to exit...\n"

    def run(arguments: list[str], *, stdout: BinaryIO | int, stderr: int, **_options: object) -> subprocess.CompletedProcess[bytes]:
        if arguments == command:
            assert not isinstance(stdout, int)
            assert stderr == subprocess.STDOUT
            assert log.read_text(encoding="utf-8").splitlines()[-1] == "Installing Legion 1.2.3..."
            stdout.write(b"uv progress\n")
        elif arguments == register["command"]:
            return subprocess.CompletedProcess(arguments, 11)
        else:
            assert arguments == [str(launcher), "--version"]
        return subprocess.CompletedProcess(arguments, 0)

    monkeypatch.setattr(_handover, "_wait_for_exit", wait)
    monkeypatch.setattr(shutil, "rmtree", remove)
    monkeypatch.setattr(subprocess, "run", run)
    assert _handover.main() == int(receipt_fails)
    output = log.read_text(encoding="utf-8")
    assert "uv progress" not in output
    assert "service login start is unavailable" in output
    assert "Some temporary Legion files could not be removed (Permission denied)." in output
    last_line = output.splitlines()[-1]
    if receipt_fails:
        assert last_line.startswith("Legion could not finish updating. The new version works. Could not record the installed source:")
        assert_update_failure(tmp_path, last_line.removeprefix("Legion could not finish updating. "))
    else:
        assert last_line == "Legion updated."
        assert receipt.read_text(encoding="utf-8") == "test source"
        assert not _uv_tool.handover_failed(tmp_path)


@pytest.mark.parametrize("register_exit", [0, 2, 11, 12])
def test_handover_registers_after_uv(tmp_path: Path, register_exit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "handover.log"
    stopped = tmp_path / "stop"
    stopped.touch()
    warning = "Try legion service register later."
    skip = "skip: Legion service login start is unavailable"
    port_error = "Port 49152 is taken or blocked, so Legion is not running. Choose another port in Options."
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

    def run(arguments: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(arguments)
        if arguments == install:
            return subprocess.CompletedProcess(arguments, 0)
        assert not stopped.exists()
        assert "Legion updated." not in log.read_text(encoding="utf-8")
        return subprocess.CompletedProcess(arguments, register_exit, stdout=port_error.encode() if register_exit == 12 else b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert _handover.main() == 0
    assert commands == [install, register["command"]]
    lines = log.read_text(encoding="utf-8").splitlines()
    assert (skip in lines) is (register_exit == 11)
    assert (warning in lines) is (register_exit == 2)
    assert (port_error in lines) is (register_exit == 12)
    assert lines[-1] == "Legion updated."


@pytest.mark.parametrize(
    ("fault", "uv_output", "reason"),
    [
        ("wait", "", "Timed out waiting for the legion command to exit."),
        ("start", "", "The system cannot find the file specified."),
        ("timeout", "error: index did not respond", "Installation timed out. uv reported: index did not respond."),
        ("rollback", "", "uv tool install exited 2."),
        (
            "exit",
            (
                "Resolving...\n  × No solution found when resolving dependencies:\n"
                "  ╰─▶ Because demo==2.0 is unavailable and you require it,\n      your requirements are unsatisfiable.\n  hint: Check the index."
            ),
            "uv reported: No solution found when resolving dependencies: Because demo==2.0 is unavailable and you require it, your requirements are unsatisfiable. hint: Check the index.",
        ),
        (
            "exit",
            (
                r"""error: D:\Client Files\Jane Doe\repo\x.lock: denied, \\fileserver\Team Share\Jane Doe\x: denied, 'C:\Users\O'Brien\AppData\x': denied"""
                '\nproxy.corp.example:8080, 10.20.30.40:443, "https://fixture.invalid/private": failed to copy (os error 32), invalid header Bearer fixture-token'
            ),
            (
                """uv reported: [path hidden]: denied, [path hidden]: denied, '[path hidden]: denied proxy.corp.example:8080, 10.20.30.40:443, """
                """"[path hidden]": failed to copy (os error 32), invalid header [credential hidden]. """
                "Close open Legion sessions and any Claude, Codex or Copilot windows using Legion."
            ),
        ),
    ],
)
def test_update_failure_preserves_the_reason_in_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, uv_output: str, reason: str) -> None:
    log = tmp_path / _uv_tool.HANDOVER_LOG
    log.parent.mkdir(parents=True)
    tool, launcher = tmp_path / "tool", tmp_path / "legion.exe"
    tool.mkdir()
    launcher.touch()
    command = ["fake-uv", "tool", "install", "legion"]
    register = {"command": ["fake-register"], "unavailable_code": 11, "skip": "unavailable", "warning": "warning", "timeout": 10}
    pids = [os.getpid()] if fault == "wait" else []
    payload = [pids, 0, [], [], command, str(log), None, 0, "1.2.3", register, list(map(str, (tool, launcher))), _uv_tool.bootstrap_recovery()]
    registered = False

    def run(arguments: list[str], *, stdout: BinaryIO | int, **_options: object) -> subprocess.CompletedProcess[bytes]:
        nonlocal registered
        if arguments == register["command"]:
            registered = True
            return subprocess.CompletedProcess(arguments, 0)
        if arguments == [str(launcher), "--version"]:
            assert launcher.is_file()
            return subprocess.CompletedProcess(arguments, 0)
        assert arguments == command
        assert fault != "wait"
        assert not isinstance(stdout, int)
        if fault == "start":
            raise FileNotFoundError(2, "The system cannot find the file specified", str(tool))
        stdout.write(uv_output.encode())
        if fault == "timeout":
            raise subprocess.TimeoutExpired(arguments, 1)
        return subprocess.CompletedProcess(arguments, 2)

    rename = Path.rename

    def rename_saved(path: Path, destination: Path) -> Path:
        if destination == tool:
            raise PermissionError(13, "Permission denied", str(path))
        return rename(path, destination)

    if fault == "rollback":
        monkeypatch.setattr(Path, "rename", rename_saved)
    monkeypatch.setattr(sys, "argv", ["handover", json.dumps(payload)])
    monkeypatch.setattr(subprocess, "run", run)
    assert _handover.main() == (2 if fault == "exit" else 1)
    assert registered is (fault != "rollback")
    assert _handover.has_saved_files(tool, launcher) is (fault == "rollback")
    state = "The previous version still works."
    if fault == "rollback":
        state, reason = "Legion's command starts, but the previous version could not be restored.", f"{reason} {CLOSE_FILES}"
    assert_update_failure(tmp_path, f"{state} {reason} Run `legion update` again.")
    log_text = log.read_text(encoding="utf-8")
    for private in ("Client Files", "Jane Doe", "fileserver", "O'Brien", "fixture.invalid", "fixture-token", str(tool)):
        assert private not in log_text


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
@pytest.mark.parametrize(
    "state",
    [
        "failed",
        "install",
        "broken",
        "update launcher",
        "install launcher",
        "first update",
        "first install",
        "child",
        pytest.param("held", marks=pytest.mark.skipif(not WINDOWS, reason="Windows file sharing")),
    ],
)
def test_handover_keeps_the_working_installation(tmp_path: Path, state: str) -> None:
    first = state.startswith("first")
    updating = "install" not in state
    launcher_fails = first or state.endswith("launcher")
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
    if first:
        launcher.unlink()
        shutil.rmtree(tool)
    new_launcher = tmp_path / "new" / launcher.name
    new_launcher.parent.mkdir()
    if WINDOWS:
        replacement_script = tmp_path / "replacement.py"
        replacement_script.write_text("raise SystemExit(1)\n" if launcher_fails else "print('0.55.1')\n", encoding="utf-8")
        windows_executable(new_launcher, [sys.executable, str(replacement_script)])
    else:
        new_launcher.write_text("#!/bin/sh\nexit 1\n" if launcher_fails else "#!/bin/sh\nprintf '%s\\n' 0.55.1\n", encoding="utf-8")
        new_launcher.chmod(0o755)

    release, done = tmp_path / "release-child", tmp_path / "child-done"
    child = """
import sys
import time
from pathlib import Path
release, done = map(Path, sys.argv[1:])
deadline = time.monotonic() + 20
while not release.exists() and time.monotonic() < deadline:
    time.sleep(0.05)
done.touch()
"""
    replace = [
        sys.executable,
        "-c",
        f"""
import sys
import subprocess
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
if {state == "child"}:
    subprocess.Popen([sys.executable, '-c', {child!r}, {str(release)!r}, {str(done)!r}], stdin=subprocess.DEVNULL)
raise SystemExit({0 if launcher_fails or state == "child" else 2})
""",
    ]
    register = [
        sys.executable,
        "-c",
        f"""
from pathlib import Path
import subprocess
assert not Path({str(stop)!r}).exists()
assert subprocess.check_output([{str(launcher)!r}, '--version'], text=True).strip() == {"0.55.1" if state == "child" else "0.55.0"!r}
Path({str(service)!r}).touch()
""",
    ]
    recovery = _uv_tool.bootstrap_recovery(updating=updating)
    registration = {"command": register, "unavailable_code": 11, "skip": "unavailable", "warning": "Try legion service register later.", "timeout": 10}
    payload = [[], 10, [str(stop)], [], replace, str(log), None, 0, "0.55.1" if updating else None, registration, [str(tool), str(launcher)], recovery]
    script_path = Path(_handover.__file__)
    command = [sys.executable, "-I", str(script_path), json.dumps(payload)]
    try:
        with version.open("rb") if state == "held" else open(os.devnull, "rb"):
            result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)
        if state == "child":
            assert not done.exists()
    finally:
        if state == "child":
            release.touch()
            eventually(done.exists, "uv child to close the inherited output")

    assert not stop.exists()
    assert installer.exists() is (state != "held")
    output = log.read_text(encoding="utf-8")
    if state == "child":
        assert result.returncode == 0, result.stderr
        assert launcher.read_bytes() == new_launcher.read_bytes()
        assert not _handover.has_saved_files(tool, launcher)
        assert service.exists()
        assert output.splitlines()[-1] == "Legion updated."
        return
    if launcher_fails:
        assert result.returncode == 1, result.stderr
        prefix = "Legion could not finish updating." if updating else "Legion could not finish installing."
        working = "Legion's command does not work now." if first else "The previous version still works."
        verb = "update" if updating else "install"
        next_step = recovery if first else f"Run `legion {verb}` again."
        assert output.splitlines()[-1] == f"{prefix} {working} The new Legion version does not start. {next_step}"
        assert service.exists() is not first
        if first:
            assert not launcher.exists()
            assert not tool.exists()
        else:
            assert launcher.read_bytes() == old_launcher
            assert version.read_text(encoding="ascii") == "0.55.0"
        assert not _handover.has_saved_files(tool, launcher)
        return
    assert result.returncode == (1 if state == "held" else 2), result.stderr
    assert launcher.read_bytes() == old_launcher
    assert service.exists() is (state != "broken")
    assert version.read_text(encoding="ascii") == "0.55.0"
    assert not list(tmp_path.rglob(_handover.SAVED_TOOL_FOLDER))
    if state == "held":
        assert_update_failure(tmp_path, f"The previous version still works. Could not move Legion's files. {CLOSE_FILES} Run `legion update` again.")
    assert (recovery in output) is (state == "broken")
    assert ("Run `legion update` again." in output) is (state in ("failed", "held"))
    assert ("Run `legion install` again." in output) is (state == "install")
    assert "service register" not in output
    if state in ("failed", "broken"):
        outcome = "The previous version still works." if state == "failed" else "Legion's command does not work now."
        next_step = "Run `legion update` again." if state == "failed" else recovery
        reason = "uv reported: failed to remove directory `[path hidden]`: Access is denied. (os error 5)."
        assert_update_failure(tmp_path, f"{outcome} {reason} {CLOSE_FILES} {next_step}")
        for private in ("fixture-owner", "fixture-user", "fixture-password", "fixture-key"):
            assert private not in output


CLOSE_FILES = "Close open Legion sessions and any Claude, Codex or Copilot windows using Legion."


def assert_update_failure(home: Path, detail: str) -> None:
    message = f"Legion could not finish updating. {detail}"
    lines = (home / _uv_tool.HANDOVER_LOG).read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line.startswith(_handover.UPDATE_FAILURE_PREFIX)] == [message]
    assert lines[-1] == message
    [issue] = [issue for issue in status(Stores(home), read_service).issues if issue.code == "version.handover_failed"]
    assert issue.message == message
    assert issue.fix is not None
    assert issue.fix.command
    assert issue.fix.command.endswith(" install")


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
