import hashlib
import io
import json
import os
import sys
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import IO

import pytest
from dispatch_fakes import reserve
from test_contained_git import commit_result, git, stage
from test_contained_git import worktree as worktree_fixture

from legion.core import _exchange_archive, _stop_event
from legion.services.dispatch import (
    _attachments,
    _contained_git,
    _exchange,
    _journal,
)

LAUNCH_ID = "a" * 32
worktree = worktree_fixture


def result_archive(**files: bytes) -> bytes:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as outgoing:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            outgoing.addfile(entry, io.BytesIO(content))
    return archive.getvalue()


def sealed_result(**artifacts: bytes) -> bytes:
    manifest = {name: {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()} for name, content in artifacts.items()}
    return result_archive(**artifacts, **{"result.json": json.dumps({"artifacts": manifest}).encode()})


def test_read_result_checks_artifact_hash_and_uses_a_fresh_private_folder(tmp_path: Path) -> None:
    report = b"result"
    manifest = json.dumps({"artifacts": {"report.md": {"size": len(report), "sha256": hashlib.sha256(report).hexdigest()}}}).encode()
    with (
        pytest.raises(_journal.DispatchError, match="does not match"),
        _exchange.read_result(tmp_path, io.BytesIO(result_archive(**{"report.md": b"forged", "result.json": manifest})), require_manifest=True),
    ):
        pytest.fail("the changed report must not escape validation")
    archive = result_archive(**{"report.md": report, "result.json": manifest})
    with _exchange.read_result(tmp_path, io.BytesIO(archive), require_manifest=True) as first:
        assert (first.folder / "report.md").read_bytes() == report
        assert first.metadata == json.loads(manifest)
        with _exchange.read_result(tmp_path, io.BytesIO(archive), require_manifest=True) as second:
            assert first.folder != second.folder
    assert not list(tmp_path.iterdir())


