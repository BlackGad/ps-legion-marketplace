import json
import os
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import anyio
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from waiting import eventually

from legion.core import _process, _stop_event
from legion.core._home import repo_key, resolve_directory
from legion.core._launch_record import GuardianLaunch, launch_path, publish_handoff
from legion.mcp._bridge import JsonObject
from legion.mcp.server import build, call
from legion.services.channels import _inbox, _overseer
from legion.services.repository import _repository

CODE = "b" * 32
REFUSAL = {"state": "refused", "message": "No matching desktop launch. Run Legion again."}


@pytest.fixture
def pending(tmp_path: Path) -> Iterator[GuardianLaunch]:
    repo = tmp_path / "repo"
    repo.mkdir()
    launch = GuardianLaunch("codex", "owner", "a" * 32, "guardian-a", repo, "")
    with _stop_event.registered(tmp_path, account=(launch.tool, launch.account), launch_id=launch.launch_id, guardian=launch.guardian, repo=repo_key(repo)):
        write_pending(tmp_path, launch)
        yield launch


def write_pending(home: Path, launch: GuardianLaunch, code: str = CODE, *, expired: bool = False) -> None:
    launcher = _process.process_started_at(os.getpid())
    assert launcher is not None
    now = datetime.now(UTC)
    opened = now - timedelta(minutes=6) if expired else now
    publish_handoff(
        home,
        launch,
        {
            "launcherPid": os.getpid(),
            "launcherStartedAt": launcher.isoformat(),
            "openedAt": opened.isoformat(),
            "expiresAt": (opened + timedelta(minutes=5)).isoformat(),
            "claimDigest": sha256(code.encode()).hexdigest(),
        },
    )


@pytest.fixture
def processes(monkeypatch: pytest.MonkeyPatch) -> dict[int, _process.ProcessInfo | None]:
    actual = _process.process_info
    current = actual(os.getpid())
    assert current is not None
    now = current.started_at
    table: dict[int, _process.ProcessInfo | None] = {
        10: _process.ProcessInfo(10, 0, "fixture-engine", now - timedelta(hours=1)),
        11: _process.ProcessInfo(11, 0, "other-engine", now - timedelta(hours=1)),
        12: _process.ProcessInfo(12, 10, "uv.exe", now - timedelta(seconds=1)),
        os.getpid(): _process.ProcessInfo(os.getpid(), 12, "python.exe", now),
    }
    monkeypatch.setattr(_process, "process_info", lambda pid: table[pid] if pid in table else actual(pid))
    return table


def test_native_claim_and_guardian_tools_survive_mcp_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pending: GuardianLaunch, processes: dict[int, _process.ProcessInfo | None]) -> None:
    monkeypatch.chdir(pending.repo)
    monkeypatch.setattr(_repository, "git", lambda *_args, **_kwargs: str(pending.repo))
    _inbox.send(pending.guardian, "Fixture", "Message for the bound session", tmp_path)

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path, stdio=True)) as session:
            malformed = await session.call_tool("bind_overseer", {"code": [CODE]})
            assert malformed.structuredContent == REFUSAL
            assert CODE not in malformed.model_dump_json()
            bound = await session.call_tool("bind_overseer", {"code": CODE})
            assert bound.structuredContent == {"state": "bound", "guardian": pending.guardian}
            assert CODE not in bound.model_dump_json()
            assert pending.launch_id not in bound.model_dump_json()
            replay = await session.call_tool("bind_overseer", {"code": CODE})
            assert replay.structuredContent == REFUSAL

        monkeypatch.setenv("LEGION_LAUNCH_ID", pending.launch_id)
        with pytest.raises(_repository.RepositoryError, match="through Legion"):
            _repository.require_guardian(pending.repo, tmp_path)
        with pytest.raises(_repository.RepositoryError, match="through Legion"):
            _repository.require_registered_guardian(tmp_path, "inbox")
        assert (await call(tmp_path, "inbox", lambda _: {})).error is not None

        async with create_connected_server_and_client_session(build(tmp_path, stdio=True)) as session:
            context = await session.call_tool("context", {"max_tokens": 0})
            assert not context.isError
            assert pending.guardian in context.model_dump_json()
            inbox = await session.call_tool("inbox", {})
            assert not inbox.isError
            assert "Message for the bound session" in inbox.model_dump_json()
            for reply in (context, inbox):
                assert pending.launch_id not in reply.model_dump_json()
            wrapper = processes[12]
            assert wrapper is not None
            processes[12] = replace(wrapper, parent_pid=11)
            assert (await session.call_tool("inbox", {})).isError

    anyio.run(check)


