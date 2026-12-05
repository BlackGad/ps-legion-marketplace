# Runs the literal turn-end commands from the hook manifests on synthetic hook input, with a temp home, repository, lease and journal.
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from dispatch_fakes import reserve
from test_hook_commands import PLUGIN, posix_shells, powershells

from legion.core._lease_record import Lease, lease_path

LAUNCH = "launch-1"
SHARED = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["Stop"][0]["hooks"][0]
COPILOT = json.loads((PLUGIN / "hooks" / "copilot-hooks.json").read_text(encoding="utf-8"))["hooks"]["agentStop"][0]
COMMANDS = {"command": SHARED["command"], "commandWindows": SHARED["commandWindows"], "bash": COPILOT["bash"], "powershell": COPILOT["powershell"]}
STOP = {"hook_event_name": "Stop", "stop_hook_active": False}


def run_command(key: str, home: Path, repo: Path, event: dict[str, object], environment: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {name: value for name, value in os.environ.items() if not name.startswith("LEGION_") and name != "CODEX_THREAD_ID"}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    env.update({"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH, **(environment or {})})
    if key in ("commandWindows", "powershell"):
        if sys.platform != "win32":
            pytest.skip("Windows manifest command")
        args = [str(next(iter(powershells().values()))), "-NoProfile", "-Command", COMMANDS[key]]
    else:
        args = [str(next(iter(posix_shells().values()))), "-c", COMMANDS[key]]
    stdin = json.dumps({"cwd": str(repo), **event})
    return subprocess.run(args, input=stdin, capture_output=True, text=True, cwd=repo, env=env, timeout=60, check=False)


def decision(result: subprocess.CompletedProcess[str]) -> dict[str, str]:
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 1, result.stdout
    return json.loads(result.stdout)


def make_repo(tmp_path: Path, lease: Lease | None = Lease("claude", "claude-a", LAUNCH)) -> tuple[Path, Path]:
    home, repo = tmp_path / "home", tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    if lease is not None:
        lease_path(repo).parent.mkdir(parents=True)
        lease_path(repo).write_text(lease.to_json(), encoding="utf-8")
    return home, repo


def open_runs(home: Path, repo: Path) -> None:
    assert reserve(home, "build-a", repo=repo, requested_at=1)
    assert reserve(home, "build-b", repo=repo, requested_at=2)
    with closing(sqlite3.connect(home / ".legion/dispatch.sqlite3")) as db, db:
        db.execute("UPDATE dispatches SET state = 'done' WHERE id = 'build-b'")


@pytest.mark.parametrize("key", COMMANDS)
def test_stop_blocks_with_every_run_that_needs_the_overseer(tmp_path: Path, key: str) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    assert decision(run_command(key, home, repo, STOP)) == {"decision": "block", "reason": "Wait on run build-a and collect run build-b."}


@pytest.mark.parametrize("key", COMMANDS)
def test_stop_allows_when_nothing_needs_the_overseer(tmp_path: Path, key: str) -> None:
    home, repo = make_repo(tmp_path)
    assert decision(run_command(key, home, repo, STOP)) == {}


def test_stop_allows_for_members_a_second_stop_and_other_events(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    blocked = {"decision": "block", "reason": "Wait on run build-a and collect run build-b."}
    assert decision(run_command("command", home, repo, STOP)) == blocked
    assert decision(run_command("command", home, repo, STOP, {"LEGION_ROLE": "member"})) == {}
    assert decision(run_command("command", home, repo, STOP, {"LEGION_TASK": "task.md"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "stop_hook_active": True})) == {}
    assert decision(run_command("command", home, repo, {"hook_event_name": "Stop"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "stop_hook_active": "false"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "hook_event_name": "SubagentStop"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "agent_id": "agent-1"})) == {}


def test_stop_allows_without_this_sessions_lease(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path, Lease("claude", "claude-a", "other-launch"))
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, STOP)) == {}
    assert decision(run_command("command", home, repo, STOP, {"LEGION_LAUNCH_ID": ""})) == {}
    lease_path(repo).write_text("not a lease", encoding="utf-8")
    assert decision(run_command("command", home, repo, STOP)) == {}
    lease_path(repo).unlink()
    assert decision(run_command("command", home, repo, STOP)) == {}


def test_stop_checks_the_codex_thread(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path, Lease("codex", "codex-a", LAUNCH, "thread-1"))
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, {**STOP, "session_id": "thread-1"}))["decision"] == "block"
    assert decision(run_command("command", home, repo, {**STOP, "session_id": "thread-2"})) == {}
    assert decision(run_command("command", home, repo, STOP)) == {}


def test_stop_allows_when_the_journal_cannot_be_read(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    (home / ".legion").mkdir(parents=True)
    (home / ".legion" / "dispatch.sqlite3").write_text("not a database", encoding="utf-8")
    assert decision(run_command("command", home, repo, STOP)) == {}


def test_stop_allows_for_input_that_is_not_json(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    env = {**os.environ, "LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH}
    result = subprocess.run([str(Path(sys.executable).parent / "legion"), "_turn-end"], input="oops", capture_output=True, text=True, cwd=repo, env=env, timeout=60, check=False)
    assert decision(result) == {}


def test_manifests_give_the_turn_end_command_a_timeout() -> None:
    assert SHARED["timeout"] == COPILOT["timeoutSec"] == 10
