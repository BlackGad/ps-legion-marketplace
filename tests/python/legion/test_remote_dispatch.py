import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import psutil
import pytest
from dispatch_fakes import reserve
from lease_fakes import write_lease
from mcp_protocol_fake import Connection
from ssh_fake import Workers, windows_executable

from legion.core import _home, _stop_event
from legion.core._launch_record import LAUNCH_ID
from legion.services.dispatch import (
    Request,
    _attachments,
    _contained_git,
    _journal,
    _remote_run,
    progress,
    run_dispatch,
    start,
    wait,
)
from legion.services.workers._lifetime import administrator

ID = "task-1"
WORKER = "build-box"
ACCOUNT = "claude-a"
IDENTITY = "a" * 32
TOKEN = "b" * 32
HOST_LAUNCH = "c" * 32
SESSION = "13131313-1313-1313-1313-131313131313"

WORKER_CLI = "import sys\nsys.path.pop(0)\nfrom legion.cli import main\nmain()\n"
MEMBER = """
import json, os, subprocess, sys, time
from pathlib import Path

if '--no-session-persistence' in sys.argv:
    home = Path(os.environ['CLAUDE_CONFIG_DIR'])
    for line in sys.stdin:
        request = json.loads(line)
        if request['request_id'] == 'initialize':
            response = {'account': {'email': 'fixture@example.invalid', 'subscriptionType': 'pro'}}
        else:
            response = {'cached': False, 'five_hour': {'utilization': 100 if (home / 'blocked').exists() else 40,
                                                        'resets_at': time.time() + 3600}}
        print(json.dumps({'type': 'control_response', 'response': {'subtype': 'success',
                         'request_id': request['request_id'], 'response': response}}), flush=True)
    sys.exit(0)

root = Path(os.environ['LEGION_TASK']).parent
attachment = Path(os.environ['LEGION_INBOX'], 'attachment.txt')
source = attachment.read_text(encoding='utf-8')
assert subprocess.check_output(['git', 'rev-list', '--count', 'HEAD']).strip() == b'1'
print('member output', flush=True)
if 'hold' in sys.argv:
    deadline = time.monotonic() + 70
    while not (root / 'release').exists():
        if time.monotonic() >= deadline:
            sys.exit('fixture member did not receive stop or release')
        time.sleep(0.05)
(root / 'out' / 'report.md').write_text(sys.stdin.read() + source, encoding='utf-8')
Path('result.txt').write_text(source, encoding='utf-8')
subprocess.run(['git', 'add', 'result.txt'], check=True)
subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                '-c', 'core.hooksPath=/dev/null', 'commit', '-qm', 'member result'], check=True)
"""


@pytest.mark.parametrize("reply", [None, "staged", "absent", "unknown", "running 4", "running 3"])
def test_silence_expires_without_a_new_heartbeat(reply: str | None) -> None:
    assert _remote_run.silence_deadline(reply, 4, 900, 899) == ("waiting", 4, 900)
    assert _remote_run.silence_deadline(reply, 4, 900, 900) == ("lost", 4, 900)


def test_supervisor_death_before_the_first_heartbeat_waits_for_the_deadline() -> None:
    assert _remote_run.silence_deadline("unknown", 0, 900, 899) == ("waiting", 0, 900)
    assert _remote_run.silence_deadline("unknown", 0, 900, 900) == ("lost", 0, 900)


def test_finished_beats_the_deadline_and_only_an_advance_renews_it() -> None:
    assert _remote_run.silence_deadline("finished", 0, 900, 901) == ("finished", 0, 900)
    assert _remote_run.silence_deadline("running 1", 0, 900, 60) == ("waiting", 1, 960)


def test_advancing_heartbeats_keep_a_long_run_alive() -> None:
    counter, deadline = 0, 900.0
    for beat in range(1, 121):
        now = beat * 60
        status, counter, deadline = _remote_run.silence_deadline(f"running {beat}", counter, deadline, now)
        assert (status, counter, deadline) == ("waiting", beat, now + 900)