@pytest.mark.parametrize("blocked", ["shell", "broken", "LEGION_ROLE", "LEGION_TASK"])
def test_native_bind_requires_live_nonshell_ancestry_and_refuses_members(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pending: GuardianLaunch, processes: dict[int, _process.ProcessInfo | None], blocked: str
) -> None:
    monkeypatch.chdir(pending.repo)
    wrapper = processes[12]
    assert wrapper is not None
    if blocked == "shell":
        processes[12] = replace(wrapper, name="sh")
    elif blocked == "broken":
        processes[12] = None
    else:
        monkeypatch.setenv(blocked, "member")

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path, stdio=True)) as session:
            result = await session.call_tool("bind_overseer", {"code": CODE})
            assert result.structuredContent == REFUSAL
            assert (await session.call_tool("inbox", {})).isError

    anyio.run(check)


@pytest.mark.parametrize("invalid", ["wrong code", "expired", "wrong repo", "mixed receipt", "wrong account"])
def test_claim_refuses_invalid_pending_launch(tmp_path: Path, pending: GuardianLaunch, processes: dict[int, _process.ProcessInfo | None], invalid: str) -> None:
    engine = processes[10]
    assert engine is not None
    if invalid == "expired":
        write_pending(tmp_path, pending, expired=True)
    path = launch_path(tmp_path, pending.launch_id)
    if invalid in {"mixed receipt", "wrong account"}:
        record = json.loads(path.read_bytes())
        if invalid == "mixed receipt":
            record["handoff"]["enginePid"] = engine.pid
        else:
            record["account"] = "other"
        path.write_text(json.dumps(record), encoding="utf-8")
    before = path.read_bytes()
    assert _stop_event.claim_handoff(tmp_path, tmp_path if invalid == "wrong repo" else pending.repo, engine, "c" * 32 if invalid == "wrong code" else CODE) is None
    assert path.read_bytes() == before


def test_simultaneous_claims_consume_code_once_and_resolve_repo_alias(tmp_path: Path, pending: GuardianLaunch, processes: dict[int, _process.ProcessInfo | None]) -> None:
    one, two = processes[10], processes[11]
    assert one is not None
    assert two is not None
    (pending.repo / "sub").mkdir()
    alias = pending.repo / "sub" / ".."
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda engine: _stop_event.claim_handoff(tmp_path, alias, engine, CODE), (one, two)))
    matches = [_stop_event.lookup_handoff(tmp_path, alias, engine) for engine in (one, two)]
    assert matches == replies
    assert sum(item is not None for item in replies) == 1
    bound = json.loads(launch_path(tmp_path, pending.launch_id).read_bytes())["handoff"]
    assert bound.keys() == {"launcherPid", "launcherStartedAt", "enginePid", "engineStartedAt"}


def test_bound_engine_cannot_claim_another_guardian(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pending: GuardianLaunch, processes: dict[int, _process.ProcessInfo | None]) -> None:
    one, two = processes[10], processes[11]
    assert one is not None
    assert two is not None
    assert _stop_event.claim_handoff(tmp_path, pending.repo, one, CODE) is not None
    peer = replace(pending, guardian="guardian-b", launch_id="d" * 32)
    other_code = "e" * 32
    write_pending(tmp_path, peer, other_code)
    # Supply a second live registration without a second process in this unit test.
    registered = _stop_event.guardian_registration

    def registration(home: Path, identifier: str, *, account: str | None = None) -> tuple[object, str, str, str] | None:
        evidence = registered(home, pending.launch_id if identifier == peer.launch_id else identifier, account=account)
        return (evidence[0], peer.tool, peer.guardian, repo_key(peer.repo)) if evidence and identifier == peer.launch_id else evidence

    monkeypatch.setattr(_stop_event, "guardian_registration", registration)
    assert _stop_event.claim_handoff(tmp_path, peer.repo, one, other_code) is None
    assert _stop_event.claim_handoff(tmp_path, peer.repo, two, other_code) is not None
    assert _stop_event.lookup_handoff(tmp_path, peer.repo, two) is not None


