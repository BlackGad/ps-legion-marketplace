import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import psutil
import pytest
from dispatch_fakes import reserve

from legion.services import dispatch

SLEEP = "import time; print('ready', flush=True); time.sleep(90)"


@contextmanager
def helper(words: list[str], environment: dict[str, str] | None = None) -> Iterator[subprocess.Popen[str]]:
    with subprocess.Popen([sys.executable, *words], stdout=subprocess.PIPE, text=True, env=environment) as process:
        try:
            assert process.stdout is not None
            assert process.stdout.readline().strip() == "ready"
            yield process
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_attention_names_missing_waits_and_uncollected_runs_in_order(tmp_path: Path) -> None:
    home, repo = tmp_path / "home with spaces", tmp_path / "repo"
    assert reserve(home, "z-first", repo=repo, requested_at=1)
    assert reserve(home, "a-second", repo=repo, requested_at=2, claim_seconds=-1)
    assert reserve(home, "covered", repo=repo, requested_at=3)
    assert reserve(home, "finished", repo=repo, requested_at=4)
    assert reserve(home, "closed", repo=repo, requested_at=5)
    assert reserve(home, "elsewhere", repo=tmp_path / "other")
    journal = home / ".legion/dispatch.sqlite3"
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute("UPDATE dispatches SET state = 'running' WHERE id = 'covered'")
        db.execute("UPDATE dispatches SET state = 'done' WHERE id IN ('finished', 'closed')")
        db.execute("UPDATE dispatches SET closed_at = 1 WHERE id = 'closed'")

    script = tmp_path / ("legion.exe" if os.name == "nt" else "legion")
    script.write_text(SLEEP, encoding="utf-8")
    with (
        helper([str(script), "wait", "covered", "--timeout=20"], {**os.environ, "LEGION_HOME": str(home)}),
        helper([str(script), "--home", str(home), "wait", "--timeout", "0", "z-first"]),
        helper([str(script), "--home", str(tmp_path), "wait", "a-second"], {**os.environ, "LEGION_HOME": str(home)}),
        helper([str(script), "--home", str(home), "wait", "a-second-extra"]),
        helper([str(script), "--home", str(home), "wait", "A-SECOND"]),
        helper([str(script), "--home", str(home), "_dispatch-run", "a-second"]),
        helper(["-c", SLEEP, f'legion --home "{home}" wait z-first']),
    ):
        original = journal.read_bytes()
        found = dispatch.attention(home, repo)
        assert found == dispatch.Attention(("z-first", "a-second"), ("finished",), None)
        assert dispatch.attention_reason(found) == "Wait on runs z-first, a-second and collect run finished."
        assert journal.read_bytes() == original
    assert dispatch.attention(home, repo).wait == ("z-first", "a-second", "covered")


def test_attention_recognizes_the_python_module_entry_point(tmp_path: Path) -> None:
    assert reserve(tmp_path)
    module = tmp_path / "legion"
    module.mkdir()
    (module / "__init__.py").touch()
    (module / "cli.py").write_text(SLEEP, encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join((str(tmp_path), os.environ["PYTHONPATH"]))}
    with helper(["-m", "legion.cli", f"--home={tmp_path}", "wait", "--timeout", "20", "task-1"], environment):
        assert dispatch.attention(tmp_path, tmp_path / "repo") == dispatch.Attention((), (), None)


def test_attention_skips_the_process_scan_for_terminal_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert reserve(tmp_path)
    with closing(sqlite3.connect(tmp_path / ".legion/dispatch.sqlite3")) as db, db:
        db.execute("UPDATE dispatches SET state = 'lost'")

    def unexpected_scan() -> None:
        pytest.fail("terminal-only snapshot inspected processes")

    monkeypatch.setattr(psutil, "process_iter", unexpected_scan)
    found = dispatch.attention(tmp_path, tmp_path / "repo")
    assert found == dispatch.Attention((), ("task-1",), None)
    assert dispatch.attention_reason(found) == "Collect run task-1."


def test_attention_reports_an_unreadable_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert reserve(tmp_path)

    def denied(process: psutil.Process) -> list[str]:
        raise psutil.AccessDenied(process.pid)

    monkeypatch.setattr(psutil.Process, "cmdline", denied)
    found = dispatch.attention(tmp_path, tmp_path / "repo")
    assert found == dispatch.Attention((), (), "could not inspect live wait processes")
    assert dispatch.attention_reason(found) is None


def test_attention_reports_busy_journal_and_expired_budget(tmp_path: Path) -> None:
    assert reserve(tmp_path)
    with closing(sqlite3.connect(tmp_path / ".legion/dispatch.sqlite3")) as db:
        db.execute("BEGIN EXCLUSIVE")
        found = dispatch.attention(tmp_path, tmp_path / "repo")
        assert found == dispatch.Attention((), (), "dispatch journal is busy; try again")
    expired = dispatch.attention(tmp_path, tmp_path / "repo", budget_seconds=0)
    assert expired == dispatch.Attention((), (), "dispatch attention check timed out")