@dataclass(frozen=True)
class Bench:
    home: Path
    worker_home: Path
    workers: Workers

    @property
    def run(self) -> Path:
        return _home.run_folder(self.worker_home) / "remote" / TOKEN

    @property
    def remote(self) -> _remote_run.RemoteRun:
        return _remote_run.RemoteRun(WORKER, IDENTITY, TOKEN)

    def row(self) -> _journal.Row:
        row = _journal.get(self.home, ID)
        assert row is not None
        return row

    def verbs(self) -> list[str]:
        return [call[call.index("--") + 4] for call in self.workers.remote_calls()]

    def reserve(self, *args: str) -> None:
        worktree = self.home / "wt"
        target = _contained_git.capture(worktree)
        attachment = self.home / "attachment.txt"
        attachment.write_text("attachment contents", encoding="utf-8")
        with _attachments.stage(self.home, self.home / "repo", worktree, [attachment]) as snapshot:
            assert reserve(
                self.home,
                launch_id=HOST_LAUNCH,
                launch={
                    "worker": WORKER,
                    "identity": IDENTITY,
                    "run_token": TOKEN,
                    "remote": "pending",
                    "fingerprint": ["claude", None, f"worker:{IDENTITY}:{ACCOUNT}"],
                    "launch_id": HOST_LAUNCH,
                    "commit": target.commit,
                    "ref": target.ref,
                    "args": list(args),
                    "stdin": "brief",
                    **snapshot.metadata,
                },
            )
            snapshot.reserved = True

    def collect(self) -> str:
        return _remote_run.collect(self.home, ID, codex_thread=SESSION)

    def wait_for(self, path: Path, text: str = "") -> None:
        deadline = time.monotonic() + 30
        while not path.exists() or (text and text.encode() not in path.read_bytes()):
            if time.monotonic() >= deadline:
                pytest.fail(f"{path.name} did not arrive; calls {self.verbs()}, state {self.remote.state()}")
            time.sleep(0.05)


@pytest.fixture
def bench(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bench]:
    if administrator():
        pytest.skip("worker success requires an unelevated login")
    # Git on Windows needs room for the private import path, including the settlement directory's hash.
    tmp_path = tmp_path_factory.mktemp("r")
    git = shutil.which("git")
    assert git is not None
    home = tmp_path / "host"
    repo = home / "repo"
    output = home / "wt/.legion/temp"
    repo.mkdir(parents=True)
    repo_git = [git, "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    subprocess.run([*repo_git, "init", "-q"], check=True)
    (repo / ".gitignore").write_text(".legion/temp/\n", encoding="ascii")
    subprocess.run([*repo_git, "add", ".gitignore"], check=True)
    subprocess.run([*repo_git, "commit", "-qm", "before admission"], check=True)
    subprocess.run([*repo_git, "commit", "--allow-empty", "-qm", "admitted commit"], check=True)
    subprocess.run([*repo_git, "worktree", "add", "-qb", "fixture-build", str(home / "wt")], check=True)
    output.mkdir(parents=True)
    (output / "brief.md").write_text("brief contents + ", encoding="utf-8")
    write_lease(home / "repo", launchId=HOST_LAUNCH, session=SESSION)
    monkeypatch.setenv(LAUNCH_ID, HOST_LAUNCH)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)

    workers = Workers(tmp_path)
    worker_home = workers.add(WORKER, legion=WORKER_CLI, path=(Path(git).parent,))
    worker_root = _home.run_folder(worker_home) / "remote"
    worker_root.mkdir(parents=True)
    (worker_root / "identity").write_bytes(f"{IDENTITY}\n".encode("ascii"))
    (worker_home / ".legion/agents" / ACCOUNT).mkdir(parents=True)
    for root, placement in [(home, {"worker": WORKER}), (worker_home, {"configDir": f"~/.legion/agents/{ACCOUNT}"})]:
        settings = _home.settings_path(root)
        settings.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schemaVersion": 1, "agents": [{"id": ACCOUNT, "tool": "claude", **placement}], "channels": []}
        if root == home:
            payload["workers"] = [{"id": WORKER, "identity": IDENTITY}]
        settings.write_text(json.dumps(payload), encoding="utf-8")
    binary = worker_home.parent / "bin"
    script = worker_home.parent / "member.py"
    script.write_text(MEMBER, encoding="utf-8")
    if sys.platform == "win32":
        windows_executable(binary / "claude.exe", [sys.executable, str(script)])
    else:
        executable = binary / "claude"
        executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(script)])} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
    parent_path = os.environ["PATH"]
    workers.on_path(monkeypatch)
    monkeypatch.setenv("PATH", os.pathsep.join([str(workers.bin), parent_path]))
    bench = Bench(home, worker_home, workers)
    try:
        yield bench
    finally:
        if (bench.run / "started").exists() and not (bench.run / "result").exists():
            for marker in workers.state.glob("drop-request-*"):
                marker.unlink()
            bench.remote.stop()
        if workers.failure_log.exists():
            pytest.fail(workers.failure_log.read_text(encoding="utf-8"), pytrace=False)


