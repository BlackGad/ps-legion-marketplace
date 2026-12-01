import json
import os
import socket
from pathlib import Path

import pytest

from cli_runner import run
from lease_fakes import register_launch
from legion.services.repository import _lease
from legion.services.repository._lease import lease_path

DEAD_PID = 99_999_999


def lease_file(repo: Path) -> dict[str, object]:
    return json.loads(lease_path(repo).read_text(encoding="utf-8"))


@pytest.mark.parametrize("launch_id", [None, "a" * 32])
def test_unlaunched_session_cannot_take_using_a_live_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], launch_id: str | None) -> None:
    if launch_id is not None:
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    assert run(["lease", "take", "--repo", str(tmp_path), "--tool", "claude", "--account", "claude-a", "--process-id", str(os.getpid())]) == 1
    assert "through Legion" in capsys.readouterr().err
    assert not lease_path(tmp_path).exists()


def test_other_launch_with_same_codex_thread_cannot_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_THREAD_ID", "thread")
    repo = ["--repo", str(tmp_path)]
    launch = register_launch(tmp_path, "codex", "codex-a")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    assert run(["lease", "take", *repo]) == 0
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, "codex", "codex-a"))
    assert run(["lease", "release", *repo]) == 1
    assert "another session" in capsys.readouterr().err
    assert lease_file(tmp_path)["launchId"] == launch


@pytest.mark.parametrize("tool", ["claude", "copilot"])
@pytest.mark.parametrize("shim", [False, True])
def test_explicit_client_pid_is_only_an_assertion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, shim: bool) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, tool, shim=shim))
    repo = ["--repo", str(tmp_path)]
    assertion = ["--process-id", str(os.getpid())]
    if shim:
        assert run(["lease", "take", *repo, *assertion]) == 1
        assert "omit it" in capsys.readouterr().err
        assert run(["lease", "take", *repo]) == 0
    else:
        assert run(["lease", "take", *repo, *assertion]) == 0
        assert run(["lease", "take", *repo, *assertion]) == 0
        assert "skip: lease take" in capsys.readouterr().out
        assert run(["lease", "take", *repo, "--process-id", str(os.getppid())]) == 1
    assert run(["lease", "release", *repo, "--process-id", str(os.getppid())]) == 1
    assert "omit it" in capsys.readouterr().err
    assert run(["lease", "release", *repo, *([] if shim else assertion)]) == 0


@pytest.fixture
def launched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, account="claude-a"))


@pytest.mark.usefixtures("launched")
def test_status_defaults_to_the_current_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(["lease", "status"]) == 0
    assert capsys.readouterr().out == "free\n"
    _lease.take(tmp_path, tmp_path)
    assert run(["lease", "status"]) == 0
    assert capsys.readouterr().out == "held\n"


@pytest.mark.usefixtures("launched")
def test_take_status_release_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = ["--repo", str(tmp_path)]
    owner = ["--process-id", str(os.getpid())]
    assert run(["lease", "take", *repo, "--tool", "claude", "--account", "claude-a", *owner]) == 0
    assert capsys.readouterr().out == "lease taken\n"
    assert lease_file(tmp_path)["account"] == "claude-a"
    assert run(["lease", "take", *repo, "--tool", "claude", "--account", "claude-a", *owner]) == 0
    assert capsys.readouterr().out == "skip: lease take (already done)\n"
    assert run(["lease", "status", *repo]) == 0
    assert capsys.readouterr().out == "held\n"
    assert run(["lease", "release", *repo, *owner]) == 0
    assert capsys.readouterr().out == "lease released\n"
    assert not lease_path(tmp_path).exists()
    assert run(["lease", "release", *repo, *owner]) == 0
    assert capsys.readouterr().out == "skip: lease release (already done)\n"
    assert run(["lease", "status", *repo]) == 0
    assert capsys.readouterr().out == "free\n"


@pytest.mark.usefixtures("launched")
def test_take_without_process_id_uses_the_owner_session(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["lease", "take", "--repo", str(tmp_path), "--tool", "claude", "--account", "claude-a"]) == 0
    assert capsys.readouterr().out == "lease taken\n"
    assert lease_file(tmp_path)["pid"] == os.getpid()
    assert run(["lease", "release", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "lease released\n"


def test_release_without_a_lock_skips_even_without_an_owner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["lease", "release", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "skip: lease release (already done)\n"


@pytest.mark.parametrize(
    "arguments",
    [
        ["lease"],
        ["lease", "borrow"],
        ["lease", "take", "--tool", "codex", "--account", "codex-a", "--process-id", "abc"],
        ["lease", "status", "--tool", "codex"],
        ["lease", "status", "--process-id", "1"],
        ["lease", "release", "--process-id", "abc"],
        ["lease", "release", "--tool", "codex"],
        ["lease", "release", "--account", "codex-a"],
    ],
)
def test_invalid_combinations_are_usage_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], arguments: list[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(arguments) == 2
    output = capsys.readouterr()
    assert output.out == "" or output.out.startswith("Usage:")
    assert not lease_path(tmp_path).exists()


@pytest.mark.usefixtures("launched")
def test_refusals_go_to_stderr_with_exit_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = ["--repo", str(tmp_path)]
    assert run(["lease", "take", *repo, "--process-id", str(DEAD_PID)]) == 1
    assert "omit it" in capsys.readouterr().err
    assert not lease_path(tmp_path).exists()
    _lease.take(tmp_path, tmp_path)
    started = lease_file(tmp_path)["startedAt"]
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, account="other"))
    assert run(["lease", "take", *repo]) == 1
    assert capsys.readouterr().err == f"lease held by claude claude-a since {started}\n"
    assert run(["lease", "release", *repo, "--process-id", str(os.getpid())]) == 1
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", "lease belongs to another session; cannot release it\n")
    assert lease_path(tmp_path).exists()


# A lock that is not valid UTF-8 is treated like any record that is not a lease: held while young, stale when old.
@pytest.mark.usefixtures("launched")
def test_status_of_a_lock_with_invalid_bytes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = lease_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\x80\xff not utf-8")
    assert run(["lease", "status", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "held\n"
    os.utime(path, (0, 0))
    assert run(["lease", "status", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "stale\n"
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 0
    assert lease_file(tmp_path)["account"] == "claude-a"


@pytest.mark.usefixtures("launched")
def test_foreign_lease_is_reported_and_kept(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _lease.take(tmp_path, tmp_path)
    data = lease_file(tmp_path) | {"host": "fixture-foreign-host"}
    lease_path(tmp_path).write_text(json.dumps(data), encoding="utf-8")
    assert run(["lease", "status", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "foreign\n"
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 1
    assert capsys.readouterr().err == "lease from host fixture-foreign-host; ask the owner\n"
    assert socket.gethostname() != "fixture-foreign-host"
