import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import psutil
import pytest
from dispatch_fakes import reserve
from launch_fakes import authorize, fixture_caller
from legion.core import _backup, _home
from legion.services.dispatch import (
    DispatchError,
    _journal,
    close_dispatch,
    collect,
    wait,
)
from legion.services.dispatch._local_run import LocalRun
from legion.services.dispatch._runner import collect_result
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores

TOKEN = "a" * 32
SESSION = "13131313-1313-1313-1313-131313131313"
COPILOT_ERROR = b'Execution failed: Model "stderr-only-model" is not available\n'
CODEX_ERROR = b"""ERROR: {"detail":"The 'stderr-only-model' model is not supported when using Codex with a ChatGPT account."}\n"""
MODEL_REASON = "model requested-model is not available for member-a; pick another model"


def test_backing_up_a_run_twice_preserves_both_copies(tmp_path: Path) -> None:
    run = _home.run_folder(tmp_path) / "local" / TOKEN
    saved = []
    for content in (b"first", b"second"):
        run.mkdir(parents=True)
        (run / "evidence").write_bytes(content)
        with patch.object(_backup, "datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 28, 12, tzinfo=UTC)
            saved.append(_backup.move_to_backup(tmp_path, run))
    assert all(path.parent == tmp_path / ".legion" / "backup" for path in saved)
    assert saved[0].name == f"20261228-120000-{TOKEN}"
    assert saved[1].name == f"20261228-120000-1-{TOKEN}"
    assert [(path / "evidence").read_bytes() for path in saved] == [b"first", b"second"]
    assert not run.exists()


def test_collection_retries_attachment_cleanup_after_close(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _reserve(tmp_path, monkeypatch, "codex")
    name = "attachments-" + TOKEN
    inbox = _home.run_folder(tmp_path) / name / "inbox"
    inbox.mkdir(parents=True)
    source = inbox / "notes.txt"
    source.write_text("attachment", encoding="utf-8")
    process = psutil.Process()
    assert reserve(tmp_path, "with-attachments", launch={"worker": "local", "run_token": TOKEN, "attachment_directory": name})
    assert _journal.claim(tmp_path, "with-attachments", process.pid, process.create_time())
    stores, caller = Stores(tmp_path), fixture_caller(tmp_path)
    with pytest.raises(DispatchError, match="still running"):
        close_dispatch(stores, "with-attachments", caller)
    assert source.is_file()
    assert _journal.finish(tmp_path, "with-attachments", process.pid, "done", exit_code=0)
    real_unlink = Path.unlink

    def held(path: Path, missing_ok: bool = False) -> None:
        if path == source:
            raise PermissionError("held")
        real_unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", held)
        result = close_dispatch(stores, "with-attachments", caller).splitlines()
        assert source.is_file()
    assert reserve(tmp_path, "damaged")
    journal = _home.dispatch_journal(tmp_path)
    with sqlite3.connect(journal) as connection:
        connection.execute("UPDATE dispatches SET state = 'done', closed_at = 1, launch = '{' WHERE id = 'damaged'")

    def writable_while_removing(path: Path, missing_ok: bool = False) -> None:
        if path == source:
            with sqlite3.connect(journal, timeout=0) as writer:
                writer.execute("BEGIN IMMEDIATE")
        real_unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", writable_while_removing)
        assert collect(stores, "with-attachments", caller).state == "settled"
    assert not inbox.parent.exists()
    recovered = _journal.get(tmp_path, "with-attachments")
    assert recovered is not None
    assert "attachment_directory" not in json.loads(recovered["launch"])
    damaged = _journal.get(tmp_path, "damaged")
    assert damaged is not None
    assert damaged["launch"] == "{"
    assert result[:2] == [
        "closed: dispatch with-attachments",
        "A private copy of an attachment could not be removed yet. Legion tries again later.",
    ]


@pytest.mark.parametrize(
    ("tool", "stderr", "code", "has_report", "reason"),
    [
        ("copilot", COPILOT_ERROR, 1, False, MODEL_REASON),
        ("claude", b'[claude-code:unrecognized_model] {"model":"stderr-only-model","query_source":"sdk"}\n', 1, False, "member error output: {stderr_path}"),
        ("codex", CODEX_ERROR + b" \t\r\n\n", 1, True, MODEL_REASON),
        ("codex", CODEX_ERROR + b"ERROR: unrelated failure\n", 1, False, "member error output: {stderr_path}"),
        ("codex", b"warning: Model metadata for `stderr-only-model` not found.\n", 1, False, "member error output: {stderr_path}"),
        ("copilot", b"unrelated diagnostic\n", 7, True, ""),
        ("copilot", COPILOT_ERROR, 0, False, ""),
        ("copilot", COPILOT_ERROR + b"x" * (64 * 1024), 1, False, "member error output: {stderr_path}"),
    ],
    ids=["copilot", "claude-stderr", "codex-final-error", "codex-quoted-error", "warning", "failure-with-report", "success", "bounded-tail"],
)
def test_runner_keeps_safe_failure_reasons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, stderr: bytes, code: int, has_report: bool, reason: str) -> None:
    output = _reserve(tmp_path, monkeypatch, tool)
    process = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", process.pid, process.create_time())
    _seal(tmp_path, stderr, code, has_report=has_report)

    first = collect_result(SessionStore(tmp_path), "task-1", LocalRun(tmp_path, TOKEN), runner_pid=process.pid)
    waited = wait(tmp_path, "task-1", timeout=0)
    repeat = collect(Stores(tmp_path), "task-1", fixture_caller(tmp_path))
    assert repeat.state == "settled"
    repeated = repeat.message
    assert waited.code == int(code != 0)
    assert first.startswith("collected: dispatch task-1")
    assert repeated.startswith("skip: dispatch task-1 (already collected)")
    if reason:
        expected = reason.format(stderr_path=output)
        assert expected in first
        assert expected in waited.lines[0]
        assert expected in repeated
    else:
        assert first == "collected: dispatch task-1"
        assert repeated == "skip: dispatch task-1 (already collected)"
        assert "member error output" not in waited.lines[0]
        assert "pick another model" not in waited.lines[0]
    assert "stderr-only-model" not in "\n".join([first, *waited.lines, repeated])
    assert output.read_bytes() == stderr


def test_late_collection_keeps_the_model_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _reserve(tmp_path, monkeypatch, "copilot")
    assert _journal.claim(tmp_path, "task-1", psutil.Process().pid, 1)
    assert wait(tmp_path, "task-1", timeout=0).code == 4
    _seal(tmp_path, COPILOT_ERROR, 1, has_report=False)

    assert collect(Stores(tmp_path), "task-1", fixture_caller(tmp_path)).message == f"collected: dispatch task-1: collected later. {MODEL_REASON}"
    waited = wait(tmp_path, "task-1", timeout=0)
    assert waited.code == 1
    assert MODEL_REASON in waited.lines[0]
    assert MODEL_REASON in collect(Stores(tmp_path), "task-1", fixture_caller(tmp_path)).message


@pytest.mark.parametrize(
    ("code", "hit", "stop", "session", "wait_code"),
    [
        (0, None, False, SESSION, 0),
        (0, None, False, "14141414-1414-1414-1414-141414141414", 0),
        (3, None, False, SESSION, 1),
        (0, "unknown", False, SESSION, 1),
        (0, None, True, SESSION, 3),
    ],
    ids=["matching", "mismatched", "failed", "quota-at-exit-zero", "stop-after-seal"],
)
def test_copilot_settlement_retains_the_admitted_session_only_on_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, hit: str | None, stop: bool, session: str, wait_code: int) -> None:
    _reserve(tmp_path, monkeypatch, "copilot")
    process = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", process.pid, process.create_time())
    _seal(tmp_path, b"diagnostic\n", code, has_report=True, session=session, hit=hit)

    collect_result(SessionStore(tmp_path), "task-1", LocalRun(tmp_path, TOKEN), runner_pid=process.pid, stop_requested=lambda: stop)

    waited = wait(tmp_path, "task-1", timeout=0)
    assert waited.code == wait_code
    expected = [f"session: {SESSION}"] if wait_code == 0 and session == SESSION else []
    assert [line for line in waited.lines if line.startswith("session:")] == expected


