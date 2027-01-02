import json
import os
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app_fakes import make_link
from cli_runner import run
from dispatch_fakes import reserve
from launch_fakes import seed_guardian
from legion.core import _validate
from legion.core._home import dispatch_journal
from legion.core._run import RunResult
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor
from legion.host._host_client import read_service
from legion.services.installation import _tool_install
from legion.services.lifecycle import _targets
from legion.services.repository import _guard, _repository
from legion.services.status import status
from legion.services.status._settings import settings_status
from legion.services.stores import Stores
from legion.services.takeover.dispatches import dispatch_status, recent_dispatch_status
from legion.services.takeover.repository import project_file_problems

pytest_plugins = ["status_parity"]

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "tests" / "fixtures"
REQUIRED = ("configuration/project.json", "configuration/workflow.md", "scripts/index.md")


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
    worker_problems = [issue for issue in data["issues"] if issue["code"] == "worker.needs_deploy"]
    assert worker_problems == [
        {
            "code": "worker.needs_deploy",
            "item": "build-box",
            "message": "Worker build-box was set up by an older Legion and needs an update.",
            "fix": {"command": f"legion --home '{home}' remote deploy build-box", "needs_person": False},
        }
    ]
    assert sorted(rows) == ["claude-a", "claude-remote", "codex-a", "copilot-box"]
    remote = rows["claude-remote"]
    assert (remote["tool"], remote["worker"], remote.get("config_dir"), remote.get("legion_version")) == ("claude", "build-box", None, None)
    assert run(args) == 0
    output = capsys.readouterr().out
    assert any("build-box" in line and "claude-remote" in line for line in output.splitlines())
    assert "remote deploy build-box" in output
    assert "Older setup" in output
    assert "ready-box" in output


