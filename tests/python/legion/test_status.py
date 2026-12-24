import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cli_runner import run
from dispatch_fakes import JOURNAL_INTENT, reserve
from launch_fakes import register_launch, seed_guardian
from legion.core import _validate
from legion.core._generated import owner_shell_literal
from legion.core._home import dispatch_journal
from legion.core._launch_record import read_guardian_launch
from legion.core._run import RunResult
from legion.core._settings_models import ChannelDescriptor, PersonalisationSettings, ToolDescriptor
from legion.core._stop_event import registered
from legion.services import status as status_service
from legion.services.dispatch import _journal
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.installation import _tool_install
from legion.services.lifecycle import _targets
from legion.services.repository import _guard, _repository
from legion.services.sessions._session_store import SessionStore
from legion.services.status import status
from strategy_fixtures import GOAL, seed

if sys.platform == "win32":
    import _winapi

pytest_plugins = ["status_parity"]

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "tests" / "fixtures"
REQUIRED = ("configuration/project.json", "configuration/workflow.md", "scripts/index.md")


@pytest.mark.integration
def test_status_shows_no_saved_quota_even_when_a_reading_file_exists(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    path = home / ".legion/temp/limits/codex-a.json"
    write(path, json.dumps({"observed_at": time.time(), "rows": [{"window": "5h", "used": "50%"}]}))
    before = path.read_bytes()
    args = ["--home", str(home), "status"]
    assert run(args) == 0
    output = capsys.readouterr().out
    assert "limits" not in output
    assert "left" not in output
    assert run([*args, "--json"]) == 0
    [account] = [row for row in json.loads(capsys.readouterr().out)["data"]["accounts"] if row["id"] == "codex-a"]
    assert "limits" not in account
    assert path.read_bytes() == before


@pytest.mark.integration
def test_status_omits_dispatches_text_when_the_journal_is_missing(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    args = ["--home", str(home), "status"]
    assert run([*args, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["dispatches"] == report["recent_dispatches"] == []
    assert run(args) == 0
    assert not any(line.startswith("Dispatches ─") for line in capsys.readouterr().out.splitlines())
    assert not dispatch_journal(home).exists()


@pytest.mark.integration
@pytest.mark.parametrize("request_json", ["{}", "[]", "{broken"])
def test_status_reports_a_malformed_dispatch_without_losing_the_report(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str], request_json: str) -> None:
    repo, home = parity_home
    assert reserve(home, repo=repo)
    path = dispatch_journal(home)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE dispatches SET request = ?", (request_json,))
    assert run(["--home", str(home), "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["dispatches"] == []
    assert report["warnings"] == [f"{path} is not a readable journal; move it aside"]


@pytest.mark.integration
def test_status_reports_busy_when_sqlite_needs_write_access_to_recover(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    assert reserve(home, repo=repo)

    def recovery_required(*_args: object, **_options: object) -> sqlite3.Connection:
        error = sqlite3.OperationalError("attempt to write a readonly database")
        error.sqlite_errorcode = sqlite3.SQLITE_READONLY_ROLLBACK
        raise error

    monkeypatch.setattr(sqlite3, "connect", recovery_required)
    assert run(["--home", str(home), "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["dispatches"] == []
    assert report["warnings"] == ["dispatch journal is busy; try again"]


def test_status_shows_remote_accounts_with_their_worker(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    path = home / ".legion/configuration/personalisation.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["workers"] = [{"id": "build-box", "identity": "5b1e" * 8}, {"id": "ready-box", "identity": "7c2f" * 8, "os": "linux"}]
    saved["agents"].append({"id": "claude-remote", "tool": "claude", "worker": "build-box"})
    path.write_text(json.dumps(saved), encoding="utf-8")
    args = ["--home", str(home), "status"]
    assert run([*args, "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    data = answer.pop("data")
    rows = {row["id"]: row for row in data["accounts"]}
    assert answer == {"ok": True, "warnings": [], "error": None}
    worker_problems = [problem for problem in data["problems"] if problem["fix"].startswith("legion remote deploy ")]
    assert worker_problems == [{"problem": "Worker build-box was set up by an older Legion and needs an update.", "fix": "legion remote deploy build-box"}]
    assert sorted(rows) == ["claude-a", "claude-remote", "codex-a", "copilot-box"]
    remote = rows["claude-remote"]
    assert (remote["tool"], remote["worker"], remote.get("config_dir"), remote.get("legion_version")) == ("claude", "build-box", None, None)
    assert run(args) == 0
    output = capsys.readouterr().out
    assert any(line.split() == ["claude-remote", "claude", "ssh", "worker", "build-box"] for line in output.splitlines())
    problems = output.split("\nProblems ", 1)[1]
    assert "Worker build-box was set up by an older Legion and needs an update." in problems
    assert "Fix: legion remote deploy build-box" in problems
    assert "ready-box" not in problems


@pytest.mark.parametrize(("tool", "ready", "read_error"), [("claude", False, False), ("claude", True, False), ("claude", None, True), ("copilot", None, False)])
@pytest.mark.parametrize("selector", ["container", "container:analysis"])
def test_status_reports_container_login_without_inspecting_host_plugins_or_channel_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, ready: bool | None, read_error: bool, selector: str
) -> None:
    home = tmp_path / "home"
    folder = home / ".legion/agents" / f"{tool}-box"
    folder.mkdir(parents=True)
    if ready:
        (folder / ".credentials.json").touch()
    if read_error:
        lstat = Path.lstat

        def unreadable(path: Path) -> os.stat_result:
            if path == folder / ".credentials.json":
                raise PermissionError("fixture")
            return lstat(path)

        monkeypatch.setattr(Path, "lstat", unreadable)
    channels = _validate.load_descriptors(ChannelDescriptor, "channel.json")
    telegram = next(channel for channel in channels if channel.id == "telegram")
    state = telegram.states["claude"]
    write(folder / state.folder / state.token_file, "fixture")
    write(
        home / ".legion/configuration/personalisation.json",
        json.dumps({"schemaVersion": 1, "agents": [{"id": f"{tool}-box", "tool": tool, "worker": selector, "configDir": str(folder)}], "channels": []}),
    )
    monkeypatch.setenv("PATH", str(tmp_path))
    report = status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    [account] = report.accounts
    assert account.placement == "container"
    assert account.login_file_present is ready
    assert json.loads(report.model_dump_json())["accounts"][0]["login_file_present"] is ready
    assert account.legion_version is None
    assert report.warnings == []
    account_line = {True: "login file present", False: "sign-in needed", None: "login checked at run"}[ready]
    assert run(["--home", str(home), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert f"{tool}-box  {tool}  container  {account_line}" in lines
    assert any(line.startswith("Next: add a local account") for line in lines)
    assert any(line.endswith("account add <tool> <name>") for line in lines)
    assert not any("account signin" in line for line in lines)


@pytest.mark.parametrize("local_login", [None, False, True])
def test_status_guides_first_guardian_with_a_worker_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], local_login: bool | None) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "linux")
    agents = [{"id": "remote-a", "tool": "codex", "worker": "build-box"}]
    if local_login is not None:
        container = home / ".legion/agents/claude-box"
        local = home / ".legion/agents/local-a"
        agents.extend([{"id": "claude-box", "tool": "claude", "worker": "container", "configDir": str(container)}, {"id": "local-a", "tool": "codex", "configDir": str(local)}])
        write(container / ".credentials.json", "")
    if local_login:
        write(home / ".legion/agents/local-a/auth.json", "")
    write(home / ".legion/configuration/personalisation.json", json.dumps({"schemaVersion": 1, "workers": [{"id": "build-box", "identity": "5b1e" * 8}], "agents": agents, "channels": []}))
    report = status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert report.settings.state == "ok", report.problems
    assert run(["--home", str(home), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    heading = "Next: add a local account" if local_login is None else "Next: set up your Guardian"
    assert any(line.startswith(heading) for line in lines)
    assert [line.split("account signin ", 1)[1] for line in lines if "account signin " in line] == (["local-a"] if local_login is False else [])
    assert "Or sign in to another of your accounts." not in lines


def test_container_status_uses_ready_file_without_presence_only_signin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugin"
    skills = REPO / "plugins/legion/skills"
    shutil.copytree(skills, plugin / "skills", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(REPO / "plugins/legion/tools.json", plugin / "tools.json")
    tool_file = plugin / "skills/legion-claude/tool.json"
    tool = json.loads(tool_file.read_text(encoding="utf-8"))
    tool["identityEnvironment"].pop("localPresenceOnly")
    write(tool_file, json.dumps(tool))
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    home = tmp_path / "home"
    folder = home / ".legion/agents/claude-box"
    write(
        home / ".legion/configuration/personalisation.json",
        json.dumps({"schemaVersion": 1, "agents": [{"id": "claude-box", "tool": "claude", "worker": "container", "configDir": str(folder)}], "channels": []}),
    )
    [account] = status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).accounts
    assert account.login_file_present is False
    write(folder / ".credentials.json", "")
    [account] = status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).accounts
    assert account.login_file_present is True


@pytest.mark.integration
def test_status_reads_active_and_unclosed_dispatches_for_this_repository(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    args = ["--home", str(home), "status"]
    now = time.time()
    assert reserve(home, "active", repo=repo, requested_at=now - 10)
    assert _journal.claim(home, "active", 234, now)
    assert reserve(home, "recent", repo=repo, requested_at=now - 5)
    assert _journal.claim(home, "recent", 235, now)
    assert _journal.finish(home, "recent", 235, "done", exit_code=0)
    assert reserve(home, "old", repo=repo)
    assert _journal.claim(home, "old", 236, now)
    assert _journal.finish(home, "old", 236, "done", exit_code=0)
    assert reserve(home, "closed", repo=repo)
    assert _journal.claim(home, "closed", 237, now)
    assert _journal.finish(home, "closed", 237, "done", exit_code=0)
    assert reserve(home, "elsewhere", repo=repo.with_name("other"))
    with closing(sqlite3.connect(dispatch_journal(home))) as db, db:
        db.execute("UPDATE dispatches SET ended_at = ?, request = json_remove(request, '$.intent') WHERE id = 'old'", (now - 86_401,))
        db.execute("UPDATE dispatches SET closed_at = ? WHERE id = 'closed'", (now,))
    expected = []
    for id, state in (("active", "running"), ("recent", "done"), ("old", "done")):
        stored = _journal.get(home, id)
        assert stored is not None
        started = datetime.fromtimestamp(stored["started_at"], UTC).isoformat().replace("+00:00", "Z")
        expected.append(
            {
                "id": id,
                "task": "Task 4 · Journal",
                "intent": None if id == "old" else JOURNAL_INTENT,
                "account": "claude-a",
                "mode": "build",
                "state": state,
                "started": started,
                "report": str(home / "wt/.legion/temp/report.md"),
            }
        )
    before = snapshot(home)
    assert run([*args, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    [recent] = report["recent_dispatches"]
    assert recent["id"] == "closed"
    assert recent["intent"] == JOURNAL_INTENT
    rows = report["dispatches"]
    assert rows == expected
    assert run(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("Dispatches ─") for line in lines)
    assert JOURNAL_INTENT not in "\n".join(lines)
    assert not any(line.startswith("closed  ") for line in lines)
    for row in rows:
        assert any(all(value in line for key, value in row.items() if key not in ("intent", "report")) and "~/wt/.legion/temp/report.md" in line for line in lines)
    assert snapshot(home) == before


def test_recent_dispatches_use_the_end_time_and_require_closure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    monkeypatch.setenv("PATH", str(tmp_path))
    now = datetime(2024, 1, 3, tzinfo=UTC).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    for id in ("boundary", "expired", "unclosed", "active"):
        assert reserve(home, id, repo=repo, requested_at=now - 90_001)
    with closing(sqlite3.connect(dispatch_journal(home))) as db, db:
        db.executemany(
            "UPDATE dispatches SET state = 'done', started_at = ?, ended_at = ?, closed_at = ? WHERE id = ?",
            [(now - 90_000, now - 86_400, now, "boundary"), (now - 90_000, now - 86_401, now, "expired"), (now - 60, now, None, "unclosed")],
        )
        db.execute("UPDATE dispatches SET request = json_remove(request, '$.intent') WHERE id = 'boundary'")
    before = snapshot(home)
    report = status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).model_dump()
    assert [row["id"] for row in report["dispatches"]] == ["active", "unclosed"]
    assert all("ended" not in row for row in report["dispatches"])
    assert report["recent_dispatches"] == [
        {
            "id": "boundary",
            "task": "Task 4 · Journal",
            "intent": None,
            "account": "claude-a",
            "mode": "build",
            "state": "done",
            "started": "2024-01-01T23:00:00Z",
            "report": str(home / "wt/.legion/temp/report.md"),
            "ended": "2024-01-02T00:00:00Z",
        }
    ]
    assert snapshot(home) == before


def test_status_keeps_open_dispatches_when_recent_history_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    monkeypatch.setenv("PATH", str(tmp_path))
    assert reserve(home, "open", repo=repo)
    assert reserve(home, "closed", repo=repo)
    path = dispatch_journal(home)
    now = time.time()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE dispatches SET state = 'done', ended_at = ?, closed_at = ?, request = '{}' WHERE id = 'closed'", (now, now))
    report = status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert [row.id for row in report.dispatches] == ["open"]
    assert report.recent_dispatches == []
    assert report.warnings == [f"{path} is not a readable journal; move it aside"]


def test_recent_dispatches_keep_the_newest_twenty_for_this_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    monkeypatch.setenv("PATH", str(tmp_path))
    now = int(time.time())
    for index in range(22):
        assert reserve(home, f"run-{index}", repo=repo if index < 21 else tmp_path / "other", requested_at=now - 60)
    with closing(sqlite3.connect(dispatch_journal(home))) as db, db:
        db.executemany(
            "UPDATE dispatches SET state = 'failed', ended_at = ?, closed_at = ? WHERE id = ?",
            [(now - 22 + index, now, f"run-{index}") for index in range(22)],
        )
    report = status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).model_dump()
    assert report["dispatches"] == []
    assert [row["id"] for row in report["recent_dispatches"]] == [f"run-{index}" for index in range(20, 0, -1)]


@pytest.mark.integration
def test_status_lists_channel_to_guardian_in_text_and_json(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    seed_guardian(home, "keeper", "# Keeper\n")
    assert run(["--home", str(home), "status"]) == 0
    assert "main     telegram  keeper    claude, codex" in capsys.readouterr().out.splitlines()
    assert run(["--home", str(home), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["channels"] == [{"id": "main", "kind": "telegram", "guardian": "keeper", "tools": ["claude", "codex"]}]


@pytest.mark.integration
def test_status_shows_session_activity_with_channel_binding_in_its_own_section(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    seed_guardian(home, "keeper", "# Keeper\n")
    launch_id = register_launch(home, tool="codex", account="codex-a", repo=repo, guardian="keeper", session=True)
    path = home / ".legion/run" / f"{launch_id}.launch"
    receipt = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(receipt | {"channel": "main", "channelKind": "telegram"}), encoding="utf-8")
    location = str(repo.resolve())
    identifier = receipt["sessionId"]
    session = SessionStore(home).read_session(identifier)
    assert run(["--home", str(home), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["guardians"] == [
        {"id": "keeper", "sessions": [{"id": identifier, "repository": location, "last_activity": session.last_activity.isoformat().replace("+00:00", "Z")}]}
    ]
    assert run(["--home", str(home), "status", "--width", "160"]) == 0
    output = capsys.readouterr().out
    assert identifier in output
    assert "active just now" in output


@pytest.mark.integration
def test_status_text_keeps_the_report_facts(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "macos")
    repo, home = parity_home
    seed_guardian(home, "keeper", "# Keeper\n")
    before = snapshot(home), snapshot(repo)
    report = status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert (snapshot(home), snapshot(repo)) == before
    assert report.knowledge.state == "not asked"
    assert run(["--home", str(home), "status"]) == 0
    output = capsys.readouterr().out
    for row in report.outlanders:
        folder = Path(row.config_dir).relative_to(home).as_posix()
        assert any(row.tool in line and f"~/{folder}" in line and "Legion not installed" in line for line in output.splitlines())
    assert any(line.split() == ["claude-a", "claude", "local", "legion", "missing", "~/.claude"] for line in output.splitlines())
    assert any(line.split() == ["codex-a", "codex", "local", "legion", "missing", "~/.codex"] for line in output.splitlines())
    assert any(line.split() == ["copilot-box", "copilot", "container", "login", "checked", "at", "run"] for line in output.splitlines())
    assert "main     telegram  keeper    claude, codex" in output
    assert any(line.split() == ["keeper", "none"] for line in output.splitlines())
    facts = {line.split()[0]: line.split()[-1] for line in output.splitlines() if line.startswith(("Repository ", "Newest tag ", "Handoff ", "Backlog "))}
    assert facts == {"Repository": "Shared", "Newest": "none", "Backlog": "0"}
    assert report.repository.mode == "Shared"
    assert report.repository.newest_tag is None
    assert report.problems == []


@pytest.mark.integration
def test_status_reads_repository_facts_from_a_subfolder(parity_home: tuple[Path, Path]) -> None:
    repo, home = parity_home
    seed(repo)
    folder = repo / "src"
    folder.mkdir()
    at_root = status(repo, home, check_uv=False, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    in_folder = status(folder, home, check_uv=False, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert at_root.repository.mode == "Shared"
    assert at_root.strategy is not None
    assert at_root.strategy.goal is not None
    assert in_folder.repository == at_root.repository
    assert in_folder.strategy == at_root.strategy


@pytest.mark.integration
@pytest.mark.parametrize("case", ["none", "no-session", "here", "elsewhere"])
def test_status_lists_valid_guardians_without_a_repository_assignment(parity_home: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], case: str) -> None:
    repo, home = parity_home
    guardians = home / ".legion/guardians"
    write(guardians / "Bad-ID/profile.md", "# Invalid\n")
    (guardians / "incomplete").mkdir()
    if case != "none":
        seed_guardian(home, "keeper", "# Keeper\n")
    location = repo if case == "here" else tmp_path / "other repo"
    session = SessionStore(home).create_session("keeper", "codex", "codex-a", location) if case in ("here", "elsewhere") else None
    registration = registered(home, account=("codex", "codex-a", "member"))
    version = json.loads((REPO / "plugins/legion/plugin.json").read_text(encoding="utf-8-sig"))["version"]
    write(home / ".legion/version", f"{version}\n")
    with registration:
        before = snapshot(home), snapshot(repo)
        assert run(["--home", str(home), "status", "--json"]) == 0
        report = json.loads(capsys.readouterr().out)["data"]
        sessions = [{"id": session.id, "repository": str(session.folder), "last_activity": session.last_activity.isoformat().replace("+00:00", "Z")}] if session else []
        assert report["guardians"] == ([] if case == "none" else [{"id": "keeper", "sessions": sessions}])
        assert "guardian" not in report["repository"]
        assert (snapshot(home), snapshot(repo)) == before
        assert run(["--home", str(home), "status"]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert all("Assigned Guardian" not in line for line in lines)
        if case == "none":
            assert "None available. See Problems." in lines
        else:
            expected = session.id if session else "none"
            assert any(line.split()[:2] == ["keeper", expected] for line in lines)
        assert (snapshot(home), snapshot(repo)) == before


@pytest.mark.integration
def test_status_agrees_on_the_five_newest_sessions_and_warns_once_for_a_damaged_record(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    monkeypatch.delenv("LEGION_LAUNCH_ID", raising=False)
    monkeypatch.setenv("LEGION_HOME", str(home))
    for guardian in ("keeper", "river"):
        seed_guardian(home, guardian, f"# {guardian}\n")
    newest = []
    for index in range(7):
        session = SessionStore(home).create_session("keeper" if index % 2 else "river", "codex", "codex-a", repo)
        stamp = time.time() - 86400 + 60 * index
        os.utime(SessionStore(home).sessions_folder() / session.id / "session.json", (stamp, stamp))
        newest.insert(0, session.id)
    damaged = SessionStore(home).create_session("keeper", "codex", "codex-a", repo)
    (SessionStore(home).sessions_folder() / damaged.id / "session.json").write_bytes(b"broken")
    args = ["status"]
    assert run([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    rows = [session for guardian in data["guardians"] for session in guardian["sessions"]]
    assert {row["id"] for row in rows} == set(newest[:5])
    assert len(rows) == 5
    assert all(set(row) == {"id", "repository", "last_activity"} for row in rows)
    assert data["more_sessions"] == 2
    assert sum(f"session {damaged.id} record is unreadable" in warning for warning in data["warnings"]) == 1

    assert run(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert f"2 more: legion --home {owner_shell_literal(str(home))} session list" in lines
    assert [line.split()[1] for line in lines if line.split()[:1] in (["keeper"], ["river"]) and "active" in line] == newest[:5]


@pytest.mark.integration
def test_status_handoff_uses_calling_session(parity_home: tuple[Path, Path]) -> None:
    repo, home = parity_home
    assert status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).repository.handoff is None
    seed_guardian(home, "keeper", "# Keeper\n")
    caller_id = register_launch(home, repo=repo, guardian="keeper", session=True)
    caller = read_guardian_launch(home, caller_id)
    assert caller is not None
    latest = SessionStore(home).create_session("keeper", "codex", "codex-a", repo)
    SessionStore(home).save_handoff(latest.id, "## Now\nRecent work.", tags=SessionStore(home).read_handoff(latest.id).tags)
    assert status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).repository.handoff is None
    assert status(repo, home, caller=caller, guardian_store=GuardianStore(home), session_store=SessionStore(home)).repository.handoff == "missing"
    path = SessionStore(home).sessions_folder() / caller.session_id / "handoff.md"
    path.write_bytes(b"")
    assert status(repo, home, caller=caller, guardian_store=GuardianStore(home), session_store=SessionStore(home)).repository.handoff == "empty"
    assert status(repo.parent, home, caller=caller, guardian_store=GuardianStore(home), session_store=SessionStore(home)).repository.handoff == "empty"
    path.write_bytes(b"\xff")
    report = status(repo, home, caller=caller, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert report.repository.handoff == "damaged"
    assert any(f"damaged handoff at {path}" in warning for warning in report.warnings)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def settings(home: Path) -> PersonalisationSettings:
    data = {
        "schemaVersion": 1,
        "agents": [{"id": "claude-a", "tool": "claude", "configDir": "~/.claude"}, {"id": "codex-a", "tool": "codex", "configDir": "~/.codex-work"}],
        "channels": [{"id": "my-telegram", "kind": "telegram", "target": "123", "guardian": "keeper"}],
    }
    write(home / ".legion/configuration/personalisation.json", json.dumps(data))
    return PersonalisationSettings.model_validate(data)


def git(repo: Path, *words: str) -> None:
    executable = shutil.which("git")
    assert executable is not None
    result = subprocess.run([executable, "-C", str(repo), *words], stdin=subprocess.DEVNULL, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def scaffold(repo: Path) -> Path:
    legion = repo / ".legion"
    for file in REQUIRED:
        write(legion / file, "fixture")
    return legion


# Status output, settings, PATH, ownership, tracking and read-only behavior.
def test_status_without_settings_is_native_and_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    home = tmp_path / "home"
    assert run(["--home", str(home), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "No accounts yet."
    assert "No Guardians yet." in lines
    assert any(line.startswith("Next: add your first account ─") for line in lines)
    assert "repo none" not in lines
    assert not any(line.startswith("Knowledge") for line in lines)
    assert run(["--home", str(home), "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["settings"]["state"] == "missing"
    assert report["problems"] == []


@pytest.mark.parametrize(
    "field",
    ["extra", "row-extra", "tool", "worker", "configDir", "guest", "reserved-worker", "provider.kind", "provider.endpoint", "provider.default", "provider.alias", "target"],
)
def test_status_names_rows_without_echoing_misplaced_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], field: str) -> None:
    token = "sk-" + "a" * 48
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    agent: dict[str, object] = {"id": "account-a", "tool": "claude", "configDir": "~/.account-a"}
    channel: dict[str, object] = {"id": "channel-a", "kind": "telegram", "target": "1", "guardian": "keeper"}
    data: dict[str, object] = {"schemaVersion": 1, "agents": [agent], "channels": [channel]}
    expected = "account account-a"
    if field == "extra":
        data[token] = token
        expected = "unexpected setting"
    elif field == "row-extra":
        agent[token] = token
    elif field == "target":
        channel["target"] = [token]
        expected = "channel channel-a"
    elif field == "reserved-worker":
        data["workers"] = [{"id": "local", "identity": token}]
        del agent["configDir"]
        agent["worker"] = "local"
    elif field.startswith("provider."):
        deployment = {"name": "fixture"}
        provider: dict[str, object] = {"kind": "foundry", "endpoint": "https://example.test", "default": "fixture", "deployments": [deployment]}
        key = field.removeprefix("provider.")
        if key == "alias":
            deployment[key] = token
        else:
            provider[key] = token
        agent["provider"] = provider
    else:
        if field == "worker":
            del agent["configDir"]
        agent[field] = [token] if field == "configDir" else token
    seed_guardian(tmp_path, "keeper", "# Keeper\n")
    write(tmp_path / ".legion/configuration/personalisation.json", json.dumps(data))
    stamp = write(tmp_path / ".legion/version", "0.0.0\n") if field == "tool" else None
    args = ["--home", str(tmp_path), "status"]
    assert run([*args, "--json"]) == 0
    output = capsys.readouterr()
    assert token not in output.out + output.err
    report = json.loads(output.out)["data"]
    assert report["settings"]["state"] == "invalid"
    assert expected.casefold() in report["problems"][0]["problem"].casefold()

    assert run(args) == 0
    output = capsys.readouterr()
    assert token not in output.out + output.err
    assert output.err == ""
    assert "Settings  ~/.legion/configuration/personalisation.json" in output.out
    if stamp is not None:
        assert stamp.read_text(encoding="utf-8") == "0.0.0\n"


def test_status_warns_about_stray_bot_token_files_with_invalid_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    folder = tmp_path / "custom-account"
    channel = next(kind for kind in _validate.load_descriptors(ChannelDescriptor, "channel.json") if kind.id == "telegram")
    state = channel.states["claude"]
    write(folder / state.folder / state.token_file, "fixture")
    stock_token = write(tmp_path / ".claude" / state.folder / state.token_file, "fixture")
    account = {"id": "account-a", "tool": "claude", "configDir": str(folder)}
    path = write(
        tmp_path / ".legion/configuration/personalisation.json",
        json.dumps({"schemaVersion": 1, "agents": [account, account], "channels": []}),
    )
    report = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
    assert len(report.problems) == 1
    [warning] = report.warnings
    assert warning.startswith(str(stock_token))
    args = ["--home", str(tmp_path), "status"]
    for flags in ([], ["--json"]):
        assert run([*args, *flags]) == 0
        output = capsys.readouterr()
        assert output.err == warning + "\n"
        if flags:
            assert json.loads(output.out)["data"]["warnings"] == [warning]
        else:
            assert warning not in output.out
    path.write_text(json.dumps({"schemaVersion": 1, "agents": [account], "channels": []}), encoding="utf-8")
    report = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
    assert any(warning.startswith(str(folder)) for warning in report.warnings)
    assert report.problems == []


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("personalisation/valid-owner.json", []),
        ("personalisation/valid-foundry.json", []),
        ("project/valid.json", []),
        ("personalisation/invalid-tool.json", ["unknown tool"]),
        ("personalisation/invalid-version.json", ["schemaVersion: Field required"]),
        ("personalisation/invalid-duplicate.json", ["duplicates account"]),
        ("personalisation/invalid-id.json", ["agents[0].id: String should match pattern"]),
        ("personalisation/invalid-foundry-default.json", ["provider.default: does not match a deployment"]),
        (
            "personalisation/invalid-foundry-alias.json",
            [
                "duplicate deployment name",
                "duplicate deployment alias",
                "tool does not support this alias",
                "duplicate deployment name",
                "duplicate deployment alias",
                "tool does not support this alias",
            ],
        ),
        ("settings/invalid-channels.json", ["duplicates channel", "unknown channel kind"]),
        ("settings/invalid-schema-multi.json", ["schemaVersion:", "agents[0].id:", "agents[0].configDir: Field required", "unexpected setting"]),
        ("settings/invalid-provider-kind.json", ["unknown tool", "unsupported provider"]),
        ("settings/invalid-project.json", ["schemaVersion:", "unexpected setting"]),
        ("settings/malformed.json", ["invalid JSON"]),
        ("settings/duplicate-key.json", ["duplicate key"]),
        ("settings/utf16-le.json", []),
        ("settings/utf16-be.json", []),
    ],
)
def test_status_checks_settings_and_project_fixtures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture: str, expected: list[str]) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    project = Path(fixture).name in {"valid.json", "invalid-project.json", "duplicate-key.json", "utf16-le.json", "utf16-be.json"}
    path = tmp_path / (_repository.PROJECT_FILE if project else ".legion/configuration/personalisation.json")
    path.parent.mkdir(parents=True)
    shutil.copyfile(FIXTURES / fixture, path)
    for guardian in ("keeper", "other"):
        seed_guardian(tmp_path, guardian, "# Guardian\n")
    report = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
    found = [item["problem"] for item in report.problems]
    assert len(found) == len(expected)
    assert all(wanted in problem for wanted, problem in zip(expected, found, strict=True))
    assert all(item["fix"] for item in report.problems)


def test_status_accepts_utf8_bom_and_crlf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    write(tmp_path / ".legion/configuration/personalisation.json", '\ufeff{\r\n"schemaVersion":1,"agents":[],"channels":[]}\r\n')
    assert status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems == []


@pytest.mark.parametrize(
    ("document", "problem", "fix"),
    [
        (b'{"schemaVersion":1,"agents":[],"channels":[]}\xff', "unreadable text encoding", "UTF-8"),
        (b'{"schemaVersion":1,"agents":[],"channels":[],"reread_hours":1,"reread_hours":2}', "duplicate key", "one entry for each key"),
        (b"[" * 1200 + b"]" * 1200, "invalid JSON", "bundled schema"),
        (b'{"schemaVersion":1,"agents":[],"channels":[],"extra":' + b"[" * 250 + b"]" * 250 + b"}", "invalid JSON", "bundled schema"),
        (b'{"schemaVersion":' + b"9" * 5000 + b',"agents":[],"channels":[]}', "invalid JSON", "bundled schema"),
        (b'{"schemaVersion":99,"agents":[],"channels":[]}', "newer settings format", "Update Legion"),
    ],
)
def test_status_distinguishes_file_format_problems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, document: bytes, problem: str, fix: str) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    file = tmp_path / ".legion/configuration/personalisation.json"
    file.parent.mkdir(parents=True)
    file.write_bytes(document)
    [finding] = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems
    assert problem in finding["problem"]
    assert fix in finding["fix"]


@pytest.mark.parametrize("failure", ["directory", "inaccessible", "encoding"])
def test_status_reports_an_unreadable_project_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    project = tmp_path / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    original_stat = Path.lstat

    def denied(path: Path) -> os.stat_result:
        if path == project:
            raise PermissionError("fixture")
        return original_stat(path)

    with monkeypatch.context() as access:
        if failure == "directory":
            project.mkdir()
        elif failure == "inaccessible":
            project.touch()
            access.setattr(Path, "lstat", denied)
        else:
            project.write_bytes(b"\xff")
        [problem] = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems
        assert "project.json" in problem["problem"]
        assert {"directory": "readable JSON file", "inaccessible": "access", "encoding": "UTF-8"}[failure] in problem["fix"]
    if failure == "directory":
        project.rmdir()
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    assert status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems == []


@pytest.mark.integration
def test_status_reports_a_linked_project_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    target = write(tmp_path / "target/project.json", '{"schemaVersion":1}').parent
    project = tmp_path / _repository.PROJECT_FILE
    project.parent.parent.mkdir()
    if sys.platform == "win32":
        _winapi.CreateJunction(str(target), str(project.parent))
    else:
        project.parent.symlink_to(target, target_is_directory=True)
    [problem] = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems
    assert problem["problem"] == "project.json is reached through a link"


@pytest.mark.parametrize("field", ["kind", "endpoint", "deployments", "extra", "deployment-extra", "alias", "command"])
def test_status_checks_invalid_foundry_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    data = json.loads((FIXTURES / "personalisation/valid-foundry.json").read_text(encoding="utf-8"))
    agent = data["agents"][5]
    provider = agent["provider"]
    match field:
        case "kind":
            provider["kind"] = "bedrock"
        case "endpoint":
            provider["endpoint"] += "/anthropic/"
        case "deployments":
            provider["deployments"] = []
        case "extra":
            provider["extra"] = "fixture"
        case "deployment-extra":
            provider["deployments"][0]["extra"] = "fixture"
        case "alias":
            provider["deployments"][0]["alias"] = "other"
        case "command":
            agent["command"] = "fixture"
    write(tmp_path / ".legion/configuration/personalisation.json", json.dumps(data))
    [problem] = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems
    assert "agents[5]" in problem["problem"]
    assert agent["id"] in problem["problem"]


@pytest.mark.parametrize("system", ["linux", "windows", "macos"])
def test_status_checks_tool_placement_and_worker_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    worker = {"id": "fixture-worker", "identity": "a" * 32, "os": system}
    data = {"schemaVersion": 1, "agents": [{"id": "copilot-a", "tool": "copilot", "worker": "fixture-worker"}], "channels": [], "workers": [worker, worker]}
    write(tmp_path / ".legion/configuration/personalisation.json", json.dumps(data))
    assert [item["problem"] for item in status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems] == [
        "personalisation.json: Worker fixture-worker (workers[1]) duplicates worker fixture-worker (workers[0])",
    ]


def test_status_checks_channel_ownership(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    row = {"kind": "telegram", "target": "1", "guardian": "keeper"}
    data = {"schemaVersion": 1, "agents": [], "channels": [row | {"id": name} for name in ("first", "second", "third")]}
    path = write(tmp_path / ".legion/configuration/personalisation.json", json.dumps(data))
    profile = seed_guardian(tmp_path, "keeper", "# Keeper\n")
    assert [item["problem"] for item in status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems] == [
        f"personalisation.json: Channel {name} (channels[{index}]) conflicts with channel first (channels[0]). Guardian keeper already owns a channel of this kind"
        for index, name in enumerate(("second", "third"), start=1)
    ]
    del data["channels"][1:]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems == []
    profile.unlink()
    report = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
    assert [item["problem"] for item in report.problems] == [
        "keeper/profile.md is missing",
        "personalisation.json channels[0].guardian (channel first): Guardian keeper has no usable profile",
    ]
    assert "create profile.md with the Guardian's instructions" in report.problems[0]["fix"]
    write(profile, "# Keeper\n")
    assert status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems == []
    assert [channel.guardian for channel in report.channels] == ["keeper"]
    profile.unlink()
    profile.mkdir()
    assert "directory at profile.md aside" in status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems[0]["fix"]
    profile.rmdir()
    write(profile, "# Keeper\n")
    token = "sk-" + "a" * 48
    data["channels"][0]["guardian"] = token
    path.write_text(json.dumps(data), encoding="utf-8")
    report = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
    assert report.channels == []
    assert token not in report.model_dump_json()


@pytest.mark.parametrize("invalid", [None, '{"name":"Keeper","duties":[]}'])
def test_status_names_a_fix_for_missing_or_invalid_guardian_details(tmp_path: Path, invalid: str | None) -> None:
    profile = seed_guardian(tmp_path, "keeper", "# Keeper\n")
    metadata = profile.with_name("guardian.json")
    if invalid is None:
        metadata.unlink()
    else:
        metadata.write_text(invalid, encoding="utf-8")
    [problem] = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).problems
    assert problem["problem"].startswith("keeper/guardian.json")
    fix = "Run legion --guardian keeper in a terminal" if invalid is None else "Restore a regular guardian.json"
    assert problem["fix"].startswith(fix)


def test_status_keeps_a_guardian_with_a_broken_record_and_its_channel(tmp_path: Path) -> None:
    profile = seed_guardian(tmp_path, "keeper", "# Keeper\n")
    write(profile.with_name("guardian.json"), '{"name":"Keeper","duties":["developer"],}')
    channel = {"id": "first", "kind": "telegram", "target": "1", "guardian": "keeper"}
    write(tmp_path / ".legion/configuration/personalisation.json", json.dumps({"schemaVersion": 1, "agents": [], "channels": [channel]}))

    report = status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))

    assert [row.id for row in report.guardians] == ["keeper"]
    assert [row.guardian for row in report.channels] == ["keeper"]
    assert report.problems == [
        {"problem": "keeper/guardian.json is unreadable", "fix": "Restore a regular guardian.json with a name and one or more duties"},
    ]


@pytest.mark.integration
def test_status_combines_channel_row_guardian_and_project_problems(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    project = write(repo / _repository.PROJECT_FILE, '{"schemaVersion":42}')
    path = home / ".legion/configuration/personalisation.json"
    shutil.copyfile(FIXTURES / "settings/channel-rows.json", path)
    write(home / ".legion/guardians/incomplete/notes.md", "Notes without a profile.")
    nested = repo / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    originals = {file: file.read_bytes() for file in (path, project)}
    args = ["--home", str(home), "status"]
    assert run([*args, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    expected = [
        "personalisation.json channels[0].guardian (channel old): Field required",
        "personalisation.json channels[0] (channel old): unexpected setting",
        "personalisation.json channels[1].guardian",
        "personalisation.json channels[1] (channel mixed): unexpected setting",
        "personalisation.json: unexpected setting",
        "incomplete/profile.md is missing",
        "project.json schemaVersion:",
    ]
    assert len(report["problems"]) == len(expected)
    assert all(problem["problem"].startswith(prefix) for problem, prefix in zip(report["problems"], expected, strict=True))
    assert run(args) == 0
    output = capsys.readouterr()
    assert output.err == ""
    problems = output.out.split("\nProblems ─", 1)[1].splitlines()[1:]
    assert [line for line in problems if line] == [
        *(line for item in report["problems"] for line in [item["problem"].rstrip(".") + ".", "Fix: " + item["fix"].rstrip(".") + "."]),
        "7 problems found.",
    ]
    assert {file: file.read_bytes() for file in originals} == originals


@pytest.mark.parametrize("home_source", ["flag", "default", "session"])
def test_status_checks_guardians_in_the_selected_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], home_source: str) -> None:
    home = tmp_path / "home"
    root = home / ".legion/guardians"
    write(root / "missing-profile/notes.md", "Notes without a profile.")
    (root / "deleted").mkdir()
    (root / "Bad-ID").mkdir()
    (root / "stray.txt").touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("USERPROFILE" if sys.platform == "win32" else "HOME", str(home if home_source == "default" else tmp_path))
    if home_source == "default":
        monkeypatch.delenv("LEGION_HOME", raising=False)
    else:
        monkeypatch.setenv("LEGION_HOME", str(home if home_source == "session" else tmp_path))
    args = ["--home", str(home)] if home_source == "flag" else []
    assert run([*args, "status", "--json"]) == 0
    problems = json.loads(capsys.readouterr().out)["data"]["problems"]
    assert len(problems) == 2
    assert any("Bad-ID" in item["problem"] for item in problems)
    assert any("missing-profile/profile.md" in item["problem"] for item in problems)


def test_status_points_to_problems_when_a_guardian_is_damaged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    write(home / ".legion/guardians/keeper/notes.md", "Notes without a profile.")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    assert run(["--home", str(home), "status", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "None available. See Problems." in out.splitlines()
    assert "keeper/profile.md is missing." in out
    assert "No Guardians yet" not in out


def test_status_shortens_home_paths_in_text_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    inside = str(home / ".legion/agents/codex-a")
    outside = str(tmp_path / "home-other/agents/codex-b")
    data = {
        "schemaVersion": 1,
        "agents": [{"id": name, "tool": "codex", "configDir": folder} for name, folder in [("codex-a", inside), ("codex-b", outside)]],
        "channels": [],
    }
    write(home / ".legion/configuration/personalisation.json", json.dumps(data))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    args = ["--home", str(home), "status"]

    assert run([*args, "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "~/.legion/agents/codex-a" in out
    assert inside not in out
    assert outside in out

    assert run([*args, "--json"]) == 0
    accounts = json.loads(capsys.readouterr().out)["data"]["accounts"]
    assert [account["config_dir"] for account in accounts] == [inside, outside]


@pytest.mark.integration
def test_status_refuses_a_linked_guardians_folder(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    home = tmp_path / "home"
    guardians = home / ".legion/guardians"
    guardians.parent.mkdir(parents=True)
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(guardians))
    else:
        guardians.symlink_to(outside, target_is_directory=True)
    [problem] = status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).problems
    assert problem["problem"] == "guardians is a link; use a real folder"


@pytest.mark.parametrize("broken", ["invalid", "extra", "unreadable"])
def test_status_tells_broken_settings_from_missing_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], broken: str) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    home = tmp_path / "home"
    file = home / ".legion/configuration/personalisation.json"
    if broken == "invalid":
        write(file, '{"private-sentinel": ')
    elif broken == "extra":
        write(file, json.dumps({"schemaVersion": 1, "agents": [], "channels": [], "private-sentinel": "private-sentinel"}))
    else:
        (file / "private-sentinel").mkdir(parents=True)
    stamp = home / ".legion/version"
    write(stamp, "0.0.1\n")
    assert run(["--home", str(home), "status"]) == 0
    output = capsys.readouterr()
    expected = {"invalid": "invalid JSON", "extra": "unexpected setting", "unreadable": "cannot be read"}[broken]
    problem, fix, count = output.out.splitlines()[-3:]
    assert "personalisation.json" in problem
    assert expected in problem
    assert fix.startswith("Fix: ")
    assert count == "1 problem found."
    assert output.err == ""
    assert stamp.read_text(encoding="utf-8") == "0.0.1\n"
    assert "private-sentinel" not in output.out + output.err
    assert run(["--home", str(home), "status", "--json"]) == 0
    answer = capsys.readouterr().out
    settings = json.loads(answer)["data"]["settings"]
    assert (settings["state"], settings["path"]) == ("unreadable" if broken == "unreadable" else "invalid", str(file))
    assert "private-sentinel" not in answer


def snapshot(home: Path) -> dict[Path, tuple[bytes, int]]:
    return {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in home.rglob("*") if path.is_file()}


def test_configured_status_preserves_home_and_never_launches_a_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "linux")
    home = tmp_path / "home"
    seed_guardian(home, "keeper", "# Keeper\n")
    configured = settings(home)
    configured.knowledge_enabled = True
    write(home / ".legion/configuration/personalisation.json", configured.model_dump_json(by_alias=True, exclude_none=True))
    write(home / ".claude/plugins/cache/ps-legion-marketplace/legion/0.6.0/plugin.json", '{"name":"legion","version":"0.6.0"}')
    write(home / ".claude/plugins/cache/llm-wiki/wiki/1.0.0/.claude-plugin/plugin.json", '{"name":"wiki","version":"1.0.0"}')
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.chdir(tmp_path)

    def refuse(*_args: object, **_kwargs: object) -> None:
        pytest.fail("status started a process without a tracked repository")

    monkeypatch.setattr(_repository, "run_command", refuse)
    before = snapshot(home)
    assert run(["--home", str(home), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("claude-a") and "legion 0.6.0, sign-in needed" in line and line.endswith("~/.claude") for line in lines)
    assert any(line.startswith("codex-a") and "legion missing" in line and line.endswith("~/.codex-work") for line in lines)
    assert any(line.split() == ["my-telegram", "telegram", "keeper", "claude,", "codex"] for line in lines)
    assert any(line.split() == ["keeper", "none"] for line in lines)
    assert any(line.split() == ["Knowledge", "on"] for line in lines)
    assert any(line.split() == ["Knowledge", "hub", "missing:", "~/.legion/knowledge"] for line in lines)
    assert any(line.split() == ["Wiki", "plugin", "missing", "in", "codex-a"] for line in lines)
    assert snapshot(home) == before


@pytest.mark.parametrize("words", [["--yes"], ["extra"], ["--repo", "elsewhere"]])
def test_status_rejects_unknown_arguments(words: list[str]) -> None:
    assert run(["status", *words]) == 2


def test_status_defaults_to_fenced_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path.home()
    settings(home)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert [agent.id for agent in status(tmp_path, guardian_store=GuardianStore(home), session_store=SessionStore(home)).accounts] == ["claude-a", "codex-a"]


@pytest.mark.integration
def test_repository_requires_complete_tracked_scaffold_and_inner_private_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path / ".legion/temp/scratch", "fixture")
    assert status_service.repository_status(tmp_path).mode == "none"
    legion = scaffold(tmp_path)
    assert status_service.repository_status(tmp_path).mode == "none"
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "add", "--", *[f".legion/{file}" for file in REQUIRED])
    assert status_service.repository_status(tmp_path).mode == "Shared"
    git(tmp_path, "rm", "--cached", "--quiet", "--", ".legion/scripts/index.md")
    assert status_service.repository_status(tmp_path).mode == "none"
    git(tmp_path, "add", "--", ".legion/scripts/index.md")
    for file in REQUIRED:
        path = legion / file
        path.unlink()
        assert status_service.repository_status(tmp_path).mode == "none"
        write(path, "fixture")
    git(legion, "init", "--quiet")
    assert status_service.repository_status(tmp_path).mode == "none"
    git(legion, "add", "--", *REQUIRED)
    assert status_service.repository_status(tmp_path).mode == "Private"
    before = snapshot(legion)
    assert status_service.repository_status(tmp_path).mode == "Private"
    assert snapshot(legion) == before

    home = tmp_path / "home"
    settings(home)
    write(home / ".legion/guardians/keeper/profile.md", "# Keeper\n")
    write(legion / "configuration/project.json", '{"schemaVersion":1}')
    write(head_file(tmp_path), '{"last":"0abcdefghi","pending":null}')
    monkeypatch.chdir(tmp_path)
    assert run(["--home", str(home), "status", "--no-color"]) == 0
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["Repository", "Private"] in lines
    assert ["Newest", "tag", "0abcdefghi"] in lines
    assert all("Handoff" not in line for line in lines)


def head_file(repo: Path) -> Path:
    return _guard.guard_path(repo).parent / "legion/head.json"


def test_status_shows_the_newest_tag_and_writes_nothing(parity_home: tuple[Path, Path]) -> None:
    repo, home = parity_home
    assert not head_file(repo).parent.exists()
    before = snapshot(home), snapshot(repo), sorted(head_file(repo).parent.parent.iterdir())
    assert status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).repository.newest_tag is None
    assert (snapshot(home), snapshot(repo), sorted(head_file(repo).parent.parent.iterdir())) == before
    write(head_file(repo), '{"last":"0abcdefghi","pending":null}')
    before = snapshot(home), snapshot(repo), head_file(repo).read_bytes()
    report = status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert report.repository.newest_tag == "0abcdefghi"
    assert (snapshot(home), snapshot(repo), head_file(repo).read_bytes()) == before


@pytest.mark.parametrize(
    ("head", "warned"),
    [
        ('{"last":"","pending":null}', False),
        ('{"last":"0abcdefghi","pending":{"tag":"0abcdefghj","by":"","what":"edit","files":[]}}', False),
        ("{broken", True),
    ],
)
def test_status_has_no_newest_tag_when_the_head_is_empty_interrupted_or_damaged(parity_home: tuple[Path, Path], head: str, warned: bool) -> None:
    repo, home = parity_home
    write(head_file(repo), head)
    report = status(repo, home, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert report.repository.newest_tag is None
    assert any("tag record" in warning for warning in report.warnings) is warned


def tracked_repo(path: Path) -> None:
    scaffold(path)
    git(path, "init", "--quiet")
    git(path, "add", "--", *[f".legion/{file}" for file in REQUIRED])


def test_status_warns_and_has_no_tag_when_the_git_marker_is_not_text(tmp_path: Path) -> None:
    legion = scaffold(tmp_path)
    git(legion, "init", "--quiet")
    git(legion, "add", "--", *REQUIRED)
    (tmp_path / ".git").write_bytes(b"\xff\xfe")
    report = status(tmp_path, tmp_path / "home", guardian_store=GuardianStore(tmp_path / "home"), session_store=SessionStore(tmp_path / "home"))
    assert report.repository.mode == "Private"
    assert report.repository.newest_tag is None
    assert any("not readable text" in warning for warning in report.warnings)


def test_status_warns_and_has_no_tag_when_the_head_is_a_link(tmp_path: Path) -> None:
    tracked_repo(tmp_path)
    target = write(tmp_path / "elsewhere.json", '{"last":"0abcdefghi","pending":null}')
    head = head_file(tmp_path)
    head.parent.mkdir(parents=True)
    try:
        head.symlink_to(target)
    except OSError:
        pytest.skip("links are unavailable")
    report = status(tmp_path, tmp_path / "home", guardian_store=GuardianStore(tmp_path / "home"), session_store=SessionStore(tmp_path / "home"))
    assert report.repository.newest_tag is None
    assert "links are not followed" in report.warnings


def test_a_linked_checkout_shows_no_tag_while_the_main_head_has_one(tmp_path: Path) -> None:
    main, linked = tmp_path / "main", tmp_path / "linked"
    main.mkdir()
    tracked_repo(main)
    git(main, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "scaffold")
    git(main, "worktree", "add", "--quiet", str(linked))
    write(head_file(main), '{"last":"0abcdefghi","pending":null}')
    assert status(main, tmp_path / "home", guardian_store=GuardianStore(tmp_path / "home"), session_store=SessionStore(tmp_path / "home")).repository.newest_tag == "0abcdefghi"
    report = status(linked, tmp_path / "home", guardian_store=GuardianStore(tmp_path / "home"), session_store=SessionStore(tmp_path / "home"))
    assert report.repository.mode == "Shared"
    assert report.repository.newest_tag is None


def test_repository_git_probe_is_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scaffold(tmp_path)
    executable = shutil.which("git")
    assert executable is not None

    def probe(command: str, words: list[str], timeout: float) -> RunResult:
        assert command == executable
        assert words == ["-C", str(tmp_path), "ls-files", "--error-unmatch", "--", *[f".legion/{file}" for file in REQUIRED]]
        assert timeout == 5
        return RunResult(exit_code=0, output="", error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", probe)
    assert status_service.repository_status(tmp_path).mode == "Shared"


def test_repository_without_git_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scaffold(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert status_service.repository_status(tmp_path).mode == "none"


@pytest.mark.parametrize("tool_id", ["claude", "codex", "copilot"])
def test_installed_versions_use_descriptor_root_and_semantic_order(tmp_path: Path, tool_id: str) -> None:
    tool = next(tool for tool in _validate.load_descriptors(ToolDescriptor, "tool.json") if tool.id == tool_id)
    assert tool.plugin.installed_root is not None
    for index, (name, version) in enumerate([("legion", "0.6.0"), ("legion", "0.10.0-beta.2"), ("legion", "0.10.0-beta.10"), ("legion", "0.10.0"), ("other", "99.0.0"), ("legion", "bad")]):
        write(tmp_path / tool.plugin.installed_root / str(index) / "plugin.json", json.dumps({"name": name, "version": version}))
    write(tmp_path / tool.plugin.installed_root / "broken/plugin.json", "{")
    assert _targets.installed_version(tmp_path, tool) == "0.10.0"


@pytest.mark.parametrize("registration", ["directory", "disabled-value", "not-enabled", "remote", "broken", "missing-manifest", "wrong-root"])
def test_copilot_local_marketplace_takes_precedence(tmp_path: Path, registration: str) -> None:
    tool = next(tool for tool in _validate.load_descriptors(ToolDescriptor, "tool.json") if tool.id == "copilot")
    assert tool.plugin.installed_root is not None
    write(tmp_path / tool.plugin.installed_root / "cached/plugin.json", '{"name":"legion","version":"9.0.0"}')
    marketplace = tmp_path / "local marketplace"
    plugin_path = "other/legion" if registration == "wrong-root" else "plugins/legion"
    write(marketplace / ".claude-plugin/marketplace.json", json.dumps({"name": "ps-legion-marketplace", "plugins": [{"name": "legion", "source": plugin_path}]}))
    if registration != "missing-manifest":
        write(marketplace / plugin_path / "plugin.json", '{"name":"legion","version":"0.7.0"}')
    enabled = {} if registration == "not-enabled" else {"legion@ps-legion-marketplace": registration != "disabled-value"}
    data = {
        "enabledPlugins": enabled,
        "extraKnownMarketplaces": {
            "another-marketplace": {"source": {"source": "github", "repo": "example/other"}},
            "ps-legion-marketplace": {"source": {"source": "remote" if registration == "remote" else "directory", "path": str(marketplace)}},
        },
    }
    write(tmp_path / "settings.json", "{" if registration == "broken" else json.dumps(data))
    expected = None if registration in ("missing-manifest", "wrong-root") else "0.7.0" if registration in ("directory", "disabled-value") else "9.0.0"
    assert _targets.installed_version(tmp_path, tool) == expected


@pytest.mark.integration
@pytest.mark.parametrize("broken", ["settings", "tool", "channel"])
def test_broken_inputs_preserve_the_rest_of_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], broken: str) -> None:
    home = tmp_path / "home"
    settings(home)
    seed_guardian(home, "keeper", "# Keeper\n")
    root = tmp_path / "malformed plugin"
    source = REPO / "plugins/legion/skills"
    file = "legion-claude/tool.json" if broken == "tool" else "legion-telegram/channel.json"
    if broken == "settings":
        write(home / ".legion/configuration/personalisation.json", "{")
    else:
        for path in source.glob("legion-*/*.json"):
            write(root / "skills" / path.parent.name / path.name, path.read_text(encoding="utf-8"))
            write(root / "skills" / path.parent.name / "SKILL.md", "# Test skill\n")
        write(root / "tools.json", (source.parent / "tools.json").read_text(encoding="utf-8"))
        write(root / "skills" / file, "{")
        monkeypatch.setattr(_validate, "PLUGIN_ROOT", root)
    report = status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    [problem] = report.problems
    if broken == "settings":
        assert report.settings.state == "invalid"
        assert "invalid JSON" in problem["problem"]
    else:
        assert report.settings.state == "ok"
        assert {account.id for account in report.accounts} == {"claude-a", "codex-a"}
        assert [channel.id for channel in report.channels] == ["my-telegram"]
        assert "clean copy from a trusted release" in problem["fix"]
    assert run(["--home", str(home), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("Guardians ─") for line in lines)
    assert lines[-1] == "1 problem found."
    if broken in ("tool", "channel"):
        write(root / "skills" / file, (source / file).read_text(encoding="utf-8"))
        assert status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).problems == []


def test_status_schema_omits_legacy_launcher_fields() -> None:
    assert "on_path" not in status_service.StatusReport.model_fields
    assert "commands" not in status_service.StatusReport.model_fields


@pytest.mark.integration
def test_status_shows_strategy_facts(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    seed_guardian(home, "keeper", "# Keeper\n")
    state = seed(repo)
    assert run(["--home", str(home), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("Strategy ") and line.endswith("Build docs / Publish guide / tasks 2, 2.1, 3") for line in lines)
    assert any(line.split() == ["Waiting", "CI"] for line in lines)
    assert any(line.split() == ["Backlog", "2"] for line in lines)
    (state / "goals" / GOAL / "goal.json").write_text("{broken", encoding="utf-8")
    assert run(["--home", str(home), "status"]) == 0
    assert any(line.split() == ["Strategy", "no", "current", "work"] for line in capsys.readouterr().out.splitlines())


def test_status_wraps_a_problem_and_its_fix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    write(home / ".legion/configuration/personalisation.json", "{")
    assert run(["--home", str(home), "status", "--width", "32", "--no-color"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert all(len(line) <= 32 for line in output.out.splitlines())
    _, problems = output.out.split("Problems " + "─" * 23 + "\n", 1)
    assert "invalid JSON" in " ".join(problems.split())
    assert any(line.startswith("Fix: ") for line in problems.splitlines())
    assert problems.splitlines()[-1] == "1 problem found."