def _reserve(home: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> Path:
    stderr_path = home / "wt/.legion/temp/report.md.log.member-stderr"
    stderr_path.parent.mkdir(parents=True)
    (home / "repo/.legion").mkdir(parents=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(home))
    authorize(home / "repo", monkeypatch)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    assert reserve(
        home,
        tool=tool,
        account="member-a",
        model="requested-model",
        launch={"worker": "local", "run_token": TOKEN, "remote": "pending", **({"session": SESSION} if tool == "copilot" else {})},
        streams={str(stderr_path): "stderr.tail"},
    )
    return stderr_path


def _seal(home: Path, stderr: bytes, code: int, *, has_report: bool, session: str | None = None, hit: str | None = None) -> None:
    folder = _home.run_folder(home) / "local" / TOKEN / "result"
    folder.mkdir(parents=True)
    artifacts = {"stderr.tail": stderr}
    if has_report:
        artifacts["report.md"] = b"member report"
    for name, data in artifacts.items():
        (folder / name).write_bytes(data)
    manifest = {
        "exit": code,
        "stopped": False,
        "session": session,
        "hit": hit,
        "ended": datetime.now(UTC).isoformat(),
        "artifacts": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in artifacts.items()},
    }
    (folder / "result.json").write_text(json.dumps(manifest), encoding="utf-8")