def test_publish_file_creates_once_and_refuses_other_bytes(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "report.md"
    source.write_bytes(b"report")
    id = "test-result"
    _exchange.publish_file(source, destination, root=tmp_path, id=id)
    before = destination.stat()
    _exchange.publish_file(source, destination, root=tmp_path, id=id)
    after = destination.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    source.write_bytes(b"other")
    with pytest.raises(_journal.DispatchError, match=f"already exists with other content; move it aside, then legion collect {id}"):
        _exchange.publish_file(source, destination, root=tmp_path, id=id)
    assert destination.read_bytes() == b"report"


def test_settle_retries_through_publication_and_discard(tmp_path: Path) -> None:
    id = "test-result"
    assert reserve(tmp_path, id, launch={"worker": "worker-a", "remote": "pending"})
    assert _journal.claim(tmp_path, id, os.getpid(), 1)
    dest = tmp_path / "wt/.legion/temp"
    dest.mkdir(parents=True)
    archive = sealed_result(**{"report.md": b"report", "report.md.last.md": b"fallback", "stdout.tail": b"member stdout", "stderr.tail": b"member stderr"})
    calls = []

    def receive(stream: IO[bytes]) -> None:
        calls.append("receive")
        stream.write(archive)

    def record(result: _exchange.Result) -> bool:
        assert result.metadata is not None
        calls.append("record")
        return _journal.finish(tmp_path, id, os.getpid(), "done", exit_code=0, remote_cleanup=True)

    def discard() -> None:
        calls.append("discard")
        if calls.count("discard") == 1:
            raise ConnectionError("discard reply lost")

    def should_import(_result: _exchange.Result) -> bool:
        if calls == ["receive"]:
            raise ConnectionError("interrupted after reading")
        return False

    def settle() -> str:
        return _exchange.settle(tmp_path, id, receive=receive, should_import=should_import, record=record, discard=discard)

    with pytest.raises(ConnectionError, match="interrupted after reading"):
        settle()
    assert not list(dest.iterdir())

    (dest / "report.md.last.md").write_bytes(b"owner's file")
    with pytest.raises(_journal.DispatchError, match="other content"):
        settle()
    assert calls == ["receive", "receive"]
    assert (dest / "report.md").read_bytes() == b"report"
    assert _journal.unsettled(tmp_path) == [id]

    (dest / "report.md.last.md").unlink()
    with pytest.raises(ConnectionError, match="discard reply lost"):
        settle()
    row = _journal.get(tmp_path, id)
    assert row is not None
    assert row["state"] == "done"
    assert json.loads(row["launch"])["remote"] == "cleanup"
    settle()
    assert settle() == f"skip: dispatch {id} (already collected)"
    assert calls == ["receive", "receive", "receive", "record", "discard", "discard"]
    assert (dest / "report.md.last.md").read_bytes() == b"fallback"
    assert (dest / "report.md.log.member-stdout").read_bytes() == b"member stdout"
    assert (dest / "report.md.log.member-stderr").read_bytes() == b"member stderr"
    assert _journal.unsettled(tmp_path) == []


def test_settle_refuses_a_concurrent_attempt_before_accessing_the_result(tmp_path: Path) -> None:
    id = "test-result"
    assert reserve(tmp_path, id, launch={"worker": "worker-a", "remote": "pending"})
    receiving, release = threading.Event(), threading.Event()

    def receive(_stream: IO[bytes]) -> None:
        receiving.set()
        assert release.wait(10)
        raise ConnectionError("transfer interrupted")

    def settle() -> str:
        return _exchange.settle(tmp_path, id, receive=receive, should_import=lambda _: False, record=lambda _: pytest.fail("recorded"), discard=lambda: pytest.fail("discarded"))

    with ThreadPoolExecutor(max_workers=1) as executor:
        attempt = executor.submit(settle)
        try:
            assert receiving.wait(10)
            with pytest.raises(_journal.DispatchError, match=f"dispatch {id} is being collected"):
                settle()
        finally:
            release.set()
        with pytest.raises(ConnectionError, match="transfer interrupted"):
            attempt.result()


@pytest.mark.integration
def test_build_settlement_recovers_from_an_interrupted_checkout_and_a_recording_failure(worktree: Path) -> None:
    home = worktree.parent
    repo = home / "source repo"
    dispatched = home / "wt"
    git(repo, "worktree", "move", str(worktree), str(dispatched))
    worktree = dispatched
    target, exchange, guest = stage(worktree)
    tip = commit_result(guest)
    bundle = exchange.out / "result.bundle"
    git(guest, *_contained_git.result_bundle_args(target.commit, str(bundle)))
    git(worktree, "fetch", "--no-write-fetch-head", str(bundle), _contained_git.RESULT_REF)

    id = "test-result"
    assert reserve(home, id, repo=repo, launch={"worker": "worker-a", "remote": "pending", "commit": target.commit, "ref": target.ref})
    assert _journal.claim(home, id, os.getpid(), 1)
    archive = sealed_result(**{"result.bundle": bundle.read_bytes(), "report.md": b"report"})
    attempts, discards = [], []

    def receive(stream: IO[bytes]) -> None:
        stream.write(archive)

    def record(_result: _exchange.Result) -> bool:
        assert git(worktree, "rev-parse", "HEAD") == tip
        attempts.append(True)
        if len(attempts) == 1:
            raise ConnectionError("interrupted before recording")
        return _journal.finish(home, id, os.getpid(), "done", exit_code=0, remote_cleanup=True)

    def settle() -> str:
        return _exchange.settle(home, id, receive=receive, should_import=lambda _: True, record=record, discard=lambda: discards.append(True))

    # The old ref remains when the checkout write succeeds and its process dies before committing the ref.
    git(worktree, "read-tree", "-m", "-u", target.commit, tip)
    assert git(worktree, "rev-parse", "HEAD") == target.commit
    with pytest.raises(_journal.DispatchError, match=r"was interrupted; run git -C .* reset --hard .* then legion collect test-result"):
        settle()
    assert git(worktree, "status", "--porcelain") == "M  tracked.txt"
    git(worktree, "reset", "--hard", target.commit)

    # An earlier process can also have died with a partially copied bundle in its private directory.
    stale = home / ".legion/run/rx-stale/ix-stale/out"
    stale.mkdir(parents=True)
    partial = stale / "result.bundle"
    partial.write_bytes(b"partial")
    with pytest.raises(ConnectionError, match="interrupted before recording"):
        settle()
    assert _journal.unsettled(home) == [id]
    assert not discards
    assert settle() == f"collected: dispatch {id}"
    assert len(discards) == 1
    assert partial.read_bytes() == b"partial"
    assert git(worktree, "rev-parse", "HEAD") == tip
    assert not git(worktree, "status", "--porcelain")


def test_pack_shared_inputs_for_remote(tmp_path: Path) -> None:
    brief, objects, launch = (tmp_path / name for name in ("host-brief", "host-pack", "host-launch"))
    for path in (brief, objects, launch):
        path.write_bytes(path.name.encode())
    root = tmp_path / "received"
    root.mkdir()
    with (tmp_path / "archive").open("w+b") as archive:
        _exchange.pack(tmp_path, archive, brief, objects, launch=launch)
        _exchange_archive.unpack_input(root, archive, launch=True)
    assert {path.name: path.read_bytes() for path in root.iterdir()} == {
        "brief.md": b"host-brief",
        "input.pack": b"host-pack",
        "launch.json": b"host-launch",
    }


@pytest.fixture
def transfer(tmp_path: Path) -> tuple[Path, Path, list[str]]:
    source = tmp_path / "archive"
    source.write_bytes(b"x" * 4096)
    started = tmp_path / "started"
    receiver = tmp_path / "receiver.py"
    receiver.write_text(
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "started, reads, delay, finish = sys.argv[1:]\n"
        "Path(started).touch()\n"
        "for _ in range(int(reads)):\n"
        "    assert os.read(0, 1024) == b'x' * 1024\n"
        "    time.sleep(float(delay))\n"
        "if int(reads) == 4:\n"
        "    Path(started).with_name('read-all').touch()\n"
        "time.sleep(float(finish))\n",
        encoding="utf-8",
    )
    return source, started, [sys.executable, "-I", str(receiver), str(started)]


@pytest.mark.integration
def test_send_archive_stops_a_stalled_receiver(tmp_path: Path, transfer: tuple[Path, Path, list[str]]) -> None:
    source, started, command = transfer
    marker = _stop_event.stop_marker(tmp_path, LAUNCH_ID)
    marker.parent.mkdir(parents=True)

    def stop_after_launch() -> None:
        deadline = time.monotonic() + 5
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.025)
        assert started.exists()
        marker.touch()

    with ThreadPoolExecutor(max_workers=1) as executor, source.open("rb") as archive:
        stopped = executor.submit(stop_after_launch)
        with pytest.raises(_exchange.AttachmentTransferStoppedError):
            _exchange.send_archive(tmp_path, LAUNCH_ID, [*command, "0", "0", "10"], archive, environment=os.environ, label="fixture input", idle_seconds=6)
        stopped.result()


