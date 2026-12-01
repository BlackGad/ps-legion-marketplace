import json
import os
from pathlib import Path

import psutil
import pytest

from cli_runner import run
from legion.core._home import run_folder
from legion.core._lease_record import lease_path

THREAD = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
DAEMON = ["codex.exe", "app-server", "--listen", "unix://", "--managed-daemon"]
LAUNCH = "10:current-launch"


class FakeProcess:
    def __init__(self, pid: int, parent: int, name: str, command_line: list[str] | Exception, started: float) -> None:
        self.pid = pid
        self.parent = parent
        self.process_name = name
        self.command_line = command_line
        self.started = started

    def cmdline(self) -> list[str]:
        if isinstance(self.command_line, Exception):
            raise self.command_line
        return self.command_line

    def name(self) -> str:
        return self.process_name

    def ppid(self) -> int:
        return self.parent

    def create_time(self) -> float:
        return self.started

    def status(self) -> str:
        return psutil.STATUS_RUNNING

    def is_running(self) -> bool:
        return True


@pytest.fixture
def processes(monkeypatch: pytest.MonkeyPatch) -> dict[int, FakeProcess]:
    def process(pid: int) -> FakeProcess:
        if pid not in table:
            raise psutil.NoSuchProcess(pid)
        return table[pid]

    def children(parent: FakeProcess, *, recursive: bool = False) -> list[FakeProcess]:
        direct = [child for child in table.values() if child.parent == parent.pid]
        if recursive:
            return direct + [descendant for child in direct for descendant in children(child, recursive=True)]
        return direct

    caller = os.getpid()
    table = {
        caller: FakeProcess(caller, 9, "legion.exe", [], 130),
        9: FakeProcess(9, 8, "pwsh.exe", [], 120),
        8: FakeProcess(8, 7, "codex.exe", DAEMON, 110),
        7: FakeProcess(7, 1, "codex.exe", ["codex.exe"], 105),
        1: FakeProcess(1, 0, "init", [], 100),
    }
    monkeypatch.setattr(psutil, "Process", process)
    monkeypatch.setattr(psutil, "pid_exists", table.__contains__)
    monkeypatch.setattr(FakeProcess, "children", children, raising=False)
    monkeypatch.delenv("LEGION_CODEX_LAUNCH", raising=False)
    return table


def take_args(home: Path) -> list[str]:
    return ["--home", str(home), "lease", "take", "--repo", str(home), "--tool", "codex", "--account", "codex-a"]


def register(home: Path, launcher: int, tool: str, account: str, launch: str | None = None) -> None:
    registration = run_folder(home) / f"{launcher}.pid"
    registration.parent.mkdir(parents=True, exist_ok=True)
    lines = [str(launcher), tool, account]
    if launch is not None:
        lines.append(launch)
    registration.write_text("\n".join(lines), encoding="utf-8")


@pytest.mark.parametrize("shared", [False, True], ids=["child-app-server", "shared-app-server"])
def test_launched_codex_under_app_server_uses_its_own_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str], shared: bool
) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    monkeypatch.setenv("LEGION_CODEX_LAUNCH", LAUNCH)
    config = ["-c", f"shell_environment_policy.set.LEGION_CODEX_LAUNCH='{LAUNCH}'"]
    processes[10] = FakeProcess(10, 1, "python.exe", [], 101)
    processes[11] = FakeProcess(11, 10, "node.exe", [], 102)
    processes[12] = FakeProcess(12, 11, "codex.exe", ["codex.exe", *config, "continue as the overseer"], 103)
    register(tmp_path, 10, "codex", "codex-a", LAUNCH)
    if shared:
        processes[13] = FakeProcess(13, 1, "python.exe", [], 101)
        processes[7].parent = 13
        register(tmp_path, 13, "codex", "codex-b", "13:another-launch")
    else:
        processes[8].parent = 12
        processes[8].command_line = [DAEMON[0], *config, *DAEMON[1:]]
    arguments = take_args(tmp_path)[:-4]
    assert run(arguments) == 0
    assert capsys.readouterr().out == "lease taken\n"
    lease = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert (lease["pid"], lease["processStartedAt"], lease["session"], lease["account"]) == (12, "1970-01-01T00:01:43.0000000Z", THREAD, "codex-a")
    assert run(take_args(tmp_path)) == 0
    assert capsys.readouterr().out == "skip: lease take (already done)\n"
    release = ["--home", str(tmp_path), "lease", "release", "--repo", str(tmp_path)]
    monkeypatch.setenv("CODEX_THREAD_ID", "another-thread")
    assert run(release) == 1
    assert "lease belongs to another session" in capsys.readouterr().err
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    assert run([*release, "--process-id", "8"]) == 1
    assert "lease belongs to another session" in capsys.readouterr().err
    assert run(release) == 0
    assert capsys.readouterr().out == "lease released\n"


