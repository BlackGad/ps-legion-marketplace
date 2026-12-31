import os
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

import pytest

from legion.core import _settings_io
from legion.core._atomic_write import (
    AtomicWriteError,
    FileChangedError,
    atomic_write,
    atomic_write_bytes,
)
from legion.core._home import settings_path
from settings_fakes import save_settings, settings_for
from waiting import eventually


@contextmanager
def windows_reader(target: Path) -> Iterator[IO[bytes]]:
    ready = target.parent / "reader-ready"
    script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "with open(sys.argv[1], 'rb'):\n"
        "    Path(sys.argv[2]).touch()\n"
        "    if sys.stdin.buffer.read(1):\n"
        "        time.sleep(0.3)\n"  # wait-ok: keep the real handle open after the first denied replace
    )
    with subprocess.Popen([sys.executable, "-c", script, str(target), str(ready)], stdin=subprocess.PIPE) as reader:
        assert reader.stdin is not None
        try:
            eventually(ready.is_file, "the other process to open the file", timeout=5)
            yield reader.stdin
        finally:
            reader.stdin.close()
            reader.wait(timeout=5)
            ready.unlink(missing_ok=True)


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows denies replacement while a reader holds the file")
@pytest.mark.parametrize("settings", [False, True], ids=["normal", "settings"])
def test_save_waits_for_another_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: bool) -> None:
    target = settings_path(tmp_path) if settings else tmp_path / "data"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b'{"schemaVersion": 1, "agents": []}\n' if settings else b"old")
    updated = settings_for().model_copy(update={"service_port": 49152})
    real_replace = Path.replace
    staged: set[Path] = set()
    writes = 0
    blocked = False

    def write(stream: IO[bytes]) -> None:
        nonlocal writes
        writes += 1
        stream.write(b"new")

    with windows_reader(target) as release:

        def replace(source: Path, destination: Path) -> Path:
            nonlocal blocked
            if destination == target:
                staged.add(source)
            try:
                return real_replace(source, destination)
            except PermissionError:
                if destination == target and not blocked:
                    blocked = True
                    release.write(b"1")
                    release.flush()
                raise

        monkeypatch.setattr(Path, "replace", replace)
        if settings:
            save_settings(tmp_path, updated)
        else:
            atomic_write(target, write)

    assert blocked
    assert len(staged) == 1
    if settings:
        assert _settings_io.load_unchecked(tmp_path).service_port == 49152
    else:
        assert writes == 1
        assert target.read_bytes() == b"new"


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows denies replacement while a reader holds the file")
def test_save_reports_the_real_error_after_about_a_second(tmp_path: Path) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")
    with windows_reader(target):
        started = time.monotonic()
        with pytest.raises(AtomicWriteError) as error:
            atomic_write_bytes(target, b"new")
        elapsed = time.monotonic() - started
    assert 0.9 <= elapsed < 3
    assert error.value.replacing
    assert isinstance(error.value.failure, PermissionError)
    assert getattr(error.value.failure, "winerror", None) in (5, 32)
    assert error.value.failure.filename2 == str(target)
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_save_keeps_an_edit_made_between_replace_attempts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")

    def held(source: Path, destination: Path) -> Path:
        assert source.read_bytes() == b"new"
        assert destination.read_bytes() == b"old"
        raise PermissionError("file held")

    def edit(_delay: float) -> None:
        target.write_bytes(b"editor")

    monkeypatch.setattr(Path, "replace", held)
    monkeypatch.setattr("legion.core._atomic_write.sleep", edit)
    with pytest.raises(FileChangedError, match="changed while"):
        atomic_write_bytes(target, b"new", verify=lambda: target.read_bytes() == b"old")
    assert target.read_bytes() == b"editor"
    assert list(tmp_path.iterdir()) == [target]


def test_failed_replace_preserves_the_target_and_removes_the_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")

    def deny_replace(source: Path, destination: Path) -> None:
        assert source.parent == destination.parent == tmp_path
        assert source.read_bytes() == b"new"
        raise OSError("replace denied")

    monkeypatch.setattr(Path, "replace", deny_replace)
    with pytest.raises(OSError, match="replace denied"):
        atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to replace a read-only file")
@pytest.mark.usefixtures("no_file_retry_delay")
def test_read_only_target_leaves_no_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")
    target.chmod(stat.S_IREAD)
    try:
        with pytest.raises(OSError):
            atomic_write_bytes(target, b"new")
        assert target.read_bytes() == b"old"
        assert not target.stat().st_mode & stat.S_IWRITE
        assert list(tmp_path.iterdir()) == [target]
    finally:
        for file in tmp_path.iterdir():
            file.chmod(stat.S_IWRITE)


def test_partial_write_preserves_the_target_and_removes_the_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")
    open_temp = tempfile.NamedTemporaryFile

    @contextmanager
    def interrupted_open(*args: Any, **kwargs: Any) -> Iterator[object]:
        with open_temp(*args, **kwargs) as stream:
            write = stream.write

            def interrupted_write(data: bytes) -> None:
                write(data[:1])
                raise OSError("disk full")

            monkeypatch.setattr(stream, "write", interrupted_write)
            yield stream

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", interrupted_open)
    with pytest.raises(OSError, match="disk full"):
        atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_failed_fsync_keeps_the_original_and_removes_the_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")

    def refuse(_descriptor: int) -> None:
        raise OSError("fsync failed")

    monkeypatch.setattr(os, "fsync", refuse)
    with pytest.raises(OSError, match="fsync failed"):
        atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_the_final_check_runs_after_staging_and_keeps_the_current_file(tmp_path: Path) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")

    def changed_meanwhile() -> bool:
        assert len(list(tmp_path.iterdir())) == 2
        target.write_bytes(b"editor")
        return target.read_bytes() == b"old"

    with pytest.raises(OSError, match="changed while"):
        atomic_write_bytes(target, b"new", verify=changed_meanwhile)
    assert target.read_bytes() == b"editor"
    assert list(tmp_path.iterdir()) == [target]