@pytest.mark.parametrize(("tool", "ready", "read_error"), [("claude", False, False), ("claude", True, False), ("claude", None, True), ("copilot", None, False)])
@pytest.mark.parametrize("selector", ["container", "container:analysis"])
def test_status_reports_container_login_without_inspecting_host_plugins(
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
    write(
        home / ".legion/configuration/personalisation.json",
        json.dumps({"schemaVersion": 1, "agents": [{"id": f"{tool}-box", "tool": tool, "worker": selector, "configDir": str(folder)}]}),
    )
    monkeypatch.setenv("PATH", str(tmp_path))
    report = status(Stores(home), read_service)
    [account] = report.accounts
    assert account.placement == "container"
    assert account.login_file_present is ready
    assert json.loads(report.model_dump_json())["accounts"][0]["login_file_present"] is ready
    assert account.legion_version is None
    account_line = {True: "Ready", False: "Signed out", None: "Unknown"}[ready]
    assert run(["--home", str(home), "status", "--width", "240"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(f"{tool}-box" in line and "container" in line and account_line in line for line in lines)
    assert any(line.startswith("Next: add a local account") for line in lines)
    assert any(line.endswith("account add <tool> <name>") for line in lines)
    assert any("account signin" in line for line in lines) is (ready is False)


@pytest.mark.parametrize("local_login", [None, False, True])
def test_status_guides_first_guardian_with_a_worker_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], local_login: bool | None) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "linux")
    agents = [{"id": "remote-a", "tool": "codex", "worker": "build-box"}]
    if local_login is not None:
        container = home / ".legion/agents/claude-box"
        local = home / ".legion/agents/local-a"
        agents.extend([{"id": "claude-box", "tool": "claude", "worker": "container", "configDir": str(container)}, {"id": "local-a", "tool": "claude", "configDir": str(local)}])
        write(container / ".credentials.json", "")
    if local_login:
        write(home / ".legion/agents/local-a/.credentials.json", "")
    write(home / ".legion/configuration/personalisation.json", json.dumps({"schemaVersion": 1, "workers": [{"id": "build-box", "identity": "5b1e" * 8}], "agents": agents}))
    report = status(Stores(home), read_service)
    assert len(report.accounts) == len(agents)
    assert run(["--home", str(home), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    heading = "Next: add a local account" if local_login is None else "Next: set up your Guardian"
    assert any(line.startswith(heading) for line in lines)
    assert {line.split("account signin ", 1)[1].strip() for line in lines if "account signin " in line} == ({"local-a"} if local_login is False else set())
    assert "Or sign in to another of your accounts." not in lines


def test_container_status_uses_ready_file_without_presence_only_signin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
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
        json.dumps({"schemaVersion": 1, "agents": [{"id": "claude-box", "tool": "claude", "worker": "container", "configDir": str(folder)}]}),
    )
    [account] = status(Stores(home), read_service).accounts
    assert account.login_file_present is False
    write(folder / ".credentials.json", "")
    [account] = status(Stores(home), read_service).accounts
    assert account.login_file_present is True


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
    warnings: list[str] = []
    report = {"dispatches": [row.model_dump() for row in dispatch_status(repo, home, warnings)], "recent_dispatches": [row.model_dump() for row in recent_dispatch_status(repo, home, warnings)]}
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
    warnings: list[str] = []
    assert [row.id for row in dispatch_status(repo, home, warnings)] == ["open"]
    assert recent_dispatch_status(repo, home, warnings) == []
    assert warnings == [f"{path} is not a readable journal; move it aside"]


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
    warnings: list[str] = []
    report = {"dispatches": [row.model_dump() for row in dispatch_status(repo, home, warnings)], "recent_dispatches": [row.model_dump() for row in recent_dispatch_status(repo, home, warnings)]}
    assert report["dispatches"] == []
    assert [row["id"] for row in report["recent_dispatches"]] == [f"run-{index}" for index in range(20, 0, -1)]


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def settings(home: Path) -> PersonalisationSettings:
    data = {
        "schemaVersion": 1,
        "agents": [{"id": "claude-a", "tool": "claude", "configDir": "~/.claude"}, {"id": "codex-a", "tool": "codex", "configDir": "~/.codex-work"}],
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
    assert "No accounts yet." in lines
    assert any(line.startswith("Next: add your first account ─") for line in lines)
    assert "repo none" not in lines
    assert run(["--home", str(home), "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["accounts"] == []
    assert all(issue["code"] != "settings.invalid" for issue in report["issues"])


@pytest.mark.parametrize(
    "field",
    ["extra", "channels", "row-extra", "tool", "worker", "configDir", "guest", "reserved-worker", "provider.kind", "provider.endpoint", "provider.default", "provider.alias"],
)
def test_status_names_rows_without_echoing_misplaced_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], field: str) -> None:
    token = "sk-" + "a" * 48
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    agent: dict[str, object] = {"id": "account-a", "tool": "claude", "configDir": "~/.account-a"}
    data: dict[str, object] = {"schemaVersion": 1, "agents": [agent]}
    expected = "account account-a"
    if field == "extra":
        data[token] = token
        expected = "unexpected setting"
    elif field == "channels":
        data["channels"] = []
        data[token] = token
        expected = "unexpected setting"
    elif field == "row-extra":
        agent[token] = token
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
    if field == "channels":
        assert run(["--home", str(tmp_path), "account", "list"]) == 0
        accounts = capsys.readouterr()
        assert "Legion removed the old channel settings and kept a copy." in accounts.err
        assert token not in accounts.out + accounts.err
    assert run([*args, "--json"]) == 0
    output = capsys.readouterr()
    assert token not in output.out + output.err
    report = json.loads(output.out)["data"]
    assert any(issue["code"] == "settings.invalid" for issue in report["issues"])
    repairable = field in {"extra", "channels", "configDir", "row-extra", "guest", "reserved-worker", "provider.endpoint"}
    if repairable:
        expected = "Your settings are damaged. Run legion install to put them back."
    assert any(expected.casefold() in issue["message"].casefold() for issue in report["issues"] if issue["code"] == "settings.invalid")

    assert run(args) == 0
    output = capsys.readouterr()
    assert token not in output.out + output.err
    assert output.err == ""
    assert ("personalisation.json" in output.out) is not repairable
    if stamp is not None:
        assert stamp.read_text(encoding="utf-8") == "0.0.0\n"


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
    problems = project_file_problems(tmp_path) if project else settings_status(tmp_path).problems
    found = [item["problem"] for item in problems]
    assert len(found) == len(expected)
    assert all(wanted in problem for wanted, problem in zip(expected, found, strict=True))


def test_status_accepts_utf8_bom_and_crlf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    write(tmp_path / ".legion/configuration/personalisation.json", '\ufeff{\r\n"schemaVersion":1,"agents":[]}\r\n')
    assert all(issue.code != "settings.invalid" for issue in status(Stores(tmp_path), read_service).issues)


@pytest.mark.parametrize(
    ("document", "problem"),
    [
        (b'{"schemaVersion":1,"agents":[]}\xff', "unreadable text encoding"),
        (b'{"schemaVersion":1,"agents":[],"reread_hours":1,"reread_hours":2}', "duplicate key"),
        (b"[" * 1200 + b"]" * 1200, "invalid JSON"),
        (b'{"schemaVersion":1,"agents":[],"extra":' + b"[" * 250 + b"]" * 250 + b"}", "invalid JSON"),
        (b'{"schemaVersion":' + b"9" * 5000 + b',"agents":[]}', "invalid JSON"),
        (b'{"schemaVersion":99,"agents":[]}', "newer settings format"),
    ],
)
def test_status_distinguishes_file_format_problems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, document: bytes, problem: str) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    file = tmp_path / ".legion/configuration/personalisation.json"
    file.parent.mkdir(parents=True)
    file.write_bytes(document)
    [finding] = [issue for issue in status(Stores(tmp_path), read_service).issues if issue.code == "settings.invalid"]
    assert finding.fix
    if problem == "newer settings format":
        assert problem in finding.message
        assert "Update Legion" in finding.message
        assert finding.fix.command is None
    else:
        assert finding.message == "Your settings are damaged. Run legion install to put them back."
        assert finding.fix.command
        assert finding.fix.command.endswith(" install")


@pytest.mark.parametrize("broken", ["invalid", "extra", "unreadable"])
@pytest.mark.usefixtures("no_file_retry_delay")
def test_status_tells_broken_settings_from_missing_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], broken: str) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    home = tmp_path / "home"
    file = home / ".legion/configuration/personalisation.json"
    if broken == "invalid":
        write(file, '{"private-sentinel": ')
    elif broken == "extra":
        write(file, json.dumps({"schemaVersion": 1, "agents": [], "private-sentinel": "private-sentinel"}))
    else:
        (file / "private-sentinel").mkdir(parents=True)
    stamp = home / ".legion/version"
    write(stamp, "0.0.1\n")
    assert run(["--home", str(home), "status"]) == 0
    output = capsys.readouterr()
    expected = "cannot be read" if broken == "unreadable" else "Your settings are damaged. Run legion install to put them back."
    assert expected in output.out
    assert "1 problem" in output.out
    assert output.out.count("Not shown until the settings are fixed.") == 2
    assert "No accounts yet" not in output.out
    assert output.err == ""
    assert stamp.read_text(encoding="utf-8") == "0.0.1\n"
    assert "private-sentinel" not in output.out + output.err
    assert run(["--home", str(home), "status", "--json"]) == 0
    answer = capsys.readouterr().out
    [issue] = [issue for issue in json.loads(answer)["data"]["issues"] if issue["code"] == "settings.invalid"]
    assert (str(file) in issue["message"]) == (broken == "unreadable")
    assert "private-sentinel" not in answer


