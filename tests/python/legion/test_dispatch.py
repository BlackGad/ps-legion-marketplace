import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil
import pytest
from cli_runner import run
from foundry_fakes import ACCESS_CALL, foundry
from lease_fakes import register_launch
from launcher_fakes import write_executable

from legion.core import _home
from legion.core._stop_event import stop_marker, stop_path

if sys.platform == "win32":
    import _winapi

SESSION = "13131313-1313-1313-1313-131313131313"
BRIEF_TEXT = "private brief contents — test sentinel"
TASK = "Task 5 · Dispatch"


def git(repo: Path, *args: str) -> str:
    command = shutil.which("git")
    assert command is not None
    return subprocess.check_output([command, "-C", str(repo), *args], encoding="utf-8").strip()


def invoke(command: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, encoding="utf-8", timeout=timeout, check=False)


@dataclass(frozen=True)
class DispatchBench:
    home: Path
    repo: Path
    worktree: Path
    launch: str

    @property
    def temp(self) -> Path:
        return self.worktree / ".legion" / "temp"

    def command(self, id: str, *args: str, tool: str = "claude", mode: str = "build", worktree: Path | None = None) -> list[str]:
        worktree = self.worktree if worktree is None else worktree
        return [
            "--home",
            str(self.home),
            "dispatch",
            id,
            "--repo",
            str(self.repo),
            "--worktree",
            str(worktree),
            "--account",
            f"{tool}-a",
            "--mode",
            mode,
            "--brief",
            str(worktree / ".legion/temp/brief-é.md"),
            "--report",
            str(worktree / f".legion/temp/{id}.md"),
            "--task",
            TASK,
            *args,
        ]

    def cli(self, *args: str) -> list[str]:
        return [sys.executable, "-I", "-m", "legion.cli", "--home", str(self.home), *args]

    def wait(self, id: str, timeout: str = "15") -> subprocess.CompletedProcess[str]:
        return invoke(self.cli("wait", id, "--timeout", timeout))

    def wait_for_start(self) -> None:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if (self.temp / "starts").is_file():
                return
            time.sleep(0.02)
        pytest.fail("fake member did not start")