@pytest.mark.integration
@pytest.mark.parametrize("cache_writable", [True, False], ids=["saved", "unsaved"])
def test_limit_probe_blocks_before_staging(bench: Bench, cache_writable: bool) -> None:
    (bench.worker_home / ".legion/agents" / ACCOUNT / "blocked").touch()
    bench.reserve()
    if not cache_writable:
        # A file where the cache directory should be prevents saving without affecting the journal.
        cache = bench.home / ".legion/temp/limits"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.touch()
    assert run_dispatch(bench.home, ID) == 1
    assert bench.verbs() == ["probe"]
    assert "limit reached on claude-a" in bench.row()["reason"]
    assert bench.row()["state"] == "failed"
    assert _journal.unsettled(bench.home) == []


@pytest.mark.integration
def test_failed_stage_keeps_cleanup_without_starting(bench: Bench) -> None:
    bench.workers.mark("drop-reply-stage")
    bench.reserve()
    assert run_dispatch(bench.home, ID) == 1
    assert bench.verbs() == ["probe", "stage"]
    assert bench.row()["state"] == "failed"
    assert bench.row()["reason"] == "worker build-box: the member did not start"
    assert json.loads(bench.row()["launch"])["remote"] == "cleanup"
    assert bench.collect() == f"skip: dispatch {ID} (failed)"
    assert bench.verbs() == ["probe", "stage", "discard"]
    assert _journal.unsettled(bench.home) == []
    assert not bench.run.exists()


@pytest.mark.integration
def test_lost_start_request_is_not_retried(bench: Bench) -> None:
    bench.workers.mark("drop-request-start")
    bench.reserve()
    clock = iter([0.0, 900.0])
    assert run_dispatch(bench.home, ID, monotonic=lambda: next(clock)) == 0
    assert bench.verbs() == ["probe", "stage", "start"]
    assert bench.remote.state() == "staged"
    assert wait(bench.home, ID, 0).lines[0].startswith(f"lost: {ID}: no heartbeat from worker build-box since ")
    assert json.loads(bench.row()["launch"])["remote"] == "pending"


@pytest.mark.integration
def test_lost_start_reply_still_imports_checked_commit_and_attachment(bench: Bench) -> None:
    bench.workers.mark("drop-reply-start")
    worktree = bench.home / "wt"
    temp = worktree / ".legion/temp"
    attachment = bench.home / "attachment.txt"
    attachment.write_text("attachment contents", encoding="utf-8")
    request = Request(
        id=ID,
        repo=bench.home / "repo",
        worktree=worktree,
        brief=temp / "brief.md",
        report=temp / "report.md",
        task="Build with an attachment",
        account=ACCOUNT,
        mode="build",
        attachments=[attachment],
    )
    receipt = start(bench.home, request, codex_thread=SESSION)
    assert receipt.guest_check_pending
    assert receipt.runner_pid is not None
    try:
        assert json.loads(bench.row()["launch"])["stdin"] == "brief"
        outcome = wait(bench.home, ID, 60)
        assert outcome.code == 0, outcome.lines
    finally:
        # The detached runner may still hold fixture directories after recording its outcome.
        with suppress(psutil.NoSuchProcess):
            psutil.Process(receipt.runner_pid).wait(timeout=5)
    assert bench.verbs()[:5] == ["hello", "account", "probe", "stage", "start"]
    assert bench.verbs().count("start") == 1
    assert bench.verbs()[-2:] == ["result", "discard"]
    assert bench.row()["state"] == "done"
    assert _journal.unsettled(bench.home) == []
    assert (bench.home / "wt/result.txt").read_text(encoding="utf-8") == "attachment contents"
    assert (bench.home / "wt/.legion/temp/report.md").read_text(encoding="utf-8") == "brief contents + attachment contents"
    assert _contained_git.capture(bench.home / "wt").commit != json.loads(bench.row()["launch"])["commit"]