@pytest.mark.parametrize("lost", ["engine pid reused", "launcher died", "launcher pid reused", "stop requested"])
def test_bound_receipt_requires_both_original_live_processes(tmp_path: Path, pending: GuardianLaunch, processes: dict[int, _process.ProcessInfo | None], lost: str) -> None:
    engine, launcher = processes[10], processes[os.getpid()]
    assert engine is not None
    assert launcher is not None
    assert _stop_event.claim_handoff(tmp_path, pending.repo, engine, CODE) is not None
    reuse = timedelta(microseconds=1) if _process.WINDOWS else timedelta(seconds=2)
    if lost == "engine pid reused":
        processes[10] = replace(engine, started_at=engine.started_at + reuse)
    elif lost == "launcher died":
        processes[os.getpid()] = None
    elif lost == "launcher pid reused":
        processes[os.getpid()] = replace(launcher, started_at=launcher.started_at + reuse)
    else:
        _stop_event.raise_stop(tmp_path)
    assert _stop_event.lookup_handoff(tmp_path, pending.repo, engine) is None
    assert launch_path(tmp_path, pending.launch_id).is_file()


def test_shell_bridge_cannot_bind(tmp_path: Path) -> None:
    def arguments(_schema: JsonObject) -> JsonObject:
        raise AssertionError("The shell bridge should refuse before reading the code.")

    answer = anyio.run(call, tmp_path, "bind_overseer", arguments)
    assert answer.error == {"code": "refused", "message": "No matching desktop launch. Run Legion again."}


@pytest.mark.parametrize(("action", "status"), [("stop", 0), ("interrupt", 130), ("failed open", 1)])
def test_waiting_launcher_cleans_up_without_disclosing_details(tmp_path: Path, capsys: pytest.CaptureFixture[str], action: str, status: int) -> None:
    launch = GuardianLaunch("fixture", "owner", "a" * 32, "guardian-a", tmp_path, "")

    def open_session(_repo: Path, code: str) -> None:
        if action == "stop":
            _stop_event.raise_stop(tmp_path)
        elif action == "interrupt":
            raise KeyboardInterrupt
        else:
            raise ValueError(f"Private opener detail: {code} {launch.launch_id}")

    with _stop_event.registered(tmp_path, account=(launch.tool, launch.account), launch_id=launch.launch_id, guardian=launch.guardian, repo=repo_key(tmp_path)):
        assert _overseer.run_handoff(tmp_path, launch, open_session) == status
        assert not launch_path(tmp_path, launch.launch_id).exists()
    out, err = capsys.readouterr()
    assert "Waiting for the session" in out
    assert launch.launch_id not in out + err
    assert "Private opener detail" not in out + err


@pytest.mark.integration
def test_launcher_waits_for_a_real_bound_process(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    launch_id = "a" * 32
    script = """
import re
import sys
from pathlib import Path
from legion.core._home import repo_key
from legion.core._launch_record import GuardianLaunch
from legion.core._process import process_info
from legion.core._stop_event import claim_handoff, registered
from legion.services.channels._overseer import run_handoff

home, repo, launch_id, pid = sys.argv[1:]
home, repo = Path(home), Path(repo)
launch = GuardianLaunch('fixture', 'owner', launch_id, 'guardian-a', repo, '')

def opener(folder, code):
    engine = process_info(int(pid))
    if folder != repo or not re.fullmatch('[0-9a-f]{32}', code) or engine is None or claim_handoff(home, folder, engine, code) is None:
        raise ValueError('fixture claim failed')

with registered(home, account=(launch.tool, launch.account), launch_id=launch_id, guardian=launch.guardian, repo=repo_key(repo)):
    sys.exit(run_handoff(home, launch, opener))
"""
    with (
        subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"], stdin=subprocess.PIPE) as engine,
        subprocess.Popen([sys.executable, "-c", script, str(tmp_path), str(resolve_directory(repo)), launch_id, str(engine.pid)], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as launcher,
    ):
        try:
            identity = _process.process_info(engine.pid)
            assert identity is not None
            eventually(lambda: _stop_event.lookup_handoff(tmp_path, repo, identity), "live bound receipt")
            assert launcher.poll() is None  # wait-ok: the receipt is bound and the engine is alive
            assert engine.stdin is not None
            engine.stdin.close()
            eventually(lambda: launcher.poll() is not None, "launcher to exit after the engine")
            out, error = launcher.communicate()
            assert launcher.returncode == 0
            assert b"Legion launch ended." in out
            assert not error
            assert launch_id.encode() not in out
            assert not launch_path(tmp_path, launch_id).exists()
        finally:
            if launcher.poll() is None:  # wait-ok: only end the fixture process while it is still running
                launcher.kill()
            if engine.poll() is None:  # wait-ok: only end the fixture process while it is still running
                engine.kill()