def snapshot(home: Path) -> dict[Path, tuple[bytes, int]]:
    return {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in home.rglob("*") if path.is_file()}


@pytest.mark.parametrize(
    ("case", "code", "problem", "instruction"),
    [
        ("missing", "guardian.needs_duty", "Guardian keeper needs a duty", "Open it in Guardians to add a duty"),
        ("damaged", "guardian.invalid", "keeper/guardian.json is unreadable", "Restore a regular guardian.json"),
        ("linked", "guardian.invalid", "keeper/guardian.json is linked", "Restore a regular guardian.json"),
        ("bad-id", "guardian.invalid", "Uppercase", "with a lowercase ID"),
        ("linked-root", "check.failed", "Guardians check failed", "use a real folder"),
    ],
)
def test_status_reports_guardian_record_problems(tmp_path: Path, case: str, code: str, problem: str, instruction: str) -> None:
    root = tmp_path / ".legion/guardians"
    if case == "linked-root":
        root.parent.mkdir()
        outside = tmp_path / "other"
        outside.mkdir()
        make_link(root, outside)
    else:
        folder = root / ("Uppercase" if case == "bad-id" else "keeper")
        write(folder / "profile.md", "# Keeper\n")
        if case == "damaged":
            write(folder / "guardian.json", "{")
        elif case == "linked":
            other = tmp_path / "other"
            other.mkdir()
            make_link(folder / "guardian.json", other)
    [issue] = status(Stores(tmp_path), read_service).issues
    assert issue.code == code
    assert issue.item == ("keeper" if case == "missing" else "Guardians")
    assert problem in issue.message
    assert instruction in issue.message
    if code != "check.failed":
        assert issue.fix is not None
        assert issue.fix.needs_person
        assert issue.fix.command is None


