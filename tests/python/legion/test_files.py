import os
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import IO, Any

import pytest

from legion.core import _files, _settings_io
from legion.core._files import FileChangedError, write_bytes
from legion.core._home import settings_path
from settings_fakes import save_settings, settings_for
from waiting import eventually

# Windows share modes: 0 refuses everyone, 1 lets others read but not replace, delete or move.
NO_SHARING, SHARE_READ = 0, 1
HOLDER = """import ctypes, sys, time
from ctypes import wintypes
from pathlib import Path

create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
create.restype = wintypes.HANDLE
if create(sys.argv[1], 0x80000000, int(sys.argv[3]), None, 3, 0, None) == wintypes.HANDLE(-1).value:
    raise ctypes.WinError(ctypes.get_last_error())
Path(sys.argv[2]).touch()
if sys.stdin.buffer.read(1):
    time.sleep(0.3)  # wait-ok: keep the real handle open after the first refusal
"""
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses a file that another process holds")


@contextmanager
def held(target: Path, share: int) -> Iterator[IO[bytes]]:
    ready = target.parent.parent / f"{target.name}-ready"
    with subprocess.Popen([sys.executable, "-c", HOLDER, str(target), str(ready), str(share)], stdin=subprocess.PIPE) as holder:
        assert holder.stdin is not None
        try:
            eventually(ready.is_file, "the other process to open the file", timeout=5)
            yield holder.stdin
        finally:
            holder.stdin.close()
            holder.wait(timeout=5)
            ready.unlink(missing_ok=True)


def read_open(target: Path) -> bytes:
    with _files.open_read(target) as stream:
        return stream.read()


OPERATIONS: dict[str, tuple[int, Callable[[Path], object]]] = {
    "read bytes": (NO_SHARING, _files.read_bytes),
    "read text": (NO_SHARING, _files.read_text),
    "open": (NO_SHARING, read_open),
    "write": (SHARE_READ, lambda target: write_bytes(target, b"new")),
    "delete": (SHARE_READ, _files.delete_file),
    "move": (SHARE_READ, lambda target: _files.move(target, target.with_name("moved"))),
}


def released_after_the_first_refusal(monkeypatch: pytest.MonkeyPatch, release: IO[bytes]) -> list[float]:
    waits: list[float] = []
    real_sleep = time.sleep

    def sleep(delay: float) -> None:
        if not waits:
            release.write(b"1")
            release.flush()
        waits.append(delay)
        real_sleep(delay)  # wait-ok: the component's own wait

    monkeypatch.setattr(_files, "sleep", sleep)
    return waits


# Releases the holder in the wait with this number and saves as an editor would, so the next try finds another file.
def edited_during_wait(monkeypatch: pytest.MonkeyPatch, release: IO[bytes], target: Path, content: bytes, number: int = 1) -> None:
    waits: list[float] = []
    real_sleep = time.sleep

    def saved() -> bool:
        try:
            target.write_bytes(content)
        except PermissionError:
            return False
        return True

    def sleep(delay: float) -> None:
        waits.append(delay)
        if len(waits) == number:
            release.write(b"1")
            release.flush()
            eventually(saved, "the other process to close the file", timeout=5)
        real_sleep(delay)  # wait-ok: the component's own wait

    monkeypatch.setattr(_files, "sleep", sleep)


@pytest.fixture
def target(tmp_path: Path) -> Path:
    file = tmp_path / "folder" / "data"
    file.parent.mkdir()
    file.write_bytes(b"old")
    return file


