import json
import os
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psutil
import pytest
from cli_runner import run
from click.testing import CliRunner
from dispatch_fakes import MEMBER_INBOX_RECORD, external_dispatch
from fake_cli import write_shim
from foundry_fakes import ACCESS_CALL, foundry
from lease_fakes import register_launch
from launcher_fakes import only_on_path, write_executable
from mcp_protocol_fake import Connection
from ssh_fake import Workers

from legion.cli import main
from legion.core import _home, _stop_event
from legion.core._exchange_archive import EXCHANGE_PROTOCOL
from legion.core._stop_event import stop_marker, stop_path
from legion.services.dispatch import (
    DispatchError,
    Receipt,
    Request,
    _attachments,
    _journal,
    _wait,
    close_dispatch as close_run,
    start,
)
from legion.services.dispatch._admit import fingerprint
from legion.services.limits import (
    active_block,
    configured_accounts,
    limit_reached_line,
    record_hit,
)

if sys.platform == "win32":
    import _winapi

pytestmark = pytest.mark.integration

SESSION = "13131313-1313-1313-1313-131313131313"
BRIEF_TEXT = "private brief contents — test sentinel"
TASK = "Task 5 · Dispatch"


def git(repo: Path, *args: str) -> str:
    command = shutil.which("git")
    assert command is not None
    return subprocess.check_output([command, "-C", str(repo), *args], encoding="utf-8").strip()


def invoke(command: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, encoding="utf-8", timeout=timeout, check=False)


def unlink_when_released(path: Path) -> None:
    # Windows keeps the brief locked for a moment after the finished runner's tool exits.
    deadline = time.monotonic() + 10
    while True:
        try:
            path.unlink()
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str


@dataclass(frozen=True)
class DispatchBench:
    home: Path
    repo: Path
    worktree: Path
    launch: str

    @property
    def temp(self) -> Path:
        return self.worktree / ".legion" / "temp"

    def arguments(self, id: str, *, tool: str = "claude", worktree: Path | None = None, **options: Any) -> dict[str, Any]:
        root = self.worktree if worktree is None else worktree
        return {
            "id": id,
            "repo": str(self.repo),
            "worktree": str(root),
            "account": f"{tool}-a",
            "mode": "build",
            "brief": str(root / ".legion/temp/brief-é.md"),
            "report": str(root / f".legion/temp/{id}.md"),
            "task": TASK,
            **options,
        }

    @contextmanager
    def connect(self, command: list[str] | None = None) -> Iterator[Connection]:
        connection = Connection(self.home, command)
        try:
            connection.ready()
            yield connection
        finally:
            connection.close()

    def call(self, id: str, *, server: list[str] | None = None, thread: str | None = SESSION, connection: Connection | None = None, **options: Any) -> dict[str, Any]:
        # A caller that makes several calls passes one connection and skips a server start-up per call.
        if connection is not None:
            send_dispatch(connection, self.arguments(id, **options), 3, thread=thread)
            return connection.receive(3, timeout=25)["result"]
        with self.connect(server) as opened:
            return self.call(id, thread=thread, connection=opened, **options)

    def start(self, id: str, **options: Any) -> dict[str, Any]:
        result = self.call(id, **options)
        assert not result["isError"], result["content"]
        return result["structuredContent"]

    def admit(self, id: str, **options: Any) -> Receipt:
        return start(self.home, Request(**self.arguments(id, **options)), codex_thread=SESSION)

    def member_records(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in (self.temp / "starts").read_text(encoding="utf-8").splitlines()]

    def snapshots(self) -> list[Path]:
        return list(_home.run_folder(self.home).glob("attachments-*"))

    def refuse(self, id: str, reason: str, **options: Any) -> None:
        result = self.call(id, **options)
        assert result["isError"]
        assert reason in result["content"][0]["text"]

    def close_dispatch(self, id: str) -> dict[str, Any]:
        with self.connect() as connection:
            return close_dispatch(connection, id, 3)

    def fake_server(self, action: str, value: str) -> list[str]:
        return [sys.executable, str(Path(__file__).with_name("dispatch_fakes.py")), str(self.home), action, value]

    def cli(self, *args: str) -> list[str]:
        return [sys.executable, "-I", "-m", "legion.cli", "--home", str(self.home), *args]

    def wait(self, id: str, timeout: str = "15") -> Result:
        # In process with a short poll: the runner stays a real process, only the reader skips interpreter start-up.
        result = CliRunner().invoke(main, ["--home", str(self.home), "wait", id, "--timeout", timeout])
        return Result(result.exit_code, result.output)

    @contextmanager
    def held_dispatch(self, id: str, connection: Connection) -> Iterator[dict[str, Any]]:
        hold = self.temp / "hold"
        hold.touch()
        runner = None
        try:
            receipt = self.start(id, connection=connection)
            assert receipt["runner_pid"] is not None
            runner = psutil.Process(receipt["runner_pid"])
            yield receipt
        finally:
            hold.unlink()
            if runner is not None:
                # A terminal journal entry can precede process exit and Windows handle release.
                runner.wait(timeout=20)
                assert self.wait(id).returncode == 0

    def wait_for_start(self) -> None:
        self.wait_for_file(self.temp / "starts")

    def wait_for_file(self, path: Path) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if path.is_file():
                return
            time.sleep(0.02)
        pytest.fail(f"fake did not create {path}")