def test_status_rejects_duplicate_workers(tmp_path: Path) -> None:
    settings(tmp_path)
    path = tmp_path / ".legion/configuration/personalisation.json"
    data = json.loads(path.read_bytes())
    worker = {"id": "build-box", "os": "linux", "identity": "a" * 32}
    data["workers"] = [worker, {**worker, "identity": "b" * 32}]
    write(path, json.dumps(data))
    report = status(Stores(tmp_path), read_service)
    assert report.accounts == report.workers == []
    messages = [issue.message for issue in report.issues if issue.code == "settings.invalid"]
    assert any("duplicate worker" in message for message in messages)


def test_damaged_descriptor_gives_the_install_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings(tmp_path)
    plugin = tmp_path / "plugin"
    shutil.copytree(REPO / "plugins/legion/skills", plugin / "skills")
    shutil.copyfile(REPO / "plugins/legion/tools.json", plugin / "tools.json")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    write(plugin / "skills/legion-claude/tool.json", "{")
    report = status(Stores(tmp_path), read_service)
    assert [row.id for row in report.accounts] == ["claude-a", "codex-a"]
    assert report.legion.version
    [issue] = [issue for issue in report.issues if issue.code == "descriptors.invalid"]
    assert issue.message.startswith("Legion could not read its tool descriptions and needs the install line")
    assert "/main/install." in issue.message
    assert issue.fix is not None
    assert issue.fix.command is None
    assert run(["--home", str(tmp_path), "install"]) == 1
    error = capsys.readouterr().err
    assert issue.message in error
    assert "Traceback" not in error


def test_account_list_notes_failed_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings(tmp_path)

    def unreadable(_folder: Path, _tool: ToolDescriptor) -> str:
        raise OSError("fixture read failed")

    monkeypatch.setattr("legion.services.status._accounts.installed_version", unreadable)
    assert run(["--home", str(tmp_path), "account", "list"]) == 0
    result = capsys.readouterr()
    assert "claude-a" in result.out
    assert "codex-a" in result.out
    assert "2 problems found. Run legion status to see them." in result.err


def test_status_ignores_replacement_failures_before_a_success(tmp_path: Path) -> None:
    log = tmp_path / ".legion/temp/uv-tool.log"
    failed = "legion handover failed: fixture failure\n"
    write(log, f"{failed}Legion updated.\n")
    assert status(Stores(tmp_path), read_service).issues == []
    write(log, f"{failed}Legion updated.\n{failed}")
    [issue] = status(Stores(tmp_path), read_service).issues
    assert issue.code == "version.handover_failed"
    assert issue.message == "Legion could not finish updating."
    assert issue.fix is not None
    assert issue.fix.command is not None
    assert issue.fix.command.endswith(" install")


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
    assert run(["--home", str(home), "status"]) == 0
    copy = home / ".legion/backup/personalisation.last-good.json"
    assert copy.read_bytes() == (home / ".legion/configuration/personalisation.json").read_bytes()
    capsys.readouterr()
    before = snapshot(home)
    assert run(["--home", str(home), "status"]) == 0
    output = capsys.readouterr().out
    assert "0.6.0" in output
    assert "Signed out" in output
    assert "knowledge hub is missing" in output
    assert "knowledge plugin is missing for codex-a" in output
    assert snapshot(home) == before


