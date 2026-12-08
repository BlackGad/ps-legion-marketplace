import base64
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psutil
import pytest
from cli_runner import run
from dispatch_fakes import reserve
from filelock import FileLock
from launcher_fakes import agent
from settings_fakes import save_settings
from teams_fakes import patch_probe, write_teams_binding

from legion.core import (
    _home,
    _process,
    _settings_io,
    _stop_event,
)
from legion.core._guardian_state import GuardianStateError
from legion.core._run import RunResult
from legion.core._lease_record import Lease, lease_path
from legion.core._settings_models import Channel, PersonalisationSettings
from legion.services.channels import _overseer, _teams
from legion.services.dispatch import _journal
from legion.services.guardians._sleep import sleep
from legion.services.guardians._wake import wake
from legion.services.repository import _lease, _repository

GUARDIAN = "fixture"
ACCOUNT = "claude-a"
TRANSFER_STOP = "legion: stopped for a Guardian transfer; it continues from the handoff where it wakes"


@pytest.fixture
def prepared(tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    if request.node.get_closest_marker("integration"):
        git = shutil.which("git")
        assert git
        subprocess.run([git, "init", "--quiet", str(repo)], check=True)
    else:

        def git_root(command: str, arguments: list[str]) -> RunResult:
            assert command == "git"
            assert arguments == ["--literal-pathspecs", "-C", arguments[2], "rev-parse", "--show-toplevel"]
            return RunResult(exit_code=0, output=arguments[2] + "\n", error="", timed_out=False)

        monkeypatch.setattr(_repository, "run_command", git_root)
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    _home.create_guardian(home, GUARDIAN, "# Fixture\n")
    if request.node.get_closest_marker("integration"):
        _repository.write_guardian(repo, GUARDIAN)
    else:
        (repo / _repository.GUARDIAN_FILE).write_text(f"{GUARDIAN}\n", encoding="utf-8")
    fake = tmp_path / "tool.py"
    fake.write_text(
        "import json, os, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "Path('tool-arguments').write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
        "if Path('take-lease').exists():\n"
        "    from legion.services.repository import _lease\n"
        "    _lease.take(Path.cwd(), Path(os.environ['LEGION_HOME']))\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "Path('tool-ready').write_text(str(child.pid), encoding='ascii')\n"
        "if Path('try-self-stop').exists():\n"
        "    result = subprocess.run([sys.executable, '-m', 'legion.cli', '--home', os.environ['LEGION_HOME'], 'guardian', 'sleep', 'fixture'], capture_output=True)\n"
        "    Path('self-stop-result').write_bytes(result.stderr)\n"
        "while not Path('tool-finished').exists():\n"
        "    time.sleep(0.02)\n"
        "child.terminate()\n"
        "child.wait()\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        program = tmp_path / "tool.cmd"
        program.write_text(f'@echo off\n"{sys.executable}" "{fake}" %*\n', encoding="utf-8")
    else:
        program = tmp_path / "tool"
        program.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(fake))} "$@"\n', encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [agent(ACCOUNT, home / "config", "claude", str(program))], "channels": []})
    save_settings(home, settings)
    return home, repo


def wait_for_file(path: Path) -> str:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if path.is_file() and (contents := path.read_text(encoding="utf-8")):
            return contents.strip()
        time.sleep(0.02)
    pytest.fail(f"{path.name} was not written")