@pytest.fixture
def dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[DispatchBench]:
    home, repo, worktree = (tmp_path / name for name in ("home", "repo", "worktree-é"))
    repo.mkdir()
    git(repo, "init", "--quiet")
    (repo / ".gitignore").write_text("/.legion/temp/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "initial")
    git(repo, "worktree", "add", "-qb", "fixture", str(worktree))
    checkout = getattr(request, "param", None)
    if checkout is not None:
        home = (repo if checkout == "repo" else worktree) / ".legion/temp/home"
    fake = tmp_path / "tool.py"
    fake.write_text(
        "import json, os, stat, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "tool, *args = sys.argv[1:]\n"
        'if "app-server" in args or "--stdio" in args:\n'
        '    probe = Path(__file__).parent / "probe"\n'
        '    with (probe / "calls").open("a", encoding="utf-8") as log:\n'
        '        log.write(tool + "\\n")\n'
        '    if (probe / "hold-first").exists():\n'
        '        (probe / "hold-first").unlink()\n'
        '        (probe / "probing").touch()\n'
        '        while not (probe / "release").exists():\n'
        "            time.sleep(0.02)\n"
        '    fixture = probe / "reply.json"\n'
        "    if not fixture.exists():\n"
        "        raise SystemExit(1)\n"
        f"    sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        "    from limits_fake_cli import metadata\n"
        '    os.environ["LEGION_FAKE_LOG"] = str(probe)\n'
        "    raise SystemExit(metadata(tool, str(fixture)))\n"
        'temp = Path(".legion/temp")\n'
        'record = dict(args=args, cwd=str(Path.cwd()), stdin=sys.stdin.buffer.read().decode("utf-8"), '
        'role=os.environ.get("LEGION_ROLE"), task=os.environ.get("LEGION_TASK"), '
        'launch=os.environ.get("LEGION_LAUNCH_ID"), thread=os.environ.get("CODEX_THREAD_ID"))\n'
        f"{MEMBER_INBOX_RECORD}"
        'with (temp / "starts").open("a", encoding="utf-8") as starts:\n'
        '    starts.write(json.dumps(record) + "\\n")\n'
        "output = json.dumps(record)\n"
        f'print(json.dumps(dict(type="result", result=output, session_id={SESSION!r})) if tool == "claude" else output, flush=True)\n'
        f'print("session id: {SESSION}", file=sys.stderr, flush=True)\n'
        'for name, stream in (("emit-out", sys.stdout), ("emit-err", sys.stderr)):\n'
        "    if (temp / name).exists():\n"
        '        stream.write((temp / name).read_text(encoding="utf-8"))\n'
        "        stream.flush()\n"
        "for _ in range(1500):\n"
        '    if not (temp / "hold").exists():\n'
        "        break\n"
        "    time.sleep(0.02)\n"
        'if (temp / "dirty").exists():\n'
        '    Path("new-file").touch()\n'
        'if (temp / "attach").exists():\n'
        '    subprocess.run(["git", "switch", "--quiet", "fixture"], check=True)\n'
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
    monkeypatch.setattr(_wait, "POLL_SECONDS", 0.05)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("CODEX_THREAD_ID", SESSION)
    assert run(["--home", str(home), "lease", "take", "--repo", str(repo)]) == 0
    bench = DispatchBench(home, repo, worktree, launch)
    (tmp_path / "probe").mkdir()
    bench.temp.mkdir(parents=True, exist_ok=True)
    (bench.temp / "brief-é.md").write_bytes(BRIEF_TEXT.encode("utf-8"))
    yield bench
    (bench.temp / "hold").unlink(missing_ok=True)
    if (home / ".legion/dispatch.sqlite3").is_file():
        with sqlite3.connect(home / ".legion/dispatch.sqlite3") as db:
            active = db.execute("SELECT id FROM dispatches WHERE state = 'running'").fetchall()
        for (id,) in active:
            bench.wait(id, "12")


def send_dispatch(connection: Connection, arguments: dict[str, Any], request: int, *, thread: str | None = SESSION) -> None:
    params = {"name": "dispatch", "arguments": arguments}
    if thread is not None:
        params["_meta"] = {"threadId": thread}
    connection.send("tools/call", params, request)


def close_dispatch(connection: Connection, id: str, request: int, *, thread: str | None = SESSION) -> dict[str, Any]:
    params = {"name": "dispatch_close", "arguments": {"id": id}}
    if thread is not None:
        params["_meta"] = {"threadId": thread}
    connection.send("tools/call", params, request)
    return connection.receive(request)["result"]


@pytest.mark.parametrize("thread", [None, ""])
def test_mcp_dispatch_refuses_a_codex_call_without_thread_metadata(dispatch: DispatchBench, thread: str | None) -> None:
    dispatch.refuse("missing-thread", "the Codex thread of this call is unknown", thread=thread)
    assert not (dispatch.temp / "starts").exists()


@pytest.mark.parametrize("arguments", [{"expected_minutes": 0}, {"attachments": '["/input.txt"]'}, {"attachments": [{"path": "/input.txt"}]}])
def test_mcp_schema_refusal_creates_no_journal(dispatch: DispatchBench, arguments: dict[str, object]) -> None:
    dispatch.refuse("invalid", "Input validation error", **arguments)
    assert not _home.dispatch_journal(dispatch.home).exists()


def assert_attention_payload(payload: dict[str, Any], *, wait: list[str], collect: list[str]) -> None:
    if "error" in payload:
        assert payload["error"]
        assert payload == {"wait": [], "collect": [], "error": payload["error"]}
    else:
        assert payload == {"wait": wait, "collect": collect}


def test_mcp_dispatch_receipts_include_current_attention(dispatch: DispatchBench) -> None:
    with dispatch.connect() as connection:
        with dispatch.held_dispatch("first", connection) as first:
            assert not first["skip"]
            assert_attention_payload(first["attention"], wait=["first"], collect=[])
            replay = dispatch.start("first", connection=connection)
            assert replay["skip"]
            assert_attention_payload(replay["attention"], wait=["first"], collect=[])
        with dispatch.held_dispatch("second", connection) as fresh:
            assert not fresh["skip"]
            assert_attention_payload(fresh["attention"], wait=["second"], collect=["first"])


def test_dispatch_service_keeps_successful_receipt_when_process_observation_fails(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    (dispatch.temp / "hold").touch()

    def denied() -> None:
        raise psutil.AccessDenied

    monkeypatch.setattr(psutil, "process_iter", denied)
    receipt = start(dispatch.home, Request.model_validate(dispatch.arguments("first")), codex_thread=SESSION)
    assert receipt.id == "first"
    assert not receipt.skip
    assert receipt.attention["wait"] == ()
    assert receipt.attention["collect"] == ()
    assert receipt.attention.get("error")
    dispatch.wait_for_start()


def test_mcp_close_reconciles_and_remembers_closure(dispatch: DispatchBench) -> None:
    with dispatch.connect() as connection:
        unknown = close_dispatch(connection, "first", 3)
        assert unknown["isError"]
        assert "unknown dispatch first" in unknown["content"][0]["text"]
        (dispatch.temp / "hold").touch()
        send_dispatch(connection, dispatch.arguments("first"), 4)
        assert not connection.receive(4)["result"]["isError"]
        dispatch.wait_for_start()
        running = close_dispatch(connection, "first", 5)
        assert running["isError"]
        assert "dispatch first is still running" in running["content"][0]["text"]
        (dispatch.temp / "hold").unlink()
        assert dispatch.wait("first").returncode == 0
        for request, thread, reason in ((6, None, "thread of this call is unknown"), (7, "other-thread", "requires the overseer lease")):
            refused = close_dispatch(connection, "first", request, thread=thread)
            assert refused["isError"]
            assert reason in refused["content"][0]["text"]
        assert not close_dispatch(connection, "first", 8)["isError"]
        assert close_dispatch(connection, "first", 9)["content"][0]["text"] == "skip: dispatch first (already closed)"
    assert dispatch.wait("first").returncode == 0
    with dispatch.connect() as connection:
        assert dispatch.start("first", connection=connection)["skip"]


def test_mcp_close_refuses_starting_then_reconciles_an_expired_claim(dispatch: DispatchBench) -> None:
    dispatch.start("first", server=dispatch.fake_server("spawner", ""))
    result = dispatch.close_dispatch("first")
    assert result["isError"]
    assert "dispatch first is still starting" in result["content"][0]["text"]
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("UPDATE dispatches SET claim_by = 0 WHERE id = 'first'")
    assert not dispatch.close_dispatch("first")["isError"]
    result = dispatch.wait("first")
    assert result.returncode == 1
    assert "runner did not claim in time" in result.stdout


def test_mcp_dispatch_refuses_a_missing_account_executable(dispatch: DispatchBench) -> None:
    settings_path = _home.settings_path(dispatch.home)
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    Path(settings["agents"][0]["command"]).unlink()
    dispatch.refuse("first", "target needed: claude-a")
    assert dispatch.wait("first", "0").returncode == 2
    assert not _home.dispatch_journal(dispatch.home).exists()


@pytest.mark.parametrize("finishes_during_stop", [False, True], ids=["unregistered", "finishes-during-stop"])
def test_approved_update_force_stops_an_unregistered_runner_and_retires_its_worktree(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, finishes_during_stop: bool) -> None:
    ready = dispatch.temp / "unregistered-runner"
    release = dispatch.temp / "release"
    script = """
import os, sys, time
from pathlib import Path

ready, release, *finish_home = map(Path, sys.argv[1:])
marker = ready.with_suffix('.tmp')
marker.write_text(str(os.getpid()), encoding='utf-8')
marker.replace(ready)
while not release.exists():
    time.sleep(0.02)
if finish_home:
    from legion.services.dispatch import _journal

    _journal.finish(finish_home[0], "first", os.getpid(), "done", exit_code=0)
"""
    command = [sys.executable, "-c", script, str(ready), str(release)]
    if finishes_during_stop:
        command.append(str(dispatch.home))
    with subprocess.Popen(command) as barrier:
        try:
            dispatch.wait_for_file(ready)
            pid = int(ready.read_text(encoding="utf-8"))
            receipt = dispatch.start("first", server=dispatch.fake_server("spawner", f"started {pid}"))
            assert receipt["state"] == "starting"
            assert not (_home.run_folder(dispatch.home) / f"{pid}.pid").exists()
            if finishes_during_stop:
                assert _journal.claim(dispatch.home, "first", pid, psutil.Process(pid).create_time())

                def finish_runner(process: psutil.Process) -> None:
                    # Let the runner attempt its journal write during termination.
                    assert process.pid == pid
                    release.touch()
                    assert barrier.wait(timeout=5) == 0

                monkeypatch.setattr(psutil.Process, "terminate", finish_runner)
            source = dispatch.repo.parent / "source"
            root = Path(__file__).resolve().parents[3]
            for relative in (".claude-plugin/marketplace.json", "plugins/legion/tools.json", "plugins/legion/plugin.json"):
                dest = source / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / relative, dest)
            fake_bin = dispatch.repo.parent / "bin"
            write_shim(fake_bin, "uv", Path(__file__).with_name("fake_uv.py"))
            settings_path = _home.settings_path(dispatch.home)
            settings = settings_path.read_bytes()
            settings_path.unlink()
            try:
                with monkeypatch.context() as scoped:
                    only_on_path(scoped, fake_bin)
                    scoped.setenv("FAKE_UV_STATE", str(dispatch.temp / "fake-uv.json"))
                    scoped.setenv("UV_TOOL_BIN_DIR", str(fake_bin))
                    scoped.setattr(_stop_event, "WAIT_SECONDS", 0.5)
                    cli = ["--home", str(dispatch.home), "update", "--source", str(source)]
                    declined = CliRunner().invoke(main, cli, input="n\n")
                    assert declined.exit_code == 0, declined.output
                    assert "dispatch first" in declined.output.split("Apply?")[0]
                    assert barrier.poll() is None
                    approved = CliRunner().invoke(main, cli, input="y\n")
                    assert approved.exit_code == 0, approved.output
            finally:
                settings_path.write_bytes(settings)

            barrier.wait(timeout=5)
            result = dispatch.wait("first", "0")
            assert result.returncode == 3, result.stdout
            assert "stopped: first: force-stopped by legion update" in result.stdout
            dispatch.refuse("next", "is retired after stopped dispatch first")
        finally:
            release.touch()


def test_mcp_eof_leaves_the_runner_running(dispatch: DispatchBench) -> None:
    hold = dispatch.temp / "hold"
    hold.touch()
    with dispatch.connect() as connection:
        send_dispatch(connection, dispatch.arguments("disconnected"), 3)
        receipt = connection.receive(3, timeout=25)["result"]
        assert not receipt["isError"], receipt["content"]
        dispatch.wait_for_start()
        connection.eof()
        assert connection.process.wait(timeout=8) == 0
    assert dispatch.wait("disconnected", "0").returncode == 5
    hold.unlink()
    assert dispatch.wait("disconnected").returncode == 0


def test_mcp_cancelled_admission_can_be_retried_with_the_same_id(dispatch: DispatchBench) -> None:
    plan = dispatch.temp / "hold-plan.py"
    plan.write_text(
        "import json, sys, time\n"
        "from pathlib import Path\n"
        "request = json.load(sys.stdin)\n"
        "temp = Path('.legion/temp')\n"
        "(temp / 'planner-started').touch()\n"
        "while (temp / 'hold-plan').exists():\n"
        "    time.sleep(0.01)\n"
        "print(json.dumps(dict(args=[], stdin='brief', fallback=request['report'])))\n",
        encoding="utf-8",
    )
    barrier = dispatch.temp / "hold-plan"
    barrier.touch()
    with dispatch.connect(dispatch.fake_server("planner", str(plan))) as connection:
        arguments = dispatch.arguments("cancelled")
        send_dispatch(connection, arguments, 3)
        try:
            dispatch.wait_for_file(dispatch.temp / "planner-started")
            connection.send("notifications/cancelled", {"requestId": 3, "reason": "fixture cancellation"})
            assert connection.receive(3)["error"]["message"] == "Request cancelled"
        finally:
            barrier.unlink()
        # Collect first so this proves the cancelled admission started the runner.
        dispatch.wait_for_start()
        assert dispatch.wait("cancelled").returncode == 0
        send_dispatch(connection, arguments, 4)
        receipt = connection.receive(4)["result"]
        assert not receipt["isError"], receipt["content"]
        assert receipt["structuredContent"]["skip"]
    assert len((dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_dispatch_runs_each_tool_and_persists_evidence(dispatch: DispatchBench, tool: str) -> None:
    receipt = dispatch.start("first", expected_minutes=15, model="fixture-model", tool=tool)
    assert receipt["id"] == "first"
    assert receipt["tool"] == tool
    assert not receipt["skip"]
    assert receipt["limits"]["account"] == f"{tool}-a"
    result = dispatch.wait("first")
    assert result.returncode == 0, result.stdout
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
        request, launch, runner, started = db.execute("SELECT request, launch, runner_pid, runner_started FROM dispatches").fetchone()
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


def test_planner_receives_only_the_explicit_environment_and_utf8(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = tmp_path / "check-plan-é.py"
    plan.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        'request = json.loads(sys.stdin.buffer.read().decode("utf-8"))\n'
        'if sys.flags.utf8_mode != 1: raise SystemExit("planner Python must use UTF-8 mode")\n'
        'if "FIXTURE_PARENT_ONLY" in os.environ: raise SystemExit("planner inherited the caller environment")\n'
        'if not Path.cwd().samefile(request["worktree"]): raise SystemExit("planner ran outside its worktree")\n'
        'if not Path(request["brief"]).samefile(".legion/temp/brief-é.md"): raise SystemExit("planner received the wrong brief path")\n'
        'sys.stdout.buffer.write(json.dumps(dict(args=["modèle"], stdin="none", fallback=request["report"]), ensure_ascii=False).encode("utf-8"))\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("FIXTURE_PARENT_ONLY", "private")
    dispatch.start("isolation", tool="copilot", server=dispatch.fake_server("planner", str(plan)))
    assert dispatch.wait("isolation").returncode == 0
    assert json.loads((dispatch.temp / "starts").read_text(encoding="utf-8"))["args"] == ["modèle"]


def test_concurrent_repeat_and_changed_inputs(dispatch: DispatchBench) -> None:
    (dispatch.temp / "hold").touch()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(dispatch.start, ["same", "same"]))
    assert sorted(result["skip"] for result in results) == [False, True]
    (dispatch.temp / "hold").unlink()
    assert dispatch.wait("same").returncode == 0
    unlink_when_released(dispatch.temp / "brief-é.md")
    _home.settings_path(dispatch.home).unlink()
    with dispatch.connect() as connection:
        assert dispatch.start("same", connection=connection)["skip"]
        dispatch.refuse("same", "exists with other inputs", model="other", connection=connection)
    assert len((dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.parametrize(("mode", "tool"), [("build", "claude"), ("review", "copilot")])
def test_member_reads_private_attachment_copies(dispatch: DispatchBench, tmp_path: Path, mode: str, tool: str) -> None:
    binary = tmp_path / "binary.dat"
    spaced = tmp_path / "with spaces.txt"
    original = b"\x00\xff\x01private attachment sentinel"
    binary.write_bytes(original)
    spaced.write_bytes(b"note")
    commit = None
    if mode == "review":
        commit = git(dispatch.worktree, "rev-parse", "HEAD")
        git(dispatch.worktree, "checkout", "--quiet", "--detach", commit)
    receipt = dispatch.admit("first", tool=tool, mode=mode, commit=commit, attachments=[binary, spaced])
    binary.write_bytes(b"changed")
    spaced.unlink()
    assert dispatch.wait("first").returncode == 0
    (record,) = dispatch.member_records()
    assert record["task"] == str(dispatch.temp / "brief-é.md")
    assert record["stdin"] == (BRIEF_TEXT if mode == "build" else "")
    inbox = Path(record["inbox"])
    assert inbox.is_absolute()
    assert inbox.parent.parent == _home.run_folder(dispatch.home)
    assert not inbox.is_relative_to(dispatch.worktree)
    assert not inbox.is_relative_to(dispatch.repo)
    assert record["inbox_files"] == {"binary.dat": [original.hex(), False], "with spaces.txt": [b"note".hex(), False]}
    if os.name != "nt":
        assert record["inbox_mode"] == 0o555
        assert inbox.parent.stat().st_mode & 0o777 == 0o700
    assert binary.read_bytes() == b"changed"
    assert not git(dispatch.worktree, "status", "--porcelain", "--untracked-files=all")
    assert receipt.warning is None
    row = _journal.get(dispatch.home, "first")
    assert row is not None
    for output in (receipt.model_dump_json(), row["request"], row["launch"]):
        assert binary.name not in output
        assert str(tmp_path / "binary.dat") not in output
        assert "private attachment sentinel" not in output
    assert close_run(dispatch.home, "first", codex_thread=SESSION) == "closed: dispatch first"
    assert not inbox.parent.exists()


def test_concurrent_attachment_replay_survives_source_removal_and_close(dispatch: DispatchBench, tmp_path: Path) -> None:
    first, second = (tmp_path / name for name in ("first.txt", "second.txt"))
    first.touch()
    second.touch()
    hold = dispatch.temp / "hold"
    hold.touch()
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = [executor.submit(dispatch.admit, "same", attachments=sources) for sources in ([first, second], [second, first])]
            assert sorted(call.result().skip for call in pending) == [False, True]
        dispatch.wait_for_start()
        (snapshot,) = dispatch.snapshots()
        with pytest.raises(DispatchError, match="dispatch same is still running"):
            close_run(dispatch.home, "same", codex_thread=SESSION)
        assert snapshot.is_dir()
    finally:
        hold.unlink()
    assert dispatch.wait("same").returncode == 0
    first.unlink()
    second.unlink()
    assert dispatch.admit("same", attachments=[second, first]).skip
    with pytest.raises(DispatchError, match="exists with other inputs"):
        dispatch.admit("same", attachments=[first])
    assert close_run(dispatch.home, "same", codex_thread=SESSION) == "closed: dispatch same"
    assert close_run(dispatch.home, "same", codex_thread=SESSION) == "skip: dispatch same (already closed)"
    assert dispatch.admit("same", attachments=[first, second]).skip
    assert not dispatch.snapshots()
    assert len(dispatch.member_records()) == 1


def test_resume_has_only_the_new_attachment_snapshot(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source, retired = (tmp_path / name for name in ("input.txt", "previous.txt"))
    source.write_bytes(b"original")
    retired.touch()
    dispatch.admit("first", attachments=[source, retired])
    assert dispatch.wait("first").returncode == 0
    source.write_bytes(b"fresh")
    second_brief = dispatch.temp / "second-brief.md"
    second_brief.write_bytes(b"Read input.txt in LEGION_INBOX.")
    dispatch.admit("second", brief=second_brief, resume="first", attachments=[source])
    assert dispatch.wait("second").returncode == 0
    first, second = dispatch.member_records()
    assert first["inbox"] != second["inbox"]
    assert second["inbox_files"] == {"input.txt": [b"fresh".hex(), False]}
    assert (Path(first["inbox"]) / source.name).read_bytes() == b"original"
    monkeypatch.setenv("LEGION_INBOX", first["inbox"])
    third_brief = dispatch.temp / "third-brief.md"
    third_brief.write_bytes(b"This turn has no extra inputs.")
    dispatch.admit("third", brief=third_brief, resume="second")
    assert dispatch.wait("third").returncode == 0
    assert dispatch.member_records()[-1]["inbox"] is None
    row = _journal.get(dispatch.home, "third")
    assert row is not None
    assert "attachment_identity" not in json.loads(row["launch"])
    assert dispatch.admit("third", brief=third_brief, resume="second", attachments=[]).skip
    assert len(dispatch.snapshots()) == 2
    for id in ("first", "second", "third"):
        assert close_run(dispatch.home, id, codex_thread=SESSION) == f"closed: dispatch {id}"
    assert not dispatch.snapshots()


def test_attachment_size_warning_is_above_the_threshold(
    dispatch: DispatchBench,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 4)
    first, second = (tmp_path / name for name in ("movie.dat", "sound.dat"))
    first.write_bytes(b"abc")
    second.write_bytes(b"d")
    assert dispatch.admit("boundary", attachments=[first, second]).warning is None
    assert dispatch.wait("boundary").returncode == 0
    second.write_bytes(b"de")
    warning = "Warning: attachments exceed 4 bytes in total."
    with external_dispatch("slow-source", str(first)):
        assert dispatch.admit("over", attachments=[first, second]).warning == warning
    progress = capsys.readouterr().err.splitlines()
    assert "Copying attachments..." in progress
    assert "Still copying attachments..." in progress
    assert dispatch.wait("over").returncode == 0
    assert dispatch.member_records()[-1]["inbox_files"] == {"movie.dat": [b"abc".hex(), False], "sound.dat": [b"de".hex(), False]}
    assert dispatch.admit("over", attachments=[second, first]).warning == warning
    for id in ("boundary", "over"):
        close_run(dispatch.home, id, codex_thread=SESSION)


def attachment_symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        if sys.platform == "win32" and error.winerror == 1314:
            pytest.skip("Windows requires symlink privileges")
        raise


def invalid_attachment(folder: Path, first: Path, case: str) -> Path:
    if case in {"link", "dangling", "parent-link", "junction", "hardlink", "fifo", "casefold"}:
        special = folder / "special"
        if case in {"parent-link", "junction"}:
            target = folder / "parent-target.txt"
            target.touch()
            if case == "junction":
                if sys.platform != "win32":
                    pytest.skip("junctions are Windows reparse points")
                _winapi.CreateJunction(str(folder), str(special))
            else:
                attachment_symlink(special, folder, directory=True)
            return special / target.name
        if case in {"link", "dangling"}:
            attachment_symlink(special, first if case == "link" else folder / "absent")
        elif case == "hardlink":
            target = folder / "target"
            target.touch()
            special.hardlink_to(target)
        elif case == "fifo":
            if sys.platform == "win32":
                pytest.skip("FIFOs are POSIX special files")
            os.mkfifo(special)
        else:
            special.mkdir()
            special /= first.name.upper()
            special.touch()
        return special
    return {
        "relative": Path("relative.txt"),
        "missing": folder / "absent",
        "directory": folder,
        "traversal": folder / "child" / ".." / first.name,
        "stream": folder / "input.txt:stream",
        "device": Path(f"\\\\?\\{first}") if os.name == "nt" else folder / r"\??\C\input.txt",
        "reserved": folder / "LPT1.txt",
        "dot": folder / "bad.",
        "space": folder / "bad ",
        "long": folder / ("a" * 129),
        "unicode": folder / "é.txt",
        "duplicate": first,
    }[case]


@pytest.mark.parametrize(
    ("case", "message"),
    [
        *[
            (case, "must be a readable regular file at an absolute path without links")
            for case in (
                "relative",
                "missing",
                "directory",
                "hardlink",
                "link",
                "dangling",
                "parent-link",
                "junction",
                "fifo",
            )
        ],
        *[(case, "needs a portable file name and path") for case in ("traversal", "stream", "device", "reserved", "dot", "space", "long", "unicode")],
        ("duplicate", "repeats an inbox file name"),
        ("casefold", "repeats an inbox file name"),
    ],
)
def test_bad_attachment_refusal_cleans_the_partial_snapshot(
    dispatch: DispatchBench,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
    message: str,
) -> None:
    first = tmp_path / "private-source.txt"
    first.write_bytes(b"private attachment sentinel")
    invalid = invalid_attachment(tmp_path, first, case)
    with pytest.raises(DispatchError, match=rf"^Attachment 2 {message}\.$") as refused:
        dispatch.admit("bad", attachments=[first, invalid])
    assert not dispatch.snapshots()
    assert _journal.get(dispatch.home, "bad") is None
    assert not (dispatch.temp / "starts").exists()
    output = str(refused.value) + capsys.readouterr().err
    for private in (str(first), str(invalid), first.name, "private attachment sentinel"):
        assert private not in output


@pytest.mark.parametrize("action", ["deny-source", "replace-source"])
def test_attachment_has_to_open_as_the_checked_file(dispatch: DispatchBench, tmp_path: Path, action: str) -> None:
    first = tmp_path / "first.txt"
    first.touch()
    source = tmp_path / "private-source.txt"
    source.write_bytes(b"original")
    source.with_suffix(".replacement").write_bytes(b"replacement")
    with (
        external_dispatch(action, str(source)),
        pytest.raises(
            DispatchError,
            match=r"^Attachment 2 must be a readable regular file at an absolute path without links\.$",
        ),
    ):
        dispatch.admit("bad", attachments=[first, source])
    assert not dispatch.snapshots()
    assert _journal.get(dispatch.home, "bad") is None
    assert not (dispatch.temp / "starts").exists()


@pytest.mark.parametrize("dispatch", ["repo", "worktree"], indirect=True)
def test_attachment_home_must_be_outside_both_checkouts(dispatch: DispatchBench, tmp_path: Path) -> None:
    source = tmp_path / "extra.txt"
    source.touch()
    with pytest.raises(DispatchError, match=r"^Could not prepare the private attachment inbox outside the repository\.$"):
        dispatch.admit("internal", attachments=[source])
    assert not dispatch.snapshots()
    assert _journal.get(dispatch.home, "internal") is None


def test_start_failure_leaves_snapshot_for_terminal_close(dispatch: DispatchBench, tmp_path: Path) -> None:
    source = tmp_path / "input.txt"
    source.touch()
    with external_dispatch("spawner", "failed fake spawn failure"), pytest.raises(DispatchError, match="runner did not start: fake spawn failure"):
        dispatch.admit("failed", attachments=[source])
    assert dispatch.wait("failed").returncode == 1
    assert not (dispatch.temp / "starts").exists()
    (snapshot,) = dispatch.snapshots()
    assert (snapshot / "inbox/input.txt").is_file()
    assert dispatch.admit("failed", attachments=[source]).skip
    assert close_run(dispatch.home, "failed", codex_thread=SESSION) == "closed: dispatch failed"
    assert not snapshot.exists()


def test_attachment_snapshot_accepts_an_aliased_legion_home(dispatch: DispatchBench, tmp_path: Path) -> None:
    alias = tmp_path / "redirected-home"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(dispatch.home), str(alias))
    else:
        attachment_symlink(alias, dispatch.home, directory=True)
    source = tmp_path / "input.txt"
    source.write_bytes(b"attachment")
    try:
        start(alias, Request(**dispatch.arguments("aliased", attachments=[source])), codex_thread=SESSION)
        assert dispatch.wait("aliased").returncode == 0
        (snapshot,) = dispatch.snapshots()
        assert (snapshot / "inbox/input.txt").read_bytes() == b"attachment"
        assert close_run(alias, "aliased", codex_thread=SESSION) == "closed: dispatch aliased"
        assert not snapshot.exists()
    finally:
        if sys.platform == "win32":
            alias.rmdir()
        else:
            alias.unlink()


@pytest.mark.parametrize("component", ["inbox", "leaf", "hardlink", "subfolder", "absent"])
def test_attachment_close_leaves_replacement_links_and_unrelated_files_alone(dispatch: DispatchBench, tmp_path: Path, component: str) -> None:
    source = tmp_path / "input.txt"
    source.write_bytes(b"original")
    dispatch.admit("first", attachments=[source])
    assert dispatch.wait("first").returncode == 0
    (snapshot,) = dispatch.snapshots()
    inbox = snapshot / "inbox"
    saved = snapshot.with_name("saved-inbox")
    leaf = inbox / source.name
    leftover = inbox / "scratch" / "leftover.txt"
    if os.name != "nt":
        inbox.chmod(0o700)
    outside = tmp_path / "unrelated"
    outside.mkdir()
    target = outside / source.name
    target.write_bytes(b"unrelated")
    target.chmod(0o444)
    if component == "absent":
        leaf.chmod(0o600)
        leaf.unlink()
        inbox.rmdir()
        snapshot.rmdir()
    elif component == "inbox":
        inbox.rename(saved)
        if sys.platform == "win32":
            _winapi.CreateJunction(str(outside), str(inbox))
        else:
            attachment_symlink(inbox, outside, directory=True)
    elif component == "subfolder":
        leftover.parent.mkdir()
        leftover.write_bytes(b"keep")
    else:
        leaf.chmod(0o600)
        leaf.unlink()
        if component == "leaf":
            attachment_symlink(leaf, target)
        else:
            leaf.hardlink_to(target)
    can_close = component == "absent" or (component == "hardlink" and os.name != "nt")
    try:
        if can_close:
            assert close_run(dispatch.home, "first", codex_thread=SESSION) == "closed: dispatch first"
        else:
            with pytest.raises(DispatchError, match=r"Remove the leftover files in the run's attachment folder, then close again\.$"):
                close_run(dispatch.home, "first", codex_thread=SESSION)
        assert target.read_bytes() == b"unrelated"
        assert not target.stat().st_mode & stat.S_IWRITE
        if component == "subfolder":
            assert leftover.read_bytes() == b"keep"
    finally:
        if component == "inbox":
            if sys.platform == "win32":
                inbox.rmdir()
            else:
                inbox.unlink()
            saved.rename(inbox)
        elif component == "subfolder":
            leftover.unlink()
            leftover.parent.rmdir()
        elif component in ("leaf", "hardlink") and not can_close:
            # On Windows a hard link shares the read-only attribute with its target.
            if component == "hardlink":
                target.chmod(0o600)
            leaf.unlink()
        target.chmod(0o600)
    if not can_close:
        assert close_run(dispatch.home, "first", codex_thread=SESSION) == "closed: dispatch first"
    assert not snapshot.exists()


def codex_metadata(path: Path, used: float, reset: datetime | None, *, limit_id: str = "codex") -> None:
    primary = {"usedPercent": used, "resetsAt": reset.timestamp() if reset else None}
    path.write_text(
        json.dumps(
            {
                "initialize": {"result": {}},
                "account/read": {"result": {"account": {"type": "chatgpt", "email": "fixture@example.invalid"}}},
                "account/rateLimits/read": {"result": {"rateLimitsByLimitId": {limit_id: {"primary": primary}}}},
            }
        ),
        encoding="utf-8",
    )


def test_dispatch_refuses_a_stored_block_and_allows_the_account_after_reset(dispatch: DispatchBench) -> None:
    agent = configured_accounts(dispatch.home)[1]
    reset = datetime.now(UTC) + timedelta(hours=1)
    assert record_hit(dispatch.home, agent, time.time(), reset)
    probe = dispatch.home.parent / "probe"
    with dispatch.connect() as connection:
        dispatch.refuse("unauthorized", "requires the overseer lease", tool="codex", thread="other", connection=connection)
        dispatch.refuse("wrong-worktree", "builds run in a linked worktree", tool="codex", worktree=dispatch.repo, connection=connection)
        assert not (probe / "calls").exists()
        dispatch.refuse("blocked", limit_reached_line(agent.id, reset), tool="codex", connection=connection)
        assert not _home.dispatch_journal(dispatch.home).exists()
        assert not list(dispatch.temp.glob("blocked*"))
        assert active_block(dispatch.home, agent, now=reset.timestamp() - 0.001) == reset
        assert active_block(dispatch.home, agent, now=reset.timestamp()) is None
        # A replacement account has independent evidence. An observation before its expired reset is still historical.
        settings = _home.settings_path(dispatch.home)
        data = json.loads(settings.read_text(encoding="utf-8"))
        data["agents"][1]["configDir"] = str(dispatch.home / "replacement")
        settings.write_text(json.dumps(data), encoding="utf-8")
        agent = configured_accounts(dispatch.home)[1]
        assert record_hit(dispatch.home, agent, time.time() - 30, datetime.now(UTC) - timedelta(seconds=1))
        receipt = dispatch.start("expired", tool="codex", connection=connection)
    assert receipt["limits"]["state"] == "unknown"
    assert dispatch.wait("expired").returncode == 0


@pytest.mark.parametrize(("used", "dated", "limit_id", "refused"), [(100, True, "codex", True), (99.9, True, "codex", False), (100, False, "codex", False), (100, True, "other-model", False)])
def test_dispatch_uses_provider_precision_and_whole_account_scope(dispatch: DispatchBench, used: float, dated: bool, limit_id: str, refused: bool) -> None:
    probe = dispatch.home.parent / "probe"
    reset = datetime.now(UTC) + timedelta(hours=1) if dated else None
    codex_metadata(probe / "reply.json", used, reset, limit_id=limit_id)
    if refused:
        dispatch.refuse("quota", limit_reached_line("codex-a", reset), tool="codex", model="chosen-model")
        assert not _home.dispatch_journal(dispatch.home).exists()
        assert not list(dispatch.temp.glob("quota*"))
        assert not (dispatch.temp / "starts").exists()
    else:
        receipt = dispatch.start("quota", tool="codex", model="chosen-model")
        assert receipt["limits"]["state"] == "current"
        assert receipt["limits"]["rows"][0]["left"] == "0%"
        assert dispatch.wait("quota").returncode == 0
    assert (probe / "calls").read_text(encoding="utf-8").splitlines() == ["codex"]


@pytest.mark.parametrize("during_probe", ["hit", "replacement", "repeat"])
def test_dispatch_rechecks_admission_after_the_probe(dispatch: DispatchBench, during_probe: str) -> None:
    probe = dispatch.home.parent / "probe"
    reset = datetime.now(UTC) + timedelta(hours=1)
    codex_metadata(probe / "reply.json", 50, reset)
    (probe / "hold-first").touch()
    winner = None
    with dispatch.connect() as slow, dispatch.connect() as fast:
        send_dispatch(slow, dispatch.arguments("race", tool="codex"), 3)
        dispatch.wait_for_file(probe / "probing")
        try:
            if during_probe == "hit":
                agent = configured_accounts(dispatch.home)[1]
                assert record_hit(dispatch.home, agent, time.time(), reset)
            elif during_probe == "replacement":
                settings = _home.settings_path(dispatch.home)
                data = json.loads(settings.read_text(encoding="utf-8"))
                data["agents"][1]["configDir"] = str(dispatch.home / "replacement")
                settings.write_text(json.dumps(data), encoding="utf-8")
            else:
                winner = dispatch.start("race", tool="codex", connection=fast)
                codex_metadata(probe / "reply.json", 100, reset)
        finally:
            (probe / "release").touch()
        result = slow.receive(3)["result"]
    if during_probe == "repeat":
        assert winner is not None
        assert not result["isError"]
        replay = result["structuredContent"]
        assert replay["skip"]
        assert replay["limits"] == winner["limits"]
        assert dispatch.wait("race").returncode == 0
    else:
        assert result["isError"]
        line = limit_reached_line("codex-a", reset) if during_probe == "hit" else "account changed during admission"
        assert line in result["content"][0]["text"]
        assert not _home.dispatch_journal(dispatch.home).exists()
        assert not list(dispatch.temp.glob("race*"))


def test_dispatch_receipt_and_repeat_render_legacy_readings_as_history(dispatch: DispatchBench) -> None:
    path = dispatch.home / ".legion/temp/limits/claude-a.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    observed = time.time() - 28800
    rows = [{"window": "5h", "used": "50%", "left": "50%"}]
    path.write_text(json.dumps({"observed_at": observed, "rows": rows}), encoding="utf-8")
    receipt = dispatch.start("first")
    assert dispatch.wait("first").returncode == 0
    reading = receipt["limits"]
    assert (reading["state"], reading["observed_at"]) == ("historical", observed)
    assert (reading["rows"][0]["left"], reading["rows"][0]["last_seen_left"]) == ("unknown", "50%")
    legacy = {"account": reading["account"], "tool": reading["tool"], "running": reading["running"], "observed_at": observed, "rows": rows}
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("UPDATE dispatches SET launch = json_set(launch, '$.limits', json(?)) WHERE id = ?", (json.dumps(legacy), "first"))
    path.unlink()
    repeated = dispatch.start("first")
    assert repeated["skip"]
    assert repeated["limits"] == (reading | {"reason": None})


def test_spawn_identity_write_failure_keeps_the_started_and_repeat_receipts(dispatch: DispatchBench) -> None:
    dispatch.start("seed")
    assert dispatch.wait("seed").returncode == 0
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("CREATE TRIGGER deny_identity BEFORE UPDATE OF runner_started ON dispatches WHEN NEW.state = 'starting' BEGIN SELECT RAISE(ABORT, 'denied'); END")
    pid = os.getpid()
    receipt = dispatch.start("first", server=dispatch.fake_server("spawner", f"started {pid}"))
    assert receipt["runner_pid"] == pid
    assert not receipt["skip"]
    assert invoke(dispatch.cli("_dispatch-run", "first")).returncode == 0
    repeated = dispatch.start("first")
    assert repeated["skip"]
    assert repeated["state"] == "done"


def test_admission_refuses_in_order_without_creating_a_journal(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as changed:
        changed.setenv("LEGION_ROLE", "member")
        dispatch.refuse("member", "member")
    marker = stop_marker(dispatch.home, dispatch.launch)
    invalid_repo = dispatch.repo / "missing"
    log = dispatch.temp / "existing.md.log"
    with dispatch.connect() as connection:
        dispatch.refuse("thread", "lease", thread="other-thread", connection=connection)
        marker.touch()
        dispatch.refuse("stop", "stop", connection=connection)
        marker.unlink()
        dispatch.refuse("main", "builds run in a linked worktree", worktree=dispatch.repo, connection=connection)
        dispatch.refuse("non-git", f"{invalid_repo} is not a Git repository", repo=str(invalid_repo), connection=connection)
        log.write_bytes(b"untouched")
        dispatch.refuse("existing", "output exists", connection=connection)
    assert log.read_bytes() == b"untouched"
    assert not (dispatch.temp / "starts").exists()
    assert not _home.dispatch_journal(dispatch.home).exists()


def test_active_build_and_second_runner_then_resume(dispatch: DispatchBench) -> None:
    (dispatch.temp / "hold").touch()
    with dispatch.connect() as connection:
        assert dispatch.start("first", connection=connection)["state"] in {"starting", "running"}
        assert dispatch.wait("first", "0").returncode == 5
        dispatch.refuse("blocked", "first", connection=connection)
    dispatch.wait_for_start()
    second = invoke(dispatch.cli("_dispatch-run", "first"), timeout=10)
    assert second.returncode == 0
    assert "claim" in second.stderr
    (dispatch.temp / "hold").unlink()
    assert dispatch.wait("first").returncode == 0
    (dispatch.temp / "fail").touch()
    dispatch.start("resume", resume="first")
    result = dispatch.wait("resume")
    assert result.returncode == 1
    assert "exit 3" in result.stdout
    first, resumed = [json.loads(line) for line in (dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()]
    assert "--resume" not in first["args"]
    assert resumed["args"][-2:] == ["--resume", SESSION]


def test_resume_needs_the_same_account_id_even_when_the_folder_is_shared(dispatch: DispatchBench) -> None:
    settings = _home.settings_path(dispatch.home)
    data = json.loads(settings.read_text(encoding="utf-8"))
    first = next(agent for agent in data["agents"] if agent["id"] == "claude-a")
    data["agents"].append({**first, "id": "claude-b"})
    settings.write_text(json.dumps(data), encoding="utf-8")
    dispatch.start("first")
    assert dispatch.wait("first").returncode == 0
    dispatch.refuse("other", "cannot resume", account="claude-b", resume="first")
    assert not dispatch.start("same", resume="first")["skip"]
    assert dispatch.wait("same").returncode == 0


def test_resume_checks_the_selected_account_after_an_undated_hit(dispatch: DispatchBench) -> None:
    agent = configured_accounts(dispatch.home)[1]
    probe = dispatch.home.parent / "probe"
    with dispatch.connect() as connection:
        dispatch.start("first", tool="codex", connection=connection)
        assert dispatch.wait("first").returncode == 0
        assert record_hit(dispatch.home, agent, time.time(), None)
        receipt = dispatch.start("undated", tool="codex", resume="first", connection=connection)
        assert receipt["guest_check_pending"] is False
        assert receipt["limits"]["state"] == "unknown"
        assert receipt["limits"]["rows"][0]["status"] == "limit reached, resets unknown"
        assert dispatch.wait("undated").returncode == 0
        reset = datetime.now(UTC) + timedelta(hours=1)
        codex_metadata(probe / "reply.json", 100, reset)
        dispatch.refuse("dated", limit_reached_line(agent.id, reset), tool="codex", resume="undated", connection=connection)
    assert dispatch.wait("dated", "0").returncode == 2
    assert (probe / "calls").read_text(encoding="utf-8").splitlines() == ["codex"] * 3


def test_review_requires_frozen_checkout_and_reserves_its_outputs(dispatch: DispatchBench) -> None:
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    short_commit = commit[:12]
    with dispatch.connect() as connection:
        dispatch.refuse("attached", "clean, detached", commit=commit, mode="review", connection=connection)
        git(dispatch.worktree, "checkout", "--quiet", "--detach", commit)
        (dispatch.temp / "hold").touch()
        (dispatch.temp / "dirty").touch()
        dispatch.start("first", commit=short_commit, mode="review", connection=connection)
        assert dispatch.start("first", commit=short_commit, mode="review", connection=connection)["skip"]
        with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
            (launch,) = db.execute("SELECT launch FROM dispatches WHERE id = 'first'").fetchone()
        assert json.loads(launch)["commit"] == commit
        dispatch.refuse("collision", "output is reserved by an active dispatch", commit=commit, report=str(dispatch.temp / "first.md"), mode="review", connection=connection)
        dispatch.start("second", commit=commit, mode="review", connection=connection)
    (dispatch.temp / "hold").unlink()
    result = dispatch.wait("first")
    assert result.returncode == 0
    assert "checkout: changed" in result.stdout
    assert dispatch.wait("second").returncode == 0


def test_review_reports_an_attached_checkout_as_changed(dispatch: DispatchBench) -> None:
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    git(dispatch.worktree, "checkout", "--quiet", "--detach", commit)
    (dispatch.temp / "attach").touch()
    dispatch.start("reattached", mode="review", commit=commit)
    result = dispatch.wait("reattached")
    assert result.returncode == 0
    assert git(dispatch.worktree, "symbolic-ref", "--short", "HEAD") == "fixture"
    assert git(dispatch.worktree, "rev-parse", "HEAD") == commit
    assert not git(dispatch.worktree, "status", "--porcelain")
    assert "checkout: changed" in result.stdout


@pytest.mark.parametrize("kind", ["transfer", "update", "lost"])
def test_running_dispatch_stops_or_retires_its_worktree(dispatch: DispatchBench, kind: str) -> None:
    (dispatch.temp / "hold").touch()
    if kind == "lost":
        source = dispatch.home.parent / "input.txt"
        source.touch()
        dispatch.admit("first", attachments=[source])
        assert dispatch.snapshots()
    else:
        dispatch.start("first")
    dispatch.wait_for_start()
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        pid, started = db.execute("SELECT runner_pid, runner_started FROM dispatches").fetchone()
    runner = psutil.Process(pid)
    assert runner.create_time() == started
    if kind == "lost":
        runner.kill()
        runner.wait(timeout=8)
        (dispatch.temp / "hold").unlink()
        assert not dispatch.close_dispatch("first")["isError"]
        assert not dispatch.snapshots()
        result = dispatch.wait("first")
        assert result.returncode == 4
        assert "is retired" in result.stdout
        dispatch.refuse("retired", "retired after lost dispatch first")
    else:
        marker = stop_marker(dispatch.home, dispatch.launch) if kind == "transfer" else stop_path(dispatch.home)
        marker.touch()
        try:
            result = dispatch.wait("first")
            assert result.returncode == 3
            assert "stopped: first:" in result.stdout
        finally:
            marker.unlink()


@pytest.mark.parametrize("failure", ["open", "spawn"])
def test_failed_start_is_terminal_and_leaves_worktree_available(dispatch: DispatchBench, failure: str) -> None:
    server = dispatch.fake_server("deny-open", str(dispatch.temp / "first.md.log")) if failure == "open" else dispatch.fake_server("spawner", "failed fake spawn failure")
    reason = "output exists" if failure == "open" else "runner did not start: fake spawn failure"
    dispatch.refuse("first", reason, server=server)
    result = dispatch.wait("first")
    assert result.returncode == 1
    assert reason in result.stdout
    assert not (dispatch.temp / "starts").exists()
    assert not (dispatch.temp / "first.md.stdout.md").exists()
    assert not (dispatch.temp / "first.md.log").exists()
    dispatch.start("next", report=str(dispatch.temp / "first.md"))
    assert dispatch.wait("next").returncode == 0


@pytest.mark.parametrize("failure", ["expired", "account changed", "launcher error", "os error", "before-start stop"])
def test_runner_rechecks_its_reservation(
    dispatch: DispatchBench,
    failure: str,
) -> None:
    receipt_pid = os.getpid()
    dispatch.start("first", server=dispatch.fake_server("spawner", f"started {receipt_pid}"))
    assert dispatch.wait("first", "0").returncode == 5
    settings_file = _home.settings_path(dispatch.home)
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        assert db.execute("SELECT runner_pid FROM dispatches").fetchone() == (receipt_pid,)
    if failure == "expired":
        with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
            db.execute("UPDATE dispatches SET claim_by = 0, runner_pid = NULL, runner_started = NULL WHERE id = 'first'")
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


def test_admission_refuses_a_linked_temp_folder(dispatch: DispatchBench, tmp_path: Path) -> None:
    target = tmp_path / "outside"
    dispatch.temp.rename(target)
    if sys.platform == "win32":
        _winapi.CreateJunction(str(target), str(dispatch.temp))
    else:
        dispatch.temp.symlink_to(target, target_is_directory=True)
    try:
        dispatch.refuse("unsafe", "contains a link")
        assert sorted(path.name for path in target.iterdir()) == ["brief-é.md"]
    finally:
        if sys.platform == "win32":
            dispatch.temp.rmdir()
        else:
            dispatch.temp.unlink()


def test_admission_refuses_a_dangling_output(dispatch: DispatchBench) -> None:
    link = dispatch.temp / "unsafe.md.log"
    target = dispatch.temp / "missing"
    try:
        link.symlink_to(target)
    except OSError:
        if sys.platform != "win32":
            raise
        pytest.skip("Windows requires symlink privileges")
    dispatch.refuse("unsafe", "contains a link")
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
    dispatch.start("foundry", account="foundry-a", tool="copilot")
    result = dispatch.wait("foundry")
    assert result.returncode == 1
    assert "foundry sign-in needed: run az login, then dispatch again" in result.stdout
    [call] = (dispatch.temp / "az.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(call)["arguments"] == ACCESS_CALL.split()
    assert not (dispatch.temp / "copilot.jsonl").exists()


def write_workers(home: Path, identity: str) -> None:
    accounts = [{"id": id, "tool": id.split("-")[0], "worker": "build-box"} for id in ("claude-one", "claude-two", "codex-one")]
    file = home / ".legion" / "configuration" / "personalisation.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"schemaVersion": 1, "agents": accounts, "channels": [], "workers": [{"id": "build-box", "identity": identity}]}), encoding="utf-8")


def test_a_remote_fingerprint_binds_the_worker_identity_the_account_and_the_tool(tmp_path: Path) -> None:
    write_workers(tmp_path, "a" * 32)
    agents = {agent.id: agent for agent in configured_accounts(tmp_path)}
    prints = {name: fingerprint(tmp_path, agent) for name, agent in agents.items()}
    assert prints["claude-one"] == ["claude", None, "worker:" + "a" * 32 + ":claude-one"]
    # Two accounts of one tool on one worker never share a binding, so neither can resume the other's runs.
    assert len({tuple(value) for value in prints.values()}) == 3
    write_workers(tmp_path, "b" * 32)
    assert fingerprint(tmp_path, agents["claude-one"]) == ["claude", None, "worker:" + "b" * 32 + ":claude-one"]


@pytest.fixture
def remote_dispatch(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workers:
    command = shutil.which("git")
    assert command is not None
    write_workers(dispatch.home, "a" * 32)
    workers = Workers(tmp_path)
    only_on_path(monkeypatch, workers.bin, Path(command).parent)
    return workers


@pytest.mark.parametrize(("os_name", "root", "sep"), [("windows", r"C:\worker folder\remote", "\\"), ("linux", "/worker folder/remote", "/")])
def test_remote_admission_records_the_plan_and_repeats_without_ssh(dispatch: DispatchBench, remote_dispatch: Workers, os_name: str, root: str, sep: str) -> None:
    hello = {"protocol": EXCHANGE_PROTOCOL, "os": os_name, "root": root, "identity": "a" * 32}
    account = {"state": "ok", "tool": "codex"}
    remote_dispatch.add("build-box", legion=f"import json, sys\nprint(json.dumps({hello!r} if sys.argv[2] == 'hello' else {account!r}))\n")
    request = Request.model_validate(dispatch.arguments("remote", account="codex-one"))
    receipt = start(dispatch.home, request, codex_thread=SESSION)
    assert receipt.guest_check_pending
    assert not receipt.skip
    assert receipt.fallback == str(request.report) + ".last.md"
    row = _journal.get(dispatch.home, "remote")
    assert row is not None
    launch = json.loads(row["launch"])
    assert (launch["worker"], launch["identity"], launch["root"], launch["remote"]) == ("build-box", "a" * 32, root, "pending")
    assert (launch["commit"], launch["ref"]) == (git(dispatch.worktree, "rev-parse", "HEAD"), "refs/heads/fixture")
    assert launch["stdin"] is True
    token = launch["run_token"]
    assert len(token) == 32
    assert len(bytes.fromhex(token)) == 16
    args = launch["args"]
    run_folder = root + sep + token + sep
    assert args[args.index("-C") + 1] == run_folder + "repo"
    assert args[args.index("-o") + 1] == run_folder + sep.join(("out", "report.md.last.md"))
    calls = remote_dispatch.calls()
    assert len(calls) == 4
    operands = [argv[argv.index("--") + 4 :] for argv in remote_dispatch.remote_calls()]
    assert operands == [["hello", str(EXCHANGE_PROTOCOL)], ["account", str(EXCHANGE_PROTOCOL), "a" * 32, "codex-one"]]
    remote_dispatch.mark("down-build-box")
    assert start(dispatch.home, request, codex_thread=SESSION).skip
    assert remote_dispatch.calls() == calls


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("contained", "this repository runs Contained members; account codex-one runs on worker build-box."),
        ("lease", "dispatch requires the overseer lease"),
        ("update", "an update is running; try again after it"),
        ("transfer", "this Guardian launch is stopping"),
        ("resume", "cannot resume earlier"),
    ],
)
def test_remote_admission_checks_the_repository_before_ssh(dispatch: DispatchBench, remote_dispatch: Workers, case: str, reason: str) -> None:
    if case == "contained":
        project = dispatch.repo / ".legion/configuration/project.json"
        project.parent.mkdir(parents=True, exist_ok=True)
        project.write_text('{"schemaVersion":1,"securityLevel":"contained"}', encoding="utf-8")
    elif case == "update":
        stop_path(dispatch.home).touch()
    elif case == "transfer":
        stop_marker(dispatch.home, dispatch.launch).touch()
    request = Request.model_validate(dispatch.arguments("remote", account="codex-one", resume="earlier" if case == "resume" else None))
    with pytest.raises(DispatchError, match=reason):
        start(dispatch.home, request, codex_thread="other" if case == "lease" else SESSION)
    assert _journal.get(dispatch.home, "remote") is None
    assert remote_dispatch.calls() == []


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("config", "your SSH config sets SetEnv"),
        ("untrusted", "the host key is not trusted; check it yourself with ssh build-box"),
        ("down", "cannot connect over ssh; check Host build-box in your SSH config"),
        ("missing", "Legion is not on the PATH of SSH sessions there"),
        ("admin", "Legion does not run as an administrator on a worker; use a dedicated login."),
        ("protocol", f"exchange protocol {EXCHANGE_PROTOCOL} expected, worker speaks {EXCHANGE_PROTOCOL + 1}; update Legion on the side that is older."),
        ("unsupported", "the worker operating system is not supported"),
        ("identity", "now reaches a different machine or login"),
        ("identity-after-hello", "now reaches a different machine or login"),
        ("root", "invalid hello reply"),
        ("absent", "account codex-one on build-box is not ready; run legion add codex --id codex-one --worker build-box."),
        ("mismatch", "account codex-one on build-box is not ready"),
        ("wrong-tool", "account codex-one on build-box is not ready"),
        ("dirty", "needs a clean Git worktree"),
        ("blocked", "limit reached on codex-one"),
    ],
)
def test_remote_admission_refusals_leave_no_reservation(dispatch: DispatchBench, remote_dispatch: Workers, case: str, reason: str) -> None:
    hello = {"protocol": EXCHANGE_PROTOCOL, "os": "macos", "root": "/worker/remote", "identity": "a" * 32}
    account = {"state": "ok", "tool": "codex"}
    refusal = {
        "admin": "Legion does not run as an administrator on a worker; use a dedicated login.",
        "protocol": f"exchange protocol {EXCHANGE_PROTOCOL} expected, worker speaks {EXCHANGE_PROTOCOL + 1}; update Legion on the side that is older.",
        "unsupported": "this worker operating system is not supported",
    }.get(case)
    if case == "identity":
        hello["identity"] = "b" * 32
    if case == "root":
        hello["root"] = "relative"
    if case in ("absent", "mismatch"):
        account["state"] = case
    if case == "wrong-tool":
        account["tool"] = "claude"
    script = f"import json, sys\nprint(json.dumps({hello!r} if sys.argv[2] == 'hello' else {account!r}))\n"
    if refusal:
        script = f"print({refusal!r})\nraise SystemExit(2)\n"
    if case == "identity-after-hello":
        script = f"import json, sys\nif sys.argv[2] == 'hello':\n    print(json.dumps({hello!r}))\nelse:\n    print('worker identity does not match')\n    raise SystemExit(2)\n"
    remote_dispatch.add("build-box", legion=None if case == "missing" else script)
    if case in ("untrusted", "down"):
        remote_dispatch.mark(f"{case}-build-box")
    if case == "config":
        remote_dispatch.configure("build-box", "setenv TOKEN=synthetic-secret")
    if case == "dirty":
        (dispatch.worktree / "untracked").touch()
    if case == "blocked":
        agent = next(agent for agent in configured_accounts(dispatch.home) if agent.id == "codex-one")
        reset = datetime.now(UTC) + timedelta(hours=1)
        assert record_hit(dispatch.home, agent, time.time(), reset)
        reason = limit_reached_line(agent.id, reset)
    request = Request.model_validate(dispatch.arguments("remote", account="codex-one"))
    with pytest.raises(DispatchError) as refused:
        start(dispatch.home, request, codex_thread=SESSION)
    assert reason in str(refused.value)
    assert "synthetic-secret" not in str(refused.value)
    assert _journal.get(dispatch.home, "remote") is None
    if case == "config":
        assert remote_dispatch.remote_calls() == []