@pytest.mark.parametrize("launch", [None, "10:old-launch"], ids=["hand-started", "stale-launch"])
def test_unidentified_app_server_command_explains_how_to_supply_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str], launch: str | None
) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    processes[7].command_line = ["codex.exe", "resume", THREAD]
    if launch is not None:
        monkeypatch.setenv("LEGION_CODEX_LAUNCH", launch)
        processes[10] = FakeProcess(10, 1, "python.exe", [], 101)
        processes[7].parent = 10
        register(tmp_path, 10, "codex", "codex-a", LAUNCH)
    arguments = take_args(tmp_path)
    assert run(arguments) == 1
    error = capsys.readouterr().err
    assert "app-server daemon" in error
    assert "terminal" in error
    assert "--process-id" in error
    assert "Get-CimInstance" in error or "ps -eo" in error
    assert not lease_path(tmp_path).exists()
    assert run([*arguments, "--process-id", "7"]) == 0
    assert json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))["pid"] == 7


@pytest.mark.parametrize("options", [[], ["-c", "example=true"]])
def test_explicit_app_server_pid_is_refused(tmp_path: Path, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str], options: list[str]) -> None:
    processes[8].command_line = [DAEMON[0], *options, *DAEMON[1:]]
    assert run([*take_args(tmp_path), "--process-id", "8"]) == 1
    assert "app-server daemon" in capsys.readouterr().err
    assert not lease_path(tmp_path).exists()


@pytest.mark.parametrize("command_line", [psutil.AccessDenied(8), psutil.NoSuchProcess(8), []])
def test_unreadable_codex_command_line_is_refused(tmp_path: Path, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str], command_line: list[str] | Exception) -> None:
    processes[8].command_line = command_line
    assert run(take_args(tmp_path)) == 1
    assert "cannot read the command line" in capsys.readouterr().err
    assert not lease_path(tmp_path).exists()


@pytest.mark.parametrize("name", ["codex-aarch64-apple-darwin", "Codex", "CODEX.EXE"])
def test_target_suffixed_and_cased_codex_names_are_checked(tmp_path: Path, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str], name: str) -> None:
    processes[8].process_name = name
    assert run(take_args(tmp_path)) == 1
    assert "app-server daemon" in capsys.readouterr().err


@pytest.mark.parametrize("tool", ["codex", "claude", "copilot"])
def test_launched_cli_keeps_its_owner_and_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: dict[int, FakeProcess], tool: str) -> None:
    processes[8].process_name = f"{tool}.exe"
    processes[8].command_line = [f"{tool}.exe", "continue as the overseer"]
    processes[7].process_name = "legion.exe"
    register(tmp_path, 7, tool, f"{tool}-a")
    if tool != "codex":
        monkeypatch.setenv("LEGION_CODEX_LAUNCH", LAUNCH)
        config = f"shell_environment_policy.set.LEGION_CODEX_LAUNCH='{LAUNCH}'"
        processes[10] = FakeProcess(10, 1, "python.exe", [], 101)
        processes[12] = FakeProcess(12, 10, "codex.exe", ["codex.exe", "-c", config, "continue as the overseer"], 103)
        register(tmp_path, 10, "codex", "codex-a", LAUNCH)
    assert run(take_args(tmp_path)[:-4]) == 0
    lease = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert (lease["pid"], lease["tool"], lease["account"]) == (8, tool, f"{tool}-a")


@pytest.mark.parametrize(
    ("name", "command_line"),
    [
        ("codex.exe", ["codex.exe", "exec", "app-server"]),
        ("codex.exe", ["codex.exe", "-c", "features.x=true"]),
        ("claude.exe", psutil.AccessDenied(8)),
    ],
)
def test_other_owner_processes_are_accepted(tmp_path: Path, processes: dict[int, FakeProcess], name: str, command_line: list[str] | Exception) -> None:
    processes[8].process_name = name
    processes[8].command_line = command_line
    assert run(take_args(tmp_path)) == 0
    assert json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))["pid"] == 8
