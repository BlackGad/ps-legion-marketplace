import json
import multiprocessing
import os
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest
from filelock import FileLock

from cli_runner import run
from lease_fakes import register_launch, write_lease
from legion.core._lease_record import lease_path


def racer(repo: str, account: str, start: Barrier, results: "multiprocessing.Queue[int]") -> None:
    os.environ["LEGION_HOME"] = repo
    os.environ["LEGION_LAUNCH_ID"] = register_launch(Path(repo), account=account)
    start.wait()
    results.put(run(["lease", "take", "--repo", repo]))


def test_concurrent_takes_leave_one_complete_record(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    count = 3
    start, results = context.Barrier(count), context.Queue()
    processes = [context.Process(target=racer, args=(str(tmp_path), f"racer{index}", start, results)) for index in range(count)]
    for process in processes:
        process.start()
    try:
        assert [results.get(timeout=60) for _ in processes] == [0] * count
        saved = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
        assert saved == json.loads((tmp_path / ".legion/run" / f"{saved['launchId']}.launch").read_text(encoding="utf-8"))
    finally:
        for process in processes:
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(5)


def test_release_retries_while_another_session_holds_the_guard(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_lease(tmp_path)
    with FileLock(f"{path}.takeover", timeout=0):
        assert run(["lease", "release", "--repo", str(tmp_path)]) == 1
    assert "change in progress" in capsys.readouterr().err
    assert json.loads(path.read_text(encoding="utf-8"))["account"] == "owner"


@pytest.mark.parametrize(
    ("tool", "expected"),
    [("codex", "fixture-thread"), ("claude", None)],
)
def test_only_codex_records_the_conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, expected: str | None) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_THREAD_ID", "fixture-thread")
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, tool, f"{tool}-a"))
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 0
    data = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert data.get("session") == expected
    assert ("session" in data) == (expected is not None)