@pytest.mark.integration
def test_silent_run_can_be_collected_later(bench: Bench) -> None:
    bench.workers.mark("drop-request-state")
    bench.reserve("hold")
    now = time.monotonic()
    clock = iter([now, now, now + 900])
    assert run_dispatch(bench.home, ID, monotonic=lambda: next(clock)) == 0
    assert bench.row()["state"] == "lost"
    assert json.loads(bench.row()["launch"])["remote"] == "pending"
    assert not (bench.home / "wt/result.txt").exists()
    (bench.workers.state / "drop-request-state").unlink()
    bench.wait_for(bench.run / "progress.log", "member output")
    heartbeat = bench.run / "heartbeat"
    reply = bench.remote.state()
    assert reply.startswith("running ")
    # A jump in the worker's wall clock leaves the counter used by the host unchanged.
    wall_time = time.time()
    for stamp in (wall_time + 3600, wall_time - 3600):
        os.utime(heartbeat, (stamp, stamp))
        assert bench.remote.state() == reply
    (bench.run / "release").touch()
    bench.wait_for(bench.run / "result/result.json")
    assert bench.collect() == f"collected: dispatch {ID}"
    assert bench.row()["state"] == "done"
    assert bench.row()["session_id"] is None
    assert "collected later" in bench.row()["reason"]
    assert _journal.unsettled(bench.home) == []


def test_state_deadline_applies_before_checking_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workers = Workers(tmp_path)
    workers.add(WORKER)
    workers.on_path(monkeypatch)
    remote = _remote_run.RemoteRun(WORKER, IDENTITY, TOKEN)
    with pytest.raises(_remote_run.CollectError, match="SSH deadline"):
        remote.state(deadline=time.monotonic() - 1)
    assert workers.calls() == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ("b'skipped 2 bytes\\n' + b'\\xef\\xbf\\xbd' * (64 * 1024)", None),
        ("b'member output only\\n'", "invalid progress reply"),
        ("b'skipped -1 bytes\\nmember output'", "invalid progress reply"),
        ("b'skipped 0 bytes\\n' + b'x' * (256 * 1024)", "progress reply exceeds the transfer limit"),
    ],
)
def test_progress_reply_is_bounded_and_framed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str, error: str | None) -> None:
    workers = Workers(tmp_path)
    workers.add(WORKER, legion=f"import sys\nsys.stdout.buffer.write({payload})\n")
    workers.on_path(monkeypatch)
    remote = _remote_run.RemoteRun(WORKER, IDENTITY, TOKEN)
    if error is None:
        assert remote.progress() == "skipped 2 bytes\n" + "\ufffd" * (64 * 1024)
    else:
        with pytest.raises(_remote_run.CollectError, match=error):
            remote.progress()


@pytest.mark.integration
@pytest.mark.parametrize("sealed", [True, False], ids=["sealed", "unknown"])
def test_stop_collects_only_when_the_worker_confirms_the_seal(bench: Bench, sealed: bool) -> None:
    bench.reserve("hold")
    if not sealed:
        bench.workers.mark("drop-request-start")
    with ThreadPoolExecutor(max_workers=1) as executor:
        runner = executor.submit(run_dispatch, bench.home, ID)
        try:
            if sealed:
                bench.wait_for(bench.run / "progress.log", "member output")
                expected = "skipped 0 bytes\nmember output" + os.linesep
                assert progress(bench.home, ID) == expected
                connection = Connection(bench.home)
                try:
                    connection.ready()
                    connection.send("tools/call", {"name": "progress", "arguments": {"id": ID}}, request=3)
                    payload = connection.receive(3)["result"]
                    assert payload["content"][0]["text"] == expected
                finally:
                    connection.close()
            else:
                bench.wait_for(bench.workers.state / "calls.jsonl", '"start"')
                assert bench.remote.state() == "staged"
        finally:
            _stop_event.raise_stop(bench.home)
        assert runner.result(timeout=50) == 0
    row = bench.row()
    assert row["state"] == "stopped"
    assert bench.verbs().count("stop") == 1
    assert ("result" in bench.verbs()) == sealed
    assert json.loads(row["launch"]).get("remote") == (None if sealed else "pending")
    if not sealed:
        assert row["reason"] == "the member may still run on worker build-box; legion collect task-1 settles it"
