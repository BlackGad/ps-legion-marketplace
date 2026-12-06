import hashlib
import json
import os
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
import pytest
from dispatch_fakes import reserve
from lease_fakes import write_lease
from ssh_fake import Workers

from legion.core import _home
from legion.core._exchange_archive import RESULT_LIMITS
from legion.core._launch_record import LAUNCH_ID
from legion.services.accounts._reading_files import reading_path
from legion.services.dispatch import _journal, _remote_run
from legion.services.limits import active_block, configured_accounts
from legion.services.workers._lifetime import administrator

pytestmark = pytest.mark.integration

ID = "task-1"
WORKER = "build-box"
IDENTITY = "a" * 32
TOKEN = "b" * 32
SESSION = "13131313-1313-1313-1313-131313131313"
HOST_LAUNCH = "c" * 32

# The fake Legion process reads state or sealed files from its own login's home.
WORKER_SCRIPT = """
import json, shutil, sys
from pathlib import Path
sys.path.pop(0)
from filelock import FileLock, Timeout
from legion.core._exchange_archive import RESULT_LIMITS, write_output_archive
from legion.services.dispatch import _journal
verb, protocol, identity, token = sys.argv[2:]
root = Path('.legion/run/remote')
assert protocol == '1' and identity == (root / 'identity').read_text().strip()
run = root / token
if verb == 'state':
    if (run / 'lease-to-replace').exists():
        lease = Path((run / 'lease-to-replace').read_text())
        with FileLock(lease.with_name('overseer.lock.takeover'), timeout=0):
            lease.write_text(lease.read_text().replace('c' * 32, 'e' * 32))
    if (run / 'collection-lock').exists():
        lock = FileLock((run / 'collection-lock').read_text())
        try:
            with lock.acquire(timeout=0):
                print('absent')
                sys.exit(0)
        except Timeout:
            pass
    print((run / 'fixture-state').read_text() if run.exists() else 'absent')
elif verb == 'result':
    write_output_archive(run / 'result', sys.stdout.buffer, RESULT_LIMITS)
elif verb == 'stop':
    print('sealed' if (run / 'result').is_dir() else 'unknown')
elif verb == 'discard':
    if run.exists():
        if (run / 'discard-journal').exists():
            home = Path((run / 'discard-journal').read_text())
            row = _journal.get(home, 'task-1')
            assert json.loads(row['launch'])['remote'] == 'abandon'
        shutil.rmtree(run)
        print('discarded')
    else:
        print('skip: worker run (already done)')
else:
    raise AssertionError(verb)
"""


@dataclass(frozen=True)
class Bench:
    home: Path
    output: Path
    workers: Workers
    run: Path

    def verbs(self) -> list[str]:
        return [call[call.index("--") + 4] for call in self.workers.remote_calls()]

    def state(self, value: str) -> None:
        self.run.mkdir(parents=True, exist_ok=True)
        (self.run / "fixture-state").write_text(value, encoding="ascii")

    def seal(self, **outcome: object) -> None:
        self.state("finished")
        folder = self.run / "result"
        folder.mkdir()
        artifacts = {"report.md": b"sealed report", "report.md.last.md": b"fallback", "stdout.tail": b"out", "stderr.tail": b"err"}
        for name, data in artifacts.items():
            (folder / name).write_bytes(data)
        metadata: dict[str, object] = {
            "exit": 0,
            "stopped": False,
            "session": SESSION,
            "hit": None,
            "ended": datetime.now(UTC).isoformat(),
            "artifacts": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in artifacts.items()},
        }
        (folder / "result.json").write_text(json.dumps(metadata | outcome), encoding="utf-8")

    def row(self) -> _journal.Row:
        row = _journal.get(self.home, ID)
        assert row is not None
        return row

    def claim(self, state: str) -> None:
        me = psutil.Process()
        assert _journal.claim(self.home, ID, me.pid, 1 if state == "lost" else me.create_time())
        if state == "lost":
            _journal.reconcile(self.home)
        elif state == "stopped":
            assert _journal.finish(self.home, ID, me.pid, "stopped", exit_code=None, reason="the member may still run")
        assert self.row()["state"] == state

    def collect(self, *, abandon: bool = False) -> str:
        return _remote_run.collect(self.home, ID, abandon=abandon, codex_thread=SESSION)


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    home = tmp_path / "host"
    output = home / "wt/.legion/temp"
    output.mkdir(parents=True)
    write_lease(home / "repo", launchId=HOST_LAUNCH, session=SESSION)
    monkeypatch.setenv(LAUNCH_ID, HOST_LAUNCH)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    assert reserve(
        home,
        launch={"worker": WORKER, "identity": IDENTITY, "run_token": TOKEN, "remote": "pending", "fingerprint": ["claude", None, f"worker:{IDENTITY}:claude-a"]},
    )
    workers = Workers(tmp_path)
    worker_home = workers.add(WORKER, legion=WORKER_SCRIPT)
    root = worker_home / ".legion/run/remote"
    root.mkdir(parents=True)
    (root / "identity").write_bytes(f"{IDENTITY}\n".encode("ascii"))
    workers.on_path(monkeypatch)
    return Bench(home, output, workers, root / TOKEN)