@pytest.mark.parametrize("words", [["--yes"], ["extra"], ["--repo", "elsewhere"]])
def test_status_rejects_unknown_arguments(words: list[str]) -> None:
    assert run(["status", *words]) == 2


def test_status_defaults_to_fenced_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path.home()
    settings(home)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert [agent.id for agent in status(Stores(home), read_service).accounts] == ["claude-a", "codex-a"]


@pytest.mark.integration
def test_repository_requires_complete_tracked_scaffold_and_inner_private_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path / ".legion/temp/scratch", "fixture")
    assert _repository.repository_mode(tmp_path) == "none"
    legion = scaffold(tmp_path)
    assert _repository.repository_mode(tmp_path) == "none"
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "add", "--", *[f".legion/{file}" for file in REQUIRED])
    assert _repository.repository_mode(tmp_path) == "Shared"
    git(tmp_path, "rm", "--cached", "--quiet", "--", ".legion/scripts/index.md")
    assert _repository.repository_mode(tmp_path) == "none"
    git(tmp_path, "add", "--", ".legion/scripts/index.md")
    for file in REQUIRED:
        path = legion / file
        path.unlink()
        assert _repository.repository_mode(tmp_path) == "none"
        write(path, "fixture")
    git(legion, "init", "--quiet")
    assert _repository.repository_mode(tmp_path) == "none"
    git(legion, "add", "--", *REQUIRED)
    assert _repository.repository_mode(tmp_path) == "Private"
    before = snapshot(legion)
    assert _repository.repository_mode(tmp_path) == "Private"
    assert snapshot(legion) == before

    home = tmp_path / "home"
    settings(home)
    write(home / ".legion/guardians/keeper/profile.md", "# Keeper\n")
    write(legion / "configuration/project.json", '{"schemaVersion":1}')
    write(head_file(tmp_path), '{"last":"0abcdefghi","pending":null}')
    monkeypatch.chdir(tmp_path)


def head_file(repo: Path) -> Path:
    return _guard.guard_path(repo).parent / "legion/head.json"


def tracked_repo(path: Path) -> None:
    scaffold(path)
    git(path, "init", "--quiet")
    git(path, "add", "--", *[f".legion/{file}" for file in REQUIRED])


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
    assert _repository.repository_mode(tmp_path) == "Shared"


def test_repository_without_git_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scaffold(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert _repository.repository_mode(tmp_path) == "none"


@pytest.mark.parametrize("tool_id", ["claude", "codex", "copilot"])
def test_installed_versions_use_descriptor_root_and_semantic_order(tmp_path: Path, tool_id: str) -> None:
    tool = next(tool for tool in _validate.load_descriptors() if tool.id == tool_id)
    assert tool.plugin is not None
    assert tool.plugin.installed_root is not None
    for index, (name, version) in enumerate([("legion", "0.6.0"), ("legion", "0.10.0-beta.2"), ("legion", "0.10.0-beta.10"), ("legion", "0.10.0"), ("other", "99.0.0"), ("legion", "bad")]):
        write(tmp_path / tool.plugin.installed_root / str(index) / "plugin.json", json.dumps({"name": name, "version": version}))
    write(tmp_path / tool.plugin.installed_root / "broken/plugin.json", "{")
    assert _targets.installed_version(tmp_path, tool) == "0.10.0"


@pytest.mark.parametrize("registration", ["directory", "disabled-value", "not-enabled", "remote", "broken", "missing-manifest", "wrong-root"])
def test_copilot_local_marketplace_takes_precedence(tmp_path: Path, registration: str) -> None:
    tool = next(tool for tool in _validate.load_descriptors() if tool.id == "copilot")
    assert tool.plugin is not None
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
