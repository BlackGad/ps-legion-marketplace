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
    monkeypatch.setattr(psutil, "process_iter", lambda: iter(table.values()))
    return table


def take_args(home: Path) -> list[str]:
    return ["--home", str(home), "lease", "take", "--repo", str(home), "--tool", "codex", "--account", "codex-a"]


def test_hand_started_codex_under_app_server_takes_and_releases_for_its_resumed_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    processes[6] = FakeProcess(6, 1, "codex.exe", ["codex.exe", "resume", THREAD], 115)
    processes[5] = FakeProcess(5, 1, "codex.exe", ["codex.exe", "A prompt mentioning " + THREAD], 116)
    arguments = take_args(tmp_path)
    assert run(arguments) == 0
    assert capsys.readouterr().out == "lease taken\n"
    lease = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert (lease["pid"], lease["processStartedAt"], lease["session"], lease["account"]) == (6, "1970-01-01T00:01:55.0000000Z", THREAD, "codex-a")
    assert run(arguments) == 0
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


@pytest.mark.parametrize("matches", [0, 2])
def test_app_server_without_one_thread_match_explains_how_to_supply_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str], matches: int
) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    for pid in range(3, 3 + matches):
        processes[pid] = FakeProcess(pid, 1, "codex.exe", ["codex.exe", "resume", THREAD], 115)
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


def test_explicit_app_server_pid_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: dict[int, FakeProcess], capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    processes[6] = FakeProcess(6, 1, "codex.exe", ["codex.exe", "resume", THREAD], 115)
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


def test_legion_launched_codex_keeps_its_owner_and_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: dict[int, FakeProcess]) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    processes[8].command_line = ["codex.exe", "resume", THREAD]
    processes[7].process_name = "legion.exe"
    registration = run_folder(tmp_path) / "7.pid"
    registration.parent.mkdir(parents=True)
    registration.write_text("7\ncodex\ncodex-a", encoding="utf-8")
    assert run(take_args(tmp_path)[:-4]) == 0
    lease = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert (lease["pid"], lease["tool"], lease["account"]) == (8, "codex", "codex-a")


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