@pytest.mark.parametrize(("previous", "code", "expected"), [("lost", 0, "done"), ("lost", 7, "failed"), ("stopped", 0, "stopped")])
def test_late_collection_settles_a_sealed_result(bench: Bench, previous: str, code: int, expected: str) -> None:
    bench.claim(previous)
    bench.seal(exit=code)
    assert bench.collect() == f"collected: dispatch {ID}"
    row = bench.row()
    assert (row["state"], row["exit_code"], row["session_id"]) == (expected, code, SESSION if previous == "stopped" else None)
    assert ("collected later" in row["reason"]) == (previous == "lost")
    assert _journal.unsettled(bench.home) == []
    assert _journal.worktree_conflict(bench.home, "wt", "build") is None
    assert (bench.output / "report.md").read_bytes() == b"sealed report"
    assert (bench.output / "report.md.last.md").read_bytes() == b"fallback"
    assert (bench.output / "report.md.log.member-stdout").read_bytes() == b"out"
    assert (bench.output / "report.md.log.member-stderr").read_bytes() == b"err"
    assert bench.collect() == f"skip: dispatch {ID} (already collected)"
    assert bench.verbs() == ["state", "result", "discard"]


def test_cleanup_retry_discards_even_after_the_first_discard_removed_the_run(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    bench.workers.mark("drop-reply-discard")
    with pytest.raises(_remote_run.CollectError, match="cannot be reached") as caught:
        bench.collect()
    assert caught.value.exit_code == 4
    assert not bench.run.exists()
    assert bench.row()["state"] == "done"
    assert json.loads(bench.row()["launch"])["remote"] == "cleanup"

    (bench.workers.state / "drop-reply-discard").unlink()
    bench.workers.mark("drop-request-state")
    assert bench.collect() == f"skip: dispatch {ID} (already collected)"
    assert bench.verbs() == ["state", "result", "discard", "discard"]
    assert _journal.unsettled(bench.home) == []


@pytest.mark.parametrize(
    ("reply", "code", "message"),
    [
        ("down", 4, "worker build-box cannot be reached; try again later"),
        ("running 3", 5, "dispatch task-1 is still running on worker build-box; try again later"),
        ("absent", 1, "the outcome of dispatch task-1 on worker build-box cannot be known"),
        ("staged", 1, "the outcome of dispatch task-1 on worker build-box cannot be known"),
        ("unknown", 1, "the outcome of dispatch task-1 on worker build-box cannot be known"),
    ],
)
def test_late_collection_waits_for_a_sealed_result(bench: Bench, reply: str, code: int, message: str) -> None:
    bench.claim("lost")
    if reply == "down":
        bench.workers.mark(f"down-{WORKER}")
    elif reply != "absent":
        bench.state(reply)
    with pytest.raises(_remote_run.CollectError, match=message) as caught:
        bench.collect()
    assert caught.value.exit_code == code
    assert bench.verbs() == ["state"]
    assert _journal.worktree_conflict(bench.home, "wt", "build") == (ID, "pending")


def test_abandon_preserves_the_result_when_stop_reports_sealed(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    with pytest.raises(_remote_run.CollectError, match=rf"^dispatch {ID} has a result ready; run legion collect {ID}$"):
        bench.collect(abandon=True)
    assert bench.verbs() == ["stop"]
    assert _journal.worktree_conflict(bench.home, "wt", "build") == (ID, "pending")
    assert bench.collect() == f"collected: dispatch {ID}"


def test_abandon_records_the_decision_before_retrying_discard(bench: Bench) -> None:
    bench.claim("lost")
    bench.state("unknown")
    (bench.run / "discard-journal").write_text(str(bench.home), encoding="utf-8")
    bench.workers.mark("drop-reply-discard")
    assert bench.collect(abandon=True) == f"abandoned: dispatch {ID}; remote cleanup not confirmed"
    assert not bench.run.exists()
    assert json.loads(bench.row()["launch"])["remote"] == "abandon"
    (bench.workers.state / "drop-reply-discard").unlink()

    assert bench.collect() == f"abandoned: dispatch {ID}; remote cleanup done"
    assert bench.collect() == f"skip: dispatch {ID} (already abandoned)"
    assert bench.verbs().count("discard") == 2


def test_a_result_sealed_after_an_unconfirmed_abandon_can_still_be_collected(bench: Bench) -> None:
    bench.claim("lost")
    bench.state("unknown")
    bench.workers.mark("drop-request-discard")
    assert bench.collect(abandon=True) == f"abandoned: dispatch {ID}; remote cleanup not confirmed"
    bench.seal()
    (bench.workers.state / "drop-request-discard").unlink()

    with pytest.raises(_remote_run.CollectError, match=f"has a result ready; run legion collect {ID}"):
        bench.collect(abandon=True)
    assert bench.collect() == f"collected: dispatch {ID}"
    assert (bench.output / "report.md").read_bytes() == b"sealed report"


def test_a_cleared_pre_staging_failure_reports_failed(bench: Bench) -> None:
    _journal.fail_unclaimed(bench.home, ID, "the host never staged the run")
    assert bench.collect() == f"skip: dispatch {ID} (failed)"
    assert bench.verbs() == []


def test_collection_rechecks_the_lease_after_worker_state(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    path = write_lease(bench.home / "repo", launchId=HOST_LAUNCH, session=SESSION)
    (bench.run / "lease-to-replace").write_text(str(path), encoding="utf-8")

    with pytest.raises(_journal.DispatchError, match="collect requires the overseer lease for the repository"):
        bench.collect()

    assert bench.verbs() == ["state"]
    assert not list(bench.output.iterdir())
    assert _journal.worktree_conflict(bench.home, "wt", "build") == (ID, "pending")


def test_worker_state_is_queried_with_the_dispatch_lock_held(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    lock = _home.run_folder(bench.home) / f"collect-{hashlib.sha256(ID.encode()).hexdigest()}.lock"
    (bench.run / "collection-lock").write_text(str(lock), encoding="utf-8")

    assert bench.collect() == f"collected: dispatch {ID}"
    assert bench.verbs() == ["state", "result", "discard"]


def test_oversized_wire_result_leaves_the_run_pending(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    size = sum(RESULT_LIMITS.values()) + 2 * tarfile.RECORDSIZE
    (bench.workers.state / "extra-result-bytes").write_text(str(size), encoding="ascii")

    with pytest.raises(_journal.DispatchError, match="result archive exceeds the transfer limit"):
        bench.collect()

    assert bench.verbs() == ["state", "result"]
    assert not list(bench.output.iterdir())
    assert _journal.worktree_conflict(bench.home, "wt", "build") == (ID, "pending")


@pytest.mark.parametrize("code", [-(2**63) - 1, 2**63, True, "0", None])
def test_invalid_result_exit_is_refused_before_publication(bench: Bench, code: object) -> None:
    bench.claim("lost")
    bench.seal(exit=code)

    with pytest.raises(_journal.DispatchError, match="the worker result has invalid outcome fields"):
        bench.collect()

    assert bench.verbs() == ["state", "result"]
    assert not list(bench.output.iterdir())
    assert _journal.worktree_conflict(bench.home, "wt", "build") == (ID, "pending")


@pytest.mark.parametrize(
    ("marker", "cleanup", "verbs"),
    [
        (None, "remote cleanup done", ["stop", "discard"]),
        (f"down-{WORKER}", "remote cleanup not confirmed", ["stop"]),
    ],
)
def test_abandon_releases_the_worktree_even_when_cleanup_cannot_be_confirmed(bench: Bench, marker: str | None, cleanup: str, verbs: list[str]) -> None:
    bench.claim("lost")
    bench.state("unknown")
    if marker:
        bench.workers.mark(marker)
    assert bench.collect(abandon=True) == f"abandoned: dispatch {ID}; {cleanup}"
    assert bench.verbs() == verbs
    row = bench.row()
    assert row["state"] == "lost"
    assert row["reason"].endswith(f"abandoned by the owner; {cleanup}")
    assert _journal.worktree_conflict(bench.home, "wt", "build") is None
    assert _journal.reserved_outputs(bench.home) == set()


@pytest.mark.parametrize("identity", [IDENTITY, "d" * 32], ids=["admitted-worker", "different-worker"])
def test_a_late_quota_hit_belongs_to_the_admitted_identity(bench: Bench, identity: str) -> None:
    bench.claim("lost")
    settings = _home.settings_path(bench.home)
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps({"schemaVersion": 1, "agents": [{"id": "claude-a", "tool": "claude", "worker": WORKER}], "channels": [], "workers": [{"id": WORKER, "identity": identity}]}),
        encoding="utf-8",
    )
    reset = datetime.now(UTC) + timedelta(hours=1)
    bench.seal(hit=reset.isoformat())
    assert bench.collect() == f"collected: dispatch {ID}"
    assert bench.row()["state"] == "failed"
    assert "limit reached on claude-a" in bench.row()["reason"]
    (agent,) = configured_accounts(bench.home)
    assert active_block(bench.home, agent) == (reset if identity == IDENTITY else None)


def test_evidence_write_failure_keeps_matching_quota_hit_retryable(bench: Bench) -> None:
    bench.claim("lost")
    settings = _home.settings_path(bench.home)
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps({"schemaVersion": 1, "agents": [{"id": "claude-a", "tool": "claude", "worker": WORKER}], "channels": [], "workers": [{"id": WORKER, "identity": IDENTITY}]}),
        encoding="utf-8",
    )
    binding = hashlib.sha256(f"worker:{IDENTITY}:claude-a:claude".encode()).hexdigest()
    evidence = reading_path(bench.home, binding)
    evidence.mkdir(parents=True)
    reset = datetime.now(UTC) + timedelta(hours=1)
    bench.seal(hit=reset.isoformat())

    with pytest.raises(_journal.DispatchError, match=rf"could not record the limit hit for dispatch {ID}; collection is still pending"):
        bench.collect()
    assert bench.verbs() == ["state", "result"]
    assert _journal.worktree_conflict(bench.home, "wt", "build") == (ID, "pending")
    assert not list(bench.output.iterdir())

    evidence.rmdir()
    assert bench.collect() == f"collected: dispatch {ID}"
    (agent,) = configured_accounts(bench.home)
    assert active_block(bench.home, agent) == reset


def test_collect_checks_the_codex_lease_before_any_ssh(bench: Bench) -> None:
    bench.claim("lost")
    for abandon in (False, True):
        with pytest.raises(_journal.DispatchError, match="collect requires the overseer lease for the repository"):
            _remote_run.collect(bench.home, ID, abandon=abandon, codex_thread="other-thread")
    assert bench.workers.calls() == []


def test_collect_leaves_an_active_runner_in_charge(bench: Bench) -> None:
    bench.claim("running")
    for abandon in (False, True):
        with pytest.raises(_remote_run.CollectError, match="is still running") as caught:
            bench.collect(abandon=abandon)
        assert caught.value.exit_code == 5
    assert bench.workers.calls() == []


@pytest.mark.parametrize("session", [SESSION, "invalid-session"])
def test_the_runner_can_collect_and_only_keeps_uuid_sessions(bench: Bench, session: str) -> None:
    bench.claim("running")
    bench.seal(session=session)
    assert _remote_run.collect_result(bench.home, ID, runner_pid=os.getpid()) == f"collected: dispatch {ID}"
    assert bench.row()["session_id"] == (SESSION if session == SESSION else None)
    assert bench.verbs() == ["result", "discard"]


def test_collection_over_ssh_reads_the_real_worker_entry(bench: Bench) -> None:
    if administrator():
        pytest.skip("the worker entry requires an unprivileged login")
    bench.claim("lost")
    bench.seal()
    worker_home = bench.run.parents[3]
    (worker_home.parent / "legion.py").write_text("import sys\nsys.path.pop(0)\nfrom legion.cli import main\nmain()\n", encoding="ascii")
    assert bench.collect() == f"collected: dispatch {ID}"
    assert bench.row()["state"] == "done"
    assert not bench.run.exists()
    assert (bench.output / "report.md").read_bytes() == b"sealed report"