@pytest.fixture
def dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[DispatchBench]:
    home, repo, worktree = (tmp_path / name for name in ("home", "repo", "worktree-é"))
    repo.mkdir()
    git(repo, "init", "--quiet")
    (repo / ".gitignore").write_text("/.legion/temp/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "initial")
    git(repo, "worktree", "add", "-qb", "fixture", str(worktree))
    fake = tmp_path / "tool.py"
    fake.write_text(
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "tool, *args = sys.argv[1:]\n"
        'temp = Path(".legion/temp")\n'
        'record = dict(args=args, cwd=str(Path.cwd()), stdin=sys.stdin.buffer.read().decode("utf-8"), '
        'role=os.environ.get("LEGION_ROLE"), task=os.environ.get("LEGION_TASK"), '
        'launch=os.environ.get("LEGION_LAUNCH_ID"), thread=os.environ.get("CODEX_THREAD_ID"))\n'
        'with (temp / "starts").open("a", encoding="utf-8") as starts:\n'
        '    starts.write(json.dumps(record) + "\\n")\n'
        "output = json.dumps(record)\n"
        f'print(json.dumps(dict(type="result", result=output, session_id={SESSION!r})) if tool == "claude" else output, flush=True)\n'
        f'print("session id: {SESSION}", file=sys.stderr, flush=True)\n'
        "for _ in range(500):\n"
        '    if not (temp / "hold").exists():\n'
        "        break\n"
        "    time.sleep(0.02)\n"
        'if (temp / "dirty").exists():\n'
        '    Path("new-file").touch()\n'
        'raise SystemExit(3 if (temp / "fail").exists() else 0)\n',
        encoding="utf-8",
    )
    agents = []
    for tool in ("claude", "codex", "copilot"):
        program = tmp_path / (f"{tool}.cmd" if os.name == "nt" else tool)
        if os.name == "nt":
            program.write_text(f'@echo off\n"{sys.executable}" "{fake}" {tool} %*\n', encoding="utf-8")
        else:
            program.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(fake))} {tool} "$@"\n', encoding="utf-8")
            program.chmod(0o700)
        agents.append({"id": f"{tool}-a", "tool": tool, "configDir": str(home / tool), "command": str(program)})
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": []}), encoding="utf-8")
    launch = register_launch(home, "codex", "owner", repo=repo)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("CODEX_THREAD_ID", SESSION)
    assert run(["--home", str(home), "lease", "take", "--repo", str(repo)]) == 0
    bench = DispatchBench(home, repo, worktree, launch)
    bench.temp.mkdir(parents=True)
    (bench.temp / "brief-é.md").write_bytes(BRIEF_TEXT.encode("utf-8"))
    yield bench
    (bench.temp / "hold").unlink(missing_ok=True)
    if (home / ".legion/dispatch.sqlite3").is_file():
        with sqlite3.connect(home / ".legion/dispatch.sqlite3") as db:
            active = db.execute("SELECT id FROM dispatches WHERE state = 'running'").fetchall()
        for (id,) in active:
            bench.wait(id, "12")


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_dispatch_runs_each_tool_and_persists_evidence(dispatch: DispatchBench, capsys: pytest.CaptureFixture[str], tool: str) -> None:
    capsys.readouterr()
    assert run(dispatch.command("first", "--json", "--expected-minutes", "15", "--model", "fixture-model", tool=tool)) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["id"] == "first"
    assert receipt["tool"] == tool
    assert not receipt["skip"]
    assert receipt["limits"]["account"] == f"{tool}-a"
    result = dispatch.wait("first")
    assert result.returncode == 0, result.stderr + result.stdout
    assert f"session: {SESSION}" in result.stdout
    record = json.loads((dispatch.temp / "starts").read_text(encoding="utf-8"))
    assert Path(record["cwd"]) == dispatch.worktree
    assert record["role"] == "member"
    assert Path(record["task"]) == dispatch.temp / "brief-é.md"
    assert record["launch"] is None
    assert record["thread"] is None
    assert record["stdin"] == ("" if tool == "copilot" else BRIEF_TEXT)
    assert (
        record["args"]
        == {
            "claude": ["-p", "--model", "fixture-model", "--permission-mode", "bypassPermissions", "--strict-mcp-config", "--output-format", "stream-json", "--verbose"],
            "codex": ["exec", "-m", "fixture-model", "--dangerously-bypass-approvals-and-sandbox", "-C", str(dispatch.worktree), "-o", str(dispatch.temp / "first.md.last.md"), "-"],
            "copilot": ["--model", "fixture-model", "-p", f"Read and follow the task in {dispatch.temp / 'brief-é.md'}.", "-s", "--allow-all-tools", "--deny-tool=shell(git push)"],
        }[tool]
    )
    assert json.loads(Path(receipt["stdout"]).read_text(encoding="utf-8").splitlines()[0]) == record
    assert f"session id: {SESSION}" in Path(receipt["log"]).read_text(encoding="utf-8")
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        request, launch, runner, started, child = db.execute("SELECT request, launch, runner_pid, runner_started, child_pid FROM dispatches").fetchone()
        assert BRIEF_TEXT not in request + launch
        assert "test sentinel" not in request + launch
        metadata = json.loads(request)
        assert metadata == {
            "repo": str(dispatch.repo),
            "worktree": str(dispatch.worktree),
            "brief": str(dispatch.temp / "brief-é.md"),
            "task": TASK,
            "report": receipt["report"],
            "stdout": receipt["stdout"],
            "log": receipt["log"],
            "fallback": receipt["fallback"],
            "temp": str(dispatch.temp),
            "account": f"{tool}-a",
            "tool": tool,
            "model": "fixture-model",
            "mode": "build",
            "caller": "fixture-guardian",
            "expected_minutes": 15,
        }
        assert json.loads(launch)["launch_id"] == dispatch.launch
        assert runner
        assert started
        assert child
        assert db.execute("SELECT outcome FROM calls").fetchall() == [("reserved",)]