@pytest.mark.integration
@windows_only
@pytest.mark.parametrize("name", OPERATIONS)
def test_each_operation_waits_for_another_process(target: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    share, operation = OPERATIONS[name]
    with held(target, share) as release:
        waits = released_after_the_first_refusal(monkeypatch, release)
        result = operation(target)
    assert waits
    if name.startswith(("read", "open")):
        assert result in (b"old", "old")
    elif name == "write":
        assert target.read_bytes() == b"new"
    else:
        assert not target.exists()


@pytest.mark.integration
@windows_only
@pytest.mark.parametrize("name", OPERATIONS)
def test_a_lasting_refusal_gives_the_real_error_after_about_a_second(target: Path, name: str) -> None:
    share, operation = OPERATIONS[name]
    with held(target, share):
        started = time.monotonic()
        with pytest.raises(PermissionError) as error:
            operation(target)
        elapsed = time.monotonic() - started
    assert 0.9 <= elapsed < 3
    assert str(target) in (error.value.filename, error.value.filename2)
    assert target.read_bytes() == b"old"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.integration
@windows_only
def test_a_held_settings_file_is_saved_after_the_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = settings_path(tmp_path)
    target.parent.mkdir(parents=True)
    target.write_bytes(b'{"schemaVersion": 1, "agents": []}\n')
    with held(target, SHARE_READ) as release:
        waits = released_after_the_first_refusal(monkeypatch, release)
        save_settings(tmp_path, settings_for().model_copy(update={"service_port": 49152}))
    assert waits
    assert _settings_io.load_unchecked(tmp_path).service_port == 49152


@pytest.mark.parametrize("name", [name for name in OPERATIONS if name != "write"])
def test_a_missing_file_is_reported_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(_files, "sleep", lambda _delay: pytest.fail("a missing file must not wait"))
    with pytest.raises(FileNotFoundError) as error:
        OPERATIONS[name][1](tmp_path / "missing")
    assert str(tmp_path / "missing") == error.value.filename


def test_an_empty_folder_is_deleted_and_text_is_read_with_or_without_a_mark(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    _files.delete_folder(folder)
    assert not folder.exists()
    marked = tmp_path / "marked"
    _files.write_bytes(marked, b"\xef\xbb\xbftext")
    assert _files.read_text(marked) == "text"
    _files.write_text(marked, "plain\n")
    assert marked.read_bytes() == b"plain\n"
    assert _files.read_text(marked) == "plain\n"


def test_failed_replace_preserves_the_target_and_removes_the_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")

    def deny_replace(source: Path, destination: Path) -> None:
        assert source.parent == destination.parent == tmp_path
        assert source.read_bytes() == b"new"
        raise OSError("replace denied")

    monkeypatch.setattr(Path, "replace", deny_replace)
    with pytest.raises(OSError, match="replace denied"):
        write_bytes(target, b"new")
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
            write_bytes(target, b"new")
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
        write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_failed_fsync_keeps_the_original_and_removes_the_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")

    def refuse(_descriptor: int) -> None:
        raise OSError("fsync failed")

    monkeypatch.setattr(os, "fsync", refuse)
    with pytest.raises(OSError, match="fsync failed"):
        write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.integration
@windows_only
@pytest.mark.parametrize("number", [1, 6], ids=["first wait", "last wait"])
@pytest.mark.parametrize("delete", [False, True], ids=["write", "delete"])
def test_an_edit_made_during_a_wait_is_kept(target: Path, monkeypatch: pytest.MonkeyPatch, delete: bool, number: int) -> None:
    same = _files.unchanged(target, b"old")
    with held(target, SHARE_READ) as release:
        edited_during_wait(monkeypatch, release, target, b"editor", number)
        change = partial(_files.delete_file, target, verify=same) if delete else partial(write_bytes, target, b"new", verify=same)
        with pytest.raises(FileChangedError):
            change()
    assert target.read_bytes() == b"editor"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.integration
@windows_only
def test_settings_saved_by_an_editor_during_the_wait_are_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = settings_path(tmp_path)
    target.parent.mkdir(parents=True)
    target.write_bytes(b'{"schemaVersion": 1, "agents": []}\n')
    edited = b'{"schemaVersion": 1, "agents": [], "servicePort": 50000}\n'
    with held(target, SHARE_READ) as release:
        edited_during_wait(monkeypatch, release, target, edited)
        with pytest.raises(_settings_io.SettingsError, match="changed while"):
            save_settings(tmp_path, settings_for())
    assert target.read_bytes() == edited
    assert not (tmp_path / ".legion/backup" / _settings_io.LAST_GOOD).exists()


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs a folder that refuses its owner")
def test_a_refusal_outside_windows_is_reported_at_once(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_files, "sleep", lambda _delay: pytest.fail("a lasting refusal must not wait"))
    target.parent.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            _files.delete_file(target)
    finally:
        target.parent.chmod(0o700)


@pytest.mark.skipif(os.name == "nt", reason="Windows has no permission bits")
def test_creation_bits_apply_to_new_files_only(target: Path) -> None:
    target.chmod(0o600)
    for keep_mode in (True, False):
        write_bytes(target, b"new", keep_mode=keep_mode, new_mode=0o644)
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    created = target.with_name("created")
    write_bytes(created, b"new", new_mode=0o644)
    assert stat.S_IMODE(created.stat().st_mode) == 0o644


def test_the_final_check_runs_after_staging_and_keeps_the_current_file(tmp_path: Path) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"old")

    def changed_meanwhile() -> bool:
        assert len(list(tmp_path.iterdir())) == 2
        target.write_bytes(b"editor")
        return target.read_bytes() == b"old"

    with pytest.raises(OSError, match="changed while"):
        write_bytes(target, b"new", verify=changed_meanwhile)
    assert target.read_bytes() == b"editor"
    assert list(tmp_path.iterdir()) == [target]