@pytest.mark.parametrize(("reads", "idle", "finish"), [(0, 1.5, 5), (4, 5, 0.5)])
@pytest.mark.integration
def test_send_archive_expires_on_idle_or_slow_finish(tmp_path: Path, transfer: tuple[Path, Path, list[str]], reads: int, idle: float, finish: float) -> None:
    source, started, command = transfer
    with source.open("rb") as archive, pytest.raises(_attachments.AttachmentError, match="Could not deliver"):
        _exchange.send_archive(tmp_path, LAUNCH_ID, [*command, str(reads), "0", "10"], archive, environment=os.environ, label="fixture input", idle_seconds=idle, finish_seconds=finish)
    assert started.exists()
    assert (tmp_path / "read-all").exists() == (reads == 4)


@pytest.mark.integration
def test_send_archive_renews_idle_and_allows_finish(tmp_path: Path, transfer: tuple[Path, Path, list[str]], capsys: pytest.CaptureFixture[str]) -> None:
    source, _, command = transfer
    with source.open("rb") as archive:
        _exchange.send_archive(tmp_path, LAUNCH_ID, [*command, "4", "0.6", "2"], archive, environment=os.environ, label="fixture input", idle_seconds=1.5, finish_seconds=5)
    assert (tmp_path / "read-all").exists()
    assert capsys.readouterr().err.startswith("Sending fixture input...\n")