def test_planner_receives_only_the_explicit_environment_and_utf8(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    plan = tmp_path / "check-plan.py"
    plan.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        'request = json.loads(sys.stdin.buffer.read().decode("utf-8"))\n'
        'assert set(os.environ) <= {"PYTHONUTF8", "SYSTEMROOT", "LC_CTYPE"}, sorted(os.environ)\n'
        'assert os.environ["PYTHONUTF8"] == "1"\n'
        'assert Path.cwd() == Path(request["worktree"])\n'
        'assert Path(request["brief"]).name == "brief-é.md"\n'
        'sys.stdout.buffer.write(json.dumps(dict(args=["modèle"], stdin="none", fallback=request["report"]), ensure_ascii=False).encode("utf-8"))\n',
        encoding="utf-8",
    )
    real_run = subprocess.run

    def substitute(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if str(command[-1]).endswith("plan.py"):
            assert command[1] == "-I"
            command = [*command[:-1], str(plan)]
        return real_run(command, **kwargs)

    monkeypatch.setenv("FIXTURE_PARENT_ONLY", "private")
    monkeypatch.setattr(subprocess, "run", substitute)
    capsys.readouterr()
    assert run(dispatch.command("isolation", "--json", tool="copilot")) == 0
    assert dispatch.wait("isolation").returncode == 0
    assert json.loads((dispatch.temp / "starts").read_text(encoding="utf-8"))["args"] == ["modèle"]


def test_concurrent_repeat_and_changed_inputs(dispatch: DispatchBench) -> None:
    command = [sys.executable, "-I", "-m", "legion.cli", *dispatch.command("same", "--json")]
    (dispatch.temp / "hold").touch()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(invoke, [command, command]))
    assert all(result.returncode == 0 for result in results), results
    assert sorted(json.loads(result.stdout)["skip"] for result in results) == [False, True]
    (dispatch.temp / "hold").unlink()
    assert dispatch.wait("same").returncode == 0
    (dispatch.temp / "brief-é.md").unlink()
    _home.settings_path(dispatch.home).unlink()
    result = invoke(command)
    assert result.returncode == 0
    assert json.loads(result.stdout)["skip"]
    changed = invoke([*command, "--model", "other"])
    assert changed.returncode != 0
    assert "exists with other inputs" in changed.stderr
    assert len((dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()) == 1


def test_admission_refuses_in_order_and_audits(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    with monkeypatch.context() as changed:
        changed.setenv("LEGION_ROLE", "member")
        assert run(dispatch.command("member")) != 0
        assert "member" in capsys.readouterr().err
        changed.delenv("LEGION_ROLE")
        changed.setenv("CODEX_THREAD_ID", "other-thread")
        assert run(dispatch.command("thread")) != 0
        assert "lease" in capsys.readouterr().err
    marker = stop_marker(dispatch.home, dispatch.launch)
    marker.touch()
    assert run(dispatch.command("stop")) != 0
    assert "stop" in capsys.readouterr().err
    marker.unlink()
    assert run(dispatch.command("main", worktree=dispatch.repo)) != 0
    assert "builds run in a linked worktree" in capsys.readouterr().err
    log = dispatch.temp / "existing.md.log"
    log.write_bytes(b"untouched")
    assert run(dispatch.command("existing")) != 0
    assert "output exists" in capsys.readouterr().err
    assert log.read_bytes() == b"untouched"
    assert not (dispatch.temp / "starts").exists()
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        assert db.execute("SELECT id, outcome FROM calls ORDER BY seq").fetchall() == [(id, "refused") for id in ("member", "thread", "stop", "main", "existing")]
        assert db.execute("SELECT id FROM dispatches").fetchall() == []


def test_active_build_and_second_runner_then_resume(dispatch: DispatchBench, capsys: pytest.CaptureFixture[str]) -> None:
    (dispatch.temp / "hold").touch()
    capsys.readouterr()
    assert run(dispatch.command("first")) == 0
    assert "starting: first" in capsys.readouterr().out
    assert dispatch.wait("first", "0").returncode == 5
    assert run(dispatch.command("blocked")) != 0
    assert "first" in capsys.readouterr().err
    dispatch.wait_for_start()
    second = invoke(dispatch.cli("_dispatch-run", "first"), timeout=10)
    assert second.returncode == 0
    assert "claim" in second.stderr
    (dispatch.temp / "hold").unlink()
    assert dispatch.wait("first").returncode == 0
    (dispatch.temp / "fail").touch()
    assert run(dispatch.command("resume", "--resume", "first")) == 0
    result = dispatch.wait("resume")
    assert result.returncode == 1
    assert "exit 3" in result.stdout
    first, resumed = [json.loads(line) for line in (dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()]
    assert "--resume" not in first["args"]
    assert resumed["args"][-2:] == ["--resume", SESSION]


def test_review_requires_frozen_checkout_and_reserves_its_outputs(dispatch: DispatchBench, capsys: pytest.CaptureFixture[str]) -> None:
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    capsys.readouterr()
    assert run(dispatch.command("attached", "--commit", commit, mode="review")) != 0
    assert "clean, detached" in capsys.readouterr().err
    git(dispatch.worktree, "checkout", "--quiet", "--detach", commit)
    (dispatch.temp / "hold").touch()
    (dispatch.temp / "dirty").touch()
    assert run(dispatch.command("first", "--commit", commit, mode="review")) == 0
    assert run(dispatch.command("collision", "--commit", commit, "--report", str(dispatch.temp / "first.md"), mode="review")) != 0
    assert "output is reserved by an active dispatch" in capsys.readouterr().err
    assert run(dispatch.command("second", "--commit", commit, mode="review")) == 0
    (dispatch.temp / "hold").unlink()
    result = dispatch.wait("first")
    assert result.returncode == 0
    assert "checkout: changed" in result.stdout
    assert dispatch.wait("second").returncode == 0


@pytest.mark.parametrize("kind", ["transfer", "update", "lost"])
def test_running_dispatch_stops_or_retires_its_worktree(dispatch: DispatchBench, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    (dispatch.temp / "hold").touch()
    assert run(dispatch.command("first")) == 0
    dispatch.wait_for_start()
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        pid, started = db.execute("SELECT runner_pid, runner_started FROM dispatches").fetchone()
    runner = psutil.Process(pid)
    assert runner.create_time() == started
    if kind == "lost":
        runner.kill()
        runner.wait(timeout=8)
        (dispatch.temp / "hold").unlink()
        result = dispatch.wait("first")
        assert result.returncode == 4
        assert "is retired" in result.stdout
        assert run(dispatch.command("retired")) != 0
        assert "retired after lost dispatch first" in capsys.readouterr().err
    else:
        marker = stop_marker(dispatch.home, dispatch.launch) if kind == "transfer" else stop_path(dispatch.home)
        marker.touch()
        try:
            result = dispatch.wait("first")
            assert result.returncode == 3
            assert "stopped: first:" in result.stdout
        finally:
            marker.unlink()


def fake_spawner(monkeypatch: pytest.MonkeyPatch, receipt: str) -> None:
    popen = subprocess.Popen

    def spawn(command: list[str], *args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        if command[1:] == ["-I", "-m", "legion.core._detach"]:
            command = [sys.executable, "-I", "-c", f"import sys; sys.stdin.buffer.read(); print({receipt!r})"]
        return popen(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spawn)


@pytest.mark.parametrize("failure", ["open", "spawn"])
def test_failed_start_is_terminal_and_leaves_worktree_available(
    dispatch: DispatchBench,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    capsys.readouterr()
    with monkeypatch.context() as patched:
        if failure == "open":
            open_path = Path.open

            def deny_open(path: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
                if mode == "xb" and path == dispatch.temp / "first.md.log":
                    raise FileExistsError(path)
                return open_path(path, mode, *args, **kwargs)

            patched.setattr(Path, "open", deny_open)
        else:
            # Use the external spawner protocol, with a definite failure after reservation.
            fake_spawner(patched, "failed fake spawn failure")
        assert run(dispatch.command("first")) != 0
        reason = "output exists" if failure == "open" else "runner did not start: fake spawn failure"
        assert reason in capsys.readouterr().err
        result = dispatch.wait("first")
        assert result.returncode == 1
        assert reason in result.stdout
    assert not (dispatch.temp / "starts").exists()
    assert run(dispatch.command("next")) == 0
    assert dispatch.wait("next").returncode == 0


@pytest.mark.parametrize("failure", ["expired", "account changed", "launcher error", "os error", "before-start stop"])
def test_runner_rechecks_its_reservation(
    dispatch: DispatchBench,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    receipt_pid = os.getpid()
    with monkeypatch.context() as patched:
        fake_spawner(patched, f"started {receipt_pid}")
        assert run(dispatch.command("first")) == 0
    assert dispatch.wait("first", "0").returncode == 5
    settings_file = _home.settings_path(dispatch.home)
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        assert db.execute("SELECT runner_pid FROM dispatches").fetchone() == (receipt_pid,)
    if failure == "expired":
        with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
            db.execute("UPDATE dispatches SET claim_by = 0 WHERE id = 'first'")
        expected = "runner did not claim in time"
    elif failure == "account changed":
        settings["agents"][0]["configDir"] = str(dispatch.home / "replacement")
        settings_file.write_text(json.dumps(settings), encoding="utf-8")
        expected = "account claude-a changed since dispatch; dispatch again"
    elif failure == "launcher error":
        Path(settings["agents"][0]["command"]).unlink()
        expected = "target needed: claude-a"
    elif failure == "os error":
        invalid = dispatch.temp / "invalid-program.exe"
        invalid.write_bytes(b"invalid executable")
        invalid.chmod(0o700)
        settings["agents"][0]["command"] = str(invalid)
        settings_file.write_text(json.dumps(settings), encoding="utf-8")
        expected = "[WinError " if os.name == "nt" else "Exec format error"
    else:
        stop_marker(dispatch.home, dispatch.launch).touch()
        expected = "stopped for a Guardian transfer"
    invoke(dispatch.cli("_dispatch-run", "first"))
    result = dispatch.wait("first")
    assert result.returncode == (3 if failure == "before-start stop" else 1)
    assert expected in result.stdout
    assert not (dispatch.temp / "starts").exists()
    if failure != "expired":
        with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
            identity = db.execute("SELECT runner_pid, runner_started FROM dispatches").fetchone()
        assert identity[0] != receipt_pid
        assert identity[1] is not None


def test_admission_refuses_a_linked_temp_folder(dispatch: DispatchBench, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "outside"
    dispatch.temp.rename(target)
    if sys.platform == "win32":
        _winapi.CreateJunction(str(target), str(dispatch.temp))
    else:
        dispatch.temp.symlink_to(target, target_is_directory=True)
    try:
        assert run(dispatch.command("unsafe")) != 0
        assert "contains a link" in capsys.readouterr().err
        assert sorted(path.name for path in target.iterdir()) == ["brief-é.md"]
    finally:
        if sys.platform == "win32":
            dispatch.temp.rmdir()
        else:
            dispatch.temp.unlink()


def test_admission_refuses_a_dangling_output(dispatch: DispatchBench, capsys: pytest.CaptureFixture[str]) -> None:
    link = dispatch.temp / "unsafe.md.log"
    target = dispatch.temp / "missing"
    try:
        link.symlink_to(target)
    except OSError:
        if sys.platform != "win32":
            raise
        pytest.skip("Windows requires symlink privileges")
    assert run(dispatch.command("unsafe")) != 0
    assert "contains a link" in capsys.readouterr().err
    assert not target.exists()
    assert not (dispatch.temp / "unsafe.md.stdout.md").exists()


def test_foundry_runner_fails_without_interactive_login(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings_file = _home.settings_path(dispatch.home)
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    settings["agents"].append(foundry("foundry-a", "copilot", "fixture-model", [{"name": "fixture-model"}]))
    settings_file.write_text(json.dumps(settings), encoding="utf-8")
    write_executable(tmp_path, "az", {})
    write_executable(tmp_path, "copilot", {})
    git_exe = shutil.which("git")
    assert git_exe is not None
    monkeypatch.setenv("PATH", os.pathsep.join((str(tmp_path), str(Path(git_exe).parent))))
    if os.name == "nt":
        monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    monkeypatch.setenv("LEGION_FAKE_LOG", str(dispatch.temp))
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({ACCESS_CALL: {"exit": 1, "stderr": "fake sign-in required"}}), encoding="utf-8")
    monkeypatch.setenv("LEGION_FAKE_AZ_ANSWERS", str(answers))
    assert run(dispatch.command("foundry", "--account", "foundry-a", tool="copilot")) == 0
    result = dispatch.wait("foundry")
    assert result.returncode == 1
    assert "foundry sign-in needed: run az login, then dispatch again" in result.stdout
    [call] = (dispatch.temp / "az.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(call)["arguments"] == ACCESS_CALL.split()
    assert not (dispatch.temp / "copilot.jsonl").exists()