@contextmanager
def running_guardian(home: Path, repo: Path) -> Iterator[tuple[subprocess.Popen[bytes], psutil.Process, str]]:
    command = [sys.executable, "-m", "legion.cli", "--home", str(home), "--repo", str(repo)]
    with subprocess.Popen(command, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as launcher:
        try:
            child = psutil.Process(int(wait_for_file(repo / "tool-ready")))
            (awake,) = _stop_event.awake_launches(home)
            yield launcher, child, awake[2]
        finally:
            (repo / "tool-finished").touch()
            launcher.wait(timeout=15)


def guardian(home: Path, *arguments: str) -> int:
    return run(["--home", str(home), "guardian", *arguments])


@pytest.mark.integration
def test_sleep_stops_launch_and_descendants_and_removes_only_its_marker(prepared: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    home, repo = prepared
    with running_guardian(home, repo) as (launcher, child, launch_id):
        unrelated = _home.run_folder(home) / f"{'f' * 32}.stop"
        unrelated.touch()
        assert guardian(home, "sleep", GUARDIAN, "--launch-id", launch_id) == 0
        assert capsys.readouterr().out == f"asleep: {GUARDIAN} (launch {launch_id})\n"
        output, errors = launcher.communicate(timeout=10)
        assert errors.decode().splitlines() == [TRANSFER_STOP]
        assert b"launched " not in output
        assert not _stop_event.still_running(child)
        assert list(_home.run_folder(home).glob("*.stop")) == [unrelated]


def test_sleep_repeat_skips(prepared: tuple[Path, Path]) -> None:
    home, _ = prepared
    for _ in range(2):
        assert sleep(home, GUARDIAN, launch_id=None) == [f"skip: sleep {GUARDIAN} (already asleep)"]


@pytest.mark.parametrize("claimed", [False, True])
def test_sleep_refuses_active_dispatch_without_writing_stop_marker(prepared: tuple[Path, Path], claimed: bool) -> None:
    home, repo = prepared
    launch_id = "a" * 32
    with _stop_event.registered(home, account=("claude", ACCOUNT), launch_id=launch_id, guardian=GUARDIAN, repo=_overseer.repo_key(repo)):
        assert reserve(home, "active-dispatch", repo=repo, launch_id=launch_id)
        if claimed:
            runner = psutil.Process()
            assert _journal.claim(home, "active-dispatch", runner.pid, runner.create_time())
        with pytest.raises(GuardianStateError, match=r"has active dispatches \(active-dispatch\); wait for them"):
            sleep(home, GUARDIAN, launch_id=None)
        assert not _stop_event.stop_marker(home, launch_id).exists()


def test_sleep_refuses_other_launch_id_and_leaves_replacement_running(prepared: tuple[Path, Path]) -> None:
    home, repo = prepared
    launch_id = "a" * 32
    with _stop_event.registered(home, account=("claude", ACCOUNT), launch_id=launch_id, guardian=GUARDIAN, repo=_overseer.repo_key(repo)):
        with pytest.raises(GuardianStateError) as error:
            sleep(home, GUARDIAN, launch_id="f" * 32)
        assert str(error.value) == f"{GUARDIAN} is awake in {_overseer.repo_key(repo)} with launch {launch_id}; check legion status and use that launch id"
        assert not list(_home.run_folder(home).glob("*.stop"))


@pytest.mark.integration
def test_sleep_refuses_when_run_inside_the_target_launch(prepared: tuple[Path, Path]) -> None:
    home, repo = prepared
    (repo / "try-self-stop").touch()
    with running_guardian(home, repo) as (launcher, child, _):
        assert wait_for_file(repo / "self-stop-result") == f"this command runs inside {GUARDIAN}'s launch; wait for it to return, then run this again"
        assert launcher.poll() is None
        assert _stop_event.still_running(child)
        assert not list(_home.run_folder(home).glob("*.stop"))


def test_wake_refuses_console_only_when_no_terminal(prepared: tuple[Path, Path], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = prepared
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: None if command == "wt" else which(command))
    assert guardian(home, "wake", GUARDIAN, str(repo)) == 1
    assert capsys.readouterr().err == f"{GUARDIAN} has no connected channel; run legion in {repo}\n"
    assert not list(_stop_event.awake_launches(home))


def test_wake_repeat_skips_and_refuses_awake_elsewhere(prepared: tuple[Path, Path]) -> None:
    home, repo = prepared
    other = repo.with_name("other")
    other.mkdir()
    with _stop_event.registered(home, account=("claude", ACCOUNT), launch_id="a" * 32, guardian=GUARDIAN, repo=_overseer.repo_key(repo)):
        assert wake(home, GUARDIAN, repo, account=None, report=None) == [f"skip: wake {GUARDIAN} (already awake in {repo})"]
        with pytest.raises(GuardianStateError, match="close it first") as error:
            wake(home, GUARDIAN, other, account=None, report=None)
        assert str(error.value) == f"{GUARDIAN} is awake in {_overseer.repo_key(repo)}; close it first"


@pytest.mark.parametrize("update", ["worker", "global"])
def test_sleep_and_wake_refuse_while_update_runs(prepared: tuple[Path, Path], capsys: pytest.CaptureFixture[str], update: str) -> None:
    home, repo = prepared
    folder = _home.run_folder(home)
    folder.mkdir(exist_ok=True)
    if update == "global":
        _stop_event.raise_stop(home)
    lock = FileLock(folder / ("self-update.lock" if update == "worker" else "unrelated.lock"))
    with lock:
        for arguments in [("sleep", GUARDIAN), ("wake", GUARDIAN, str(repo))]:
            assert guardian(home, *arguments) == 1
            assert capsys.readouterr().err == "an update is running; try again after it\n"
    assert not list(folder.glob("*.stop"))


@pytest.mark.integration
def test_sleep_refuses_two_live_launches(prepared: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    home, repo = prepared
    with running_guardian(home, repo) as (_, _, actual):
        duplicate = "b" * 32
        with _stop_event.registered(home, account=("claude", ACCOUNT), launch_id=duplicate, guardian=GUARDIAN, repo=_overseer.repo_key(repo)):
            assert guardian(home, "sleep", GUARDIAN) == 1
            line = capsys.readouterr().err
            assert f"{GUARDIAN} has two live launches" in line
            assert actual in line
            assert duplicate in line
            assert not list(_home.run_folder(home).glob("*.stop"))


@pytest.mark.integration
def test_sleep_leaves_unrelated_members_running(prepared: tuple[Path, Path]) -> None:
    home, repo = prepared
    script = (
        "import sys, time\nfrom pathlib import Path\nfrom legion.core._stop_event import registered\n"
        "with registered(Path(sys.argv[1]), account=('claude', 'claude-a', 'member')):\n"
        "    time.sleep(60)\n"
    )
    command = [sys.executable, "-c", script, str(home)]
    with subprocess.Popen(command) as member:
        try:
            deadline = time.monotonic() + 8
            while not _stop_event.running_members(home):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            with running_guardian(home, repo):
                assert guardian(home, "sleep", GUARDIAN) == 0
                assert member.poll() is None
                assert _stop_event.running_members(home) == {("claude", ACCOUNT): 1}
        finally:
            # The launcher started by the test can itself have a Windows Python redirector child.
            for child in psutil.Process(member.pid).children(recursive=True):
                child.terminate()
            member.terminate()


def connect(home: Path) -> Path:
    channel = Channel(id="main", kind="telegram", target="1", guardian=GUARDIAN)
    settings = _settings_io.load(home)
    save_settings(home, settings.model_copy(update={"channels": [channel]}))
    folder = _home.channel_folder("channels/telegram", channel.id, home)
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture", encoding="utf-8")
    return folder


@pytest.mark.integration
def test_sleep_timeout_names_survivor(prepared: tuple[Path, Path], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = prepared
    monkeypatch.setenv("LEGION_SLEEP_TIMEOUT", "3")
    with running_guardian(home, repo) as (launcher, _, launch_id), subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) as receiver:
        try:
            path = connect(home) / "bot.pid"
            path.write_text(str(receiver.pid), encoding="ascii")
            assert guardian(home, "sleep", GUARDIAN, "--launch-id", launch_id) == 1
            assert capsys.readouterr().err == f"{GUARDIAN} did not stop: {path} pid {receiver.pid} still runs; close it and run this again\n"
            launcher.wait(timeout=8)
            assert receiver.poll() is None
            assert (_home.run_folder(home) / f"{launch_id}.stop").is_file()
        finally:
            for child in psutil.Process(receiver.pid).children(recursive=True):
                child.terminate()
            receiver.terminate()


@pytest.mark.integration
def test_sleep_launcher_exits_between_capture_and_marker(prepared: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, repo = prepared
    with running_guardian(home, repo) as (launcher, _, launch_id):
        marker = _home.run_folder(home) / f"{launch_id}.stop"
        exists = Path.exists

        def release(path: Path) -> bool:
            if path == marker and launcher.poll() is None:
                (repo / "tool-finished").touch()
                launcher.wait(timeout=10)
            return exists(path)

        monkeypatch.setattr(Path, "exists", release)
        assert guardian(home, "sleep", GUARDIAN, "--launch-id", launch_id) == 0
        assert capsys.readouterr().out == f"asleep: {GUARDIAN} (launch {launch_id})\n"
        assert not marker.exists()


def test_sleep_refuses_when_process_inspection_is_denied(prepared: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = prepared
    launch_id = "a" * 32
    pid = os.getpid()

    def denied(process: psutil.Process, recursive: bool = False) -> list[psutil.Process]:
        assert recursive
        raise psutil.AccessDenied(process.pid)

    with _stop_event.registered(home, account=("claude", ACCOUNT), launch_id=launch_id, guardian=GUARDIAN, repo=_overseer.repo_key(repo)):
        monkeypatch.setattr(psutil.Process, "children", denied)
        with pytest.raises(GuardianStateError, match=f"cannot inspect {pid}; run this again"):
            sleep(home, GUARDIAN, launch_id=launch_id)
        assert not list(_home.run_folder(home).glob("*.stop"))


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_wake_argv_per_tool(prepared: tuple[Path, Path], tool: str) -> None:
    home, repo = prepared
    connect(home)
    settings = _settings_io.load(home)
    selected = agent(f"{tool}-test", home / "tool-config", tool, str(settings.agents[0].command))
    foreign = settings.agents[0]
    settings = settings.model_copy(update={"agents": [selected, foreign]})
    earlier = "12345678-1234-1234-1234-123456789abc"
    saved = _overseer.LastLaunch(account=selected.id, guardian=GUARDIAN, arguments=["--model", "fixture-model"], session=earlier)
    _overseer.save_last(repo, home, saved)
    launch = _overseer.fresh_launch(repo, home, settings, GUARDIAN, None, report=None)
    assert launch.account == selected.id
    assert launch.saved is not None
    assert launch.saved.launch_id == launch.launch_id
    assert launch.saved.arguments == saved.arguments
    assert launch.channels == ({} if tool == "copilot" else {"telegram": "main"})
    assert earlier not in launch.arguments
    assert launch.saved.session != earlier
    if tool == "claude":
        assert launch.arguments[:2] == ["--session-id", launch.saved.session]
        assert launch.saved.session
    else:
        assert "--session-id" not in launch.arguments
        assert not launch.saved.session
    assert "--model" not in _overseer.fresh_launch(repo, home, settings, GUARDIAN, foreign.id, report=None).arguments
    flags = {"claude": "-r", "codex": "resume", "copilot": "--resume=latest"}
    _overseer.save_last(repo, home, saved.model_copy(update={"arguments": [flags[tool]]}))
    with pytest.raises(_overseer.OverseerError, match="Remove custom resume or session arguments"):
        _overseer.fresh_launch(repo, home, settings, GUARDIAN, selected.id, report=None)


def test_wake_selects_single_account_and_refuses_ambiguous_on_a_tty(prepared: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = prepared
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    settings = _settings_io.load(home)
    assert _overseer.fresh_launch(repo, home, settings, GUARDIAN, None, report=None).account == ACCOUNT
    other = settings.agents[0].model_copy(update={"id": "other"})
    ambiguous = settings.model_copy(update={"agents": [*settings.agents, other]})
    with pytest.raises(_overseer.OverseerError, match=r"Choose an account: --account claude-a \| other"):
        _overseer.fresh_launch(repo, home, ambiguous, GUARDIAN, None, report=None)


@pytest.mark.parametrize("report_supplied", [False, True])
def test_wake_first_prompt_with_and_without_report(prepared: tuple[Path, Path], report_supplied: bool) -> None:
    home, repo = prepared
    report = repo.parent / "transfer report.md" if report_supplied else None
    if report is not None:
        report.write_text("Transfer completed.\nSecond line.\n", encoding="utf-8")
    launch = _overseer.fresh_launch(repo, home, _settings_io.load(home), GUARDIAN, None, report=report)
    if report is not None:
        assert launch.arguments[-1] == (
            f"Transfer result: Transfer completed. Continue as the overseer. Run legion lease take, read .legion/state/handoff.md and {report}, "
            "then present the transfer result on the console only. The conductor sends the chat messages."
        )
        assert report.read_text(encoding="utf-8") == "Transfer completed.\nSecond line.\n"
    else:
        assert launch.arguments[-1] == "Continue as the overseer. Run legion lease take and read .legion/state/handoff.md."


def test_wake_prompt_keeps_model_text_out_of_the_option_position(prepared: tuple[Path, Path], tmp_path: Path) -> None:
    home, repo = prepared
    report = tmp_path / "transfer report.md"
    first_line = "- Keeper moved to project-b. " + "x" * 400
    report.write_text(f"{first_line}\nDetails.\n", encoding="utf-8")
    prompt = _overseer.fresh_launch(repo, home, _settings_io.load(home), GUARDIAN, None, report=report).arguments[-1]
    assert prompt.startswith("Transfer result: - Keeper moved to project-b.")
    assert not prompt.startswith("-")
    assert prompt.startswith(f"Transfer result: {first_line[:300]} Continue as the overseer.")
    assert "x" * 301 not in prompt


@pytest.mark.parametrize("code", [0, 7])
def test_wake_terminal_handoff_is_not_a_lease(prepared: tuple[Path, Path], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    home, repo = prepared
    report = repo.parent / "transfer report.md"
    report.write_text("Transfer completed.\n", encoding="utf-8")
    _lease_path = lease_path(repo)
    _lease_path.parent.mkdir(parents=True, exist_ok=True)
    _lease_path.write_text(Lease("claude", ACCOUNT, "f" * 32).to_json(), encoding="utf-8")
    which = shutil.which
    run_command = subprocess.run
    monkeypatch.setattr(shutil, "which", lambda command: "fake-wt" if command == "wt" else which(command))
    monkeypatch.setattr(_overseer, "WINDOWS", True)
    monkeypatch.setenv("LEGION_SELF_UPDATE_TIMEOUT", "0.1")

    def terminal(command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        if command[0] == "fake-wt":
            assert command[1:4] == ["new-tab", "-d", str(repo)]
            payload = json.loads(base64.urlsafe_b64decode(command[-1]))
            assert payload["launch_id"] != "f" * 32
            assert str(report) in payload["arguments"][-1]
            return subprocess.CompletedProcess(command, code)
        return run_command(command, **options)

    monkeypatch.setattr(subprocess, "run", terminal)
    assert guardian(home, "wake", GUARDIAN, str(repo), "--report", str(report)) == 1
    line = capsys.readouterr().err
    if code:
        assert line == "could not open a terminal tab (exit 7)\n"
    else:
        assert f"{GUARDIAN} started but took no lease in 90 s; check legion status, then run legion guardian wake" in line
        assert f"--account {ACCOUNT} --report '{report}'" in line


@pytest.mark.parametrize("competing_start", [False, True])
@pytest.mark.integration
def test_wake_detached_child_uses_admission_and_confirms_its_own_lease(prepared: tuple[Path, Path], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, competing_start: bool) -> None:
    home, original = prepared
    # The repository component is a literal part of the terminal payload.
    repo = original.rename(original.with_name("target;repo"))
    connect(home)
    (repo / "take-lease").touch()
    _overseer.save_last(repo, home, _overseer.LastLaunch(account=ACCOUNT, guardian=GUARDIAN, session="12345678-1234-1234-1234-123456789abc"))
    which = shutil.which
    popen = subprocess.Popen
    spawned: list[subprocess.Popen[Any]] = []
    competing = "e" * 32

    def detached(command: list[str], **options: Any) -> subprocess.Popen[Any]:
        if "legion.services.channels._overseer" not in command:
            assert command[0] != "fake-wt"
            return popen(command, **options)
        if sys.platform == "win32":
            assert options.pop("creationflags") == subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_BREAKAWAY_FROM_JOB
            assert options.pop("startupinfo").wShowWindow == 7
            options.update(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            assert options["start_new_session"]
        if competing_start:
            folder = _home.run_folder(home)
            folder.mkdir(exist_ok=True)
            path = folder / f"{os.getpid()}.pid"
            path.write_text(f"{os.getpid()}\nclaude\n{ACCOUNT}\n{competing}\n{GUARDIAN}\n{_overseer.repo_key(repo)}\n", encoding="utf-8")
        child = popen(command, **options)
        spawned.append(child)
        return child

    monkeypatch.setattr(shutil, "which", lambda command: "fake-wt" if command == "wt" else which(command))
    monkeypatch.setattr(subprocess, "Popen", detached)
    monkeypatch.setenv("LEGION_SELF_UPDATE_TIMEOUT", "12")
    try:
        code = guardian(home, "wake", GUARDIAN, str(repo))
        captured = capsys.readouterr()
        assert len(spawned) == 1
        if competing_start:
            assert code == 1
            assert captured.err == f"{GUARDIAN} did not start: {GUARDIAN} is awake in {_overseer.repo_key(repo)}; close that session first\n"
            assert _lease.state(repo).lease is None
        else:
            assert code == 0, captured.err
            assert captured.out == f"woke: {GUARDIAN} in {repo} on {ACCOUNT}, channel main\n"
            (awake,) = _stop_event.awake_launches(home)
            saved = _overseer.load_last(repo, home)
            lease = _lease.state(repo).lease
            assert lease is not None
            assert saved is not None
            assert lease.launch_id == saved.launch_id == awake[2]
            arguments = json.loads(wait_for_file(repo / "tool-arguments"))
            assert arguments[arguments.index("--session-id") + 1] == saved.session
            assert guardian(home, "wake", GUARDIAN, str(repo)) == 0
            assert capsys.readouterr().out == f"skip: wake {GUARDIAN} (already awake in {repo})\n"
            assert len(spawned) == 1
    finally:
        (repo / "tool-finished").touch()
        for process in spawned:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _process.end_tree(psutil.Process(process.pid))
                process.wait(timeout=5)


@pytest.mark.integration
def test_two_admissions_through_path_aliases_admit_one(prepared: tuple[Path, Path]) -> None:
    home, repo = prepared
    (repo / "alias").mkdir()
    settings = _settings_io.load(home)
    commands = []
    for path in (repo, repo / "alias" / ".."):
        launch = _overseer.fresh_launch(repo, home, settings, GUARDIAN, None, report=None)
        payload = base64.urlsafe_b64encode(launch.model_dump_json().encode()).decode()
        commands.append([sys.executable, "-m", "legion.services.channels._overseer", str(path), payload])
    processes = [subprocess.Popen(command, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for command in commands]
    try:
        wait_for_file(repo / "tool-ready")
        deadline = time.monotonic() + 8
        while not any(process.poll() is not None for process in processes):
            assert time.monotonic() < deadline
            time.sleep(0.02)
        (refused,) = [process for process in processes if process.poll() is not None]
        assert refused.returncode == 1
        assert f"{GUARDIAN} is awake in {_overseer.repo_key(repo)}; close that session first" in refused.communicate(timeout=5)[1].decode()
        (awake,) = _stop_event.awake_launches(home)
        assert awake[:2] == (GUARDIAN, _overseer.repo_key(repo))
    finally:
        (repo / "tool-finished").touch()
        for process in processes:
            process.communicate(timeout=10)


def test_teams_wake_refuses_unavailable_vault_and_retries_on_the_next_wake(prepared: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, repo = prepared
    row = Channel(id="main", kind="teams", target="fixture-key", guardian=GUARDIAN)
    settings = _settings_io.load(home)
    settings.agents = [settings.agents[0].model_copy(update={"id": "codex-a", "tool": "codex"})]
    settings.channels = [row]
    save_settings(home, settings)
    write_teams_binding(home, row)
    results = iter([_teams.CheckCode.UNAVAILABLE_VAULT, _teams.CheckCode.READY])

    def probe(command: list[str], **_options: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, next(results))

    patch_probe(monkeypatch, probe)
    terminal_calls = []
    real_run, which = subprocess.run, shutil.which

    def terminal(command: list[str], **options: Any) -> subprocess.CompletedProcess:
        if command[0] != "fixture-wt":
            return real_run(command, **options)
        terminal_calls.append(command)
        launch = _overseer.Launch.model_validate_json(base64.urlsafe_b64decode(command[-1]))
        assert launch.detached
        assert launch.channels == {"teams": "main"}
        path = lease_path(repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(Lease("codex", launch.account, launch.launch_id).to_json(), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(_overseer, "WINDOWS", True)
    monkeypatch.setattr(shutil, "which", lambda command: "fixture-wt" if command == "wt" else which(command))
    monkeypatch.setattr(subprocess, "run", terminal)
    assert guardian(home, "wake", GUARDIAN, str(repo), "--account", "codex-a") == 1
    assert not terminal_calls
    [log] = (home / ".legion/temp/wake").glob("*.log")
    assert "unlock or restore access to the OS vault" in log.read_text(encoding="utf-8")
    assert "unlock or restore access to the OS vault" in capsys.readouterr().err
    assert guardian(home, "wake", GUARDIAN, str(repo), "--account", "codex-a") == 0
    assert len(terminal_calls) == 1
    assert "on codex-a, channel main" in capsys.readouterr().out
