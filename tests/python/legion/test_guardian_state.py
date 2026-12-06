import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from legion.core import _stop_event
from legion.core._guardian_state import (
    UPDATE_RUNNING,
    GuardianStateError,
    observe,
    require_clear,
    require_no_update,
)
from legion.core._home import run_folder
from legion.core._settings_models import Channel

if sys.platform == "win32":
    import _winapi


@pytest.fixture
def sleeper() -> Iterator[subprocess.Popen[bytes]]:
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE) as child:
        try:
            yield child
        finally:
            child.communicate(b"x", timeout=10)


def registration(home: Path, pid: int, launch: str = "first", guardian: str = "keeper", repo: Path | None = None) -> Path:
    folder = run_folder(home)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{pid}.pid"
    path.write_text(f"{pid}\nclaude\nexample\n{launch}\n{guardian}\n{repo or home / 'repo'}", encoding="utf-8")
    return path


@pytest.mark.integration
def test_observe_reads_six_line_registrations_without_pruning(tmp_path: Path, sleeper: subprocess.Popen[bytes]) -> None:
    live = registration(tmp_path, sleeper.pid)
    dead = registration(tmp_path, 2147483647)
    other = run_folder(tmp_path) / f"{os.getpid()}.pid"
    other.write_text(f"{os.getpid()}\nclaude\nexample\nmember", encoding="utf-8")
    before = {path: path.read_bytes() for path in (live, dead, other)}
    observed = observe(tmp_path, [])
    assert [(entry.guardian, entry.repo_key, entry.launch_id, entry.pid) for entry in observed.awake] == [("keeper", str(tmp_path / "repo"), "first", sleeper.pid)]
    assert observed.receivers == []
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.integration
def test_observe_keeps_both_registrations_of_one_guardian_and_require_clear_refuses(tmp_path: Path, sleeper: subprocess.Popen[bytes]) -> None:
    registration(tmp_path, sleeper.pid)
    registration(tmp_path, os.getpid(), "second")
    assert {entry.launch_id for entry in observe(tmp_path, []).awake} == {"first", "second"}
    with pytest.raises(GuardianStateError, match=r"keeper has two live launches \((first, second|second, first)\); check legion status"):
        require_clear(tmp_path, guardians=["keeper"], repos=[], channels=[])


@pytest.mark.integration
@pytest.mark.parametrize("endpoint", ["source", "destination"])
def test_require_clear_refuses_a_foreign_guardian_at_either_endpoint(tmp_path: Path, sleeper: subprocess.Popen[bytes], endpoint: str) -> None:
    source, destination = tmp_path / "source", tmp_path / "destination"
    active = tmp_path / endpoint
    registration(tmp_path, sleeper.pid, guardian="other", repo=active)
    with pytest.raises(GuardianStateError) as failure:
        require_clear(tmp_path, guardians=["keeper"], repos=[source, destination], channels=[])
    assert str(failure.value) == f"other is awake in {active}; close it first"


def receiver(home: Path, name: str, pid: int) -> Path:
    path = home / ".legion/channels/telegram/chat" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(pid), encoding="utf-8")
    return path


@pytest.mark.integration
def test_observe_finds_receiver_pid_files_across_tools(tmp_path: Path, sleeper: subprocess.Popen[bytes]) -> None:
    registration(tmp_path, 2147483647)
    bot = receiver(tmp_path, "bot.pid", sleeper.pid)
    bridge = receiver(tmp_path, "bridge.pid", sleeper.pid)
    channels = [Channel(id="chat", kind="telegram", target="1", guardian="keeper")]
    observed = observe(tmp_path, channels)
    assert observed.awake == []
    assert set(observed.receivers) == {(bot, sleeper.pid), (bridge, sleeper.pid)}
    with pytest.raises(GuardianStateError) as failure:
        require_clear(tmp_path, guardians=["keeper"], repos=[], channels=channels)
    assert str(failure.value) == f"{bot} names live process {sleeper.pid}. Close that receiver, or delete the file if none runs."


@pytest.mark.integration
def test_reused_receiver_pid_still_refuses(tmp_path: Path, sleeper: subprocess.Popen[bytes]) -> None:
    path = receiver(tmp_path, "bridge.pid", sleeper.pid)
    os.utime(path, (1, 1))
    with pytest.raises(GuardianStateError) as failure:
        require_clear(tmp_path, guardians=["keeper"], repos=[], channels=[Channel(id="chat", kind="telegram", target="1", guardian="keeper")])
    assert str(failure.value) == f"{path} names live process {sleeper.pid}. Close that receiver, or delete the file if none runs."


@pytest.mark.integration
@pytest.mark.parametrize("problem", ["permission", "partial", "link"])
def test_unreadable_or_linked_registration_refuses(tmp_path: Path, sleeper: subprocess.Popen[bytes], monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    path = registration(tmp_path, sleeper.pid)
    message = f"{path} cannot be read; delete it if no legion launch runs"
    if problem == "link":
        path.unlink()
        target = tmp_path / "target"
        target.mkdir()
        if sys.platform == "win32":
            _winapi.CreateJunction(str(target), str(path))
        else:
            path.symlink_to(target, target_is_directory=True)
        message = f"{path} contains a link; use a real path"
    elif problem == "partial":
        path.write_text("", encoding="utf-8")
    else:
        read_text = Path.read_text

        def deny_registration(file: Path, encoding: str | None = None) -> str:
            if file == path:
                raise PermissionError
            return read_text(file, encoding=encoding)

        monkeypatch.setattr(Path, "read_text", deny_registration)
    try:
        with pytest.raises(GuardianStateError) as failure:
            observe(tmp_path, [])
        assert str(failure.value) == message
    finally:
        if problem == "link":
            path.rmdir() if sys.platform == "win32" else path.unlink()


@pytest.mark.integration
def test_vanishing_registration_is_not_awake(tmp_path: Path, sleeper: subprocess.Popen[bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    path = registration(tmp_path, sleeper.pid)
    read_text = Path.read_text

    def remove_before_read(file: Path, encoding: str | None = None) -> str:
        if file == path:
            file.unlink()
        return read_text(file, encoding=encoding)

    monkeypatch.setattr(Path, "read_text", remove_before_read)
    assert observe(tmp_path, []).awake == []
    assert not path.exists()


@pytest.mark.integration
def test_require_no_update_refuses_on_worker_lock_or_global_stop(tmp_path: Path) -> None:
    lock = run_folder(tmp_path) / "self-update.lock"
    script = "import sys; from filelock import FileLock\nwith FileLock(sys.argv[1]):\n print('locked', flush=True); sys.stdin.read(1)"
    require_no_update(tmp_path)
    assert not lock.exists()
    with subprocess.Popen([sys.executable, "-c", script, str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        assert child.stdout is not None
        try:
            assert child.stdout.readline().strip() == "locked"
            with pytest.raises(GuardianStateError) as failure:
                require_no_update(tmp_path)
            assert str(failure.value) == UPDATE_RUNNING
        finally:
            child.communicate("x", timeout=10)
    require_no_update(tmp_path)
    _stop_event.raise_stop(tmp_path)
    with pytest.raises(GuardianStateError) as failure:
        require_no_update(tmp_path)
    assert str(failure.value) == UPDATE_RUNNING
