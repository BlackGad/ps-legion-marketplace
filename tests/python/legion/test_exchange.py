import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from legion.core import _exchange_archive, _stop_event
from legion.services.dispatch import _attachments, _exchange

LAUNCH_ID = "a" * 32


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
