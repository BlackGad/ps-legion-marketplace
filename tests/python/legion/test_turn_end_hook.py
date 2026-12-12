# Runs the literal turn-end commands from the hook manifests on synthetic hook input, with a temp home, repository, lease and journal.
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import psutil
import pytest
from click.testing import CliRunner
from dispatch_fakes import reserve
from filelock import FileLock
from pydantic import JsonValue
from test_hook_commands import PLUGIN, posix_shells, powershells

from legion.cli import main
from legion.core._home import guardian_profile, guardians_lock, settings_path
from legion.core._http import https_client
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    launch_path,
    publish_launch,
)
from legion.core._lease_record import Lease, lease_path
from legion.core._stop_event import raise_stop
from legion.services.channels import _telegram

LAUNCH = "a" * 32
SHARED = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["Stop"][0]["hooks"][0]
COPILOT = json.loads((PLUGIN / "hooks" / "copilot-hooks.json").read_text(encoding="utf-8"))["hooks"]["agentStop"][0]
COMMANDS = {"command": SHARED["command"], "commandWindows": SHARED["commandWindows"], "bash": COPILOT["bash"], "powershell": COPILOT["powershell"]}
STOP = {"hook_event_name": "Stop", "stop_hook_active": False}
AGENT_STOP = {"hook_event_name": "agentStop", "stop_hook_active": False}
# Each manifest command, the tool whose lease it serves and that tool's turn-end event.
TOOLS = {"command": ("claude", STOP), "commandWindows": ("claude", STOP), "bash": ("copilot", AGENT_STOP), "powershell": ("copilot", AGENT_STOP)}


# The hook child reads the bytecode cache this test process already wrote, so it does not recompile every import inside the hook's budget.
def warm_cache_environment(env: dict[str, str]) -> dict[str, str]:
    env = {name: value for name, value in env.items() if name != "PYTHONPYCACHEPREFIX"}
    if sys.pycache_prefix:
        env["PYTHONPYCACHEPREFIX"] = sys.pycache_prefix
    return env


def run_command(key: str, home: Path, repo: Path, event: dict[str, object], environment: dict[str, str] | None = None, *, delay: float = 0) -> subprocess.CompletedProcess[str]:
    env = {name: value for name, value in os.environ.items() if not name.startswith("LEGION_") and name != "CODEX_THREAD_ID"}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    env.update({"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH, **(environment or {})})
    env = warm_cache_environment(env)
    if key in ("commandWindows", "powershell"):
        if sys.platform != "win32":
            pytest.skip("Windows manifest command")
        args = [str(next(iter(powershells().values()))), "-NoProfile", "-Command", COMMANDS[key]]
    else:
        args = [str(next(iter(posix_shells().values()))), "-c", COMMANDS[key]]
    stdin = json.dumps({"cwd": str(repo), **event})
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=repo, env=env) as process:
        time.sleep(delay)  # a slow host start or input read spends the hook's budget
        stdout, stderr = process.communicate(stdin, timeout=60)
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def decision(result: subprocess.CompletedProcess[str]) -> dict[str, str]:
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 1, result.stdout
    return json.loads(result.stdout)


def make_repo(tmp_path: Path, lease: Lease | None = Lease("claude", "claude-a", LAUNCH), *, receipt_repo: Path | None = None, receipt: bool = True) -> tuple[Path, Path]:
    home, repo = tmp_path / "home", tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    if receipt:
        launch = launch_path(home, LAUNCH)
        launch.parent.mkdir(parents=True)
        tool = lease.tool if lease else "claude"
        publish_launch(launch, tool, "claude-a", guardian="guardian-a", repo=receipt_repo or repo, channel="")
    if lease is not None:
        lease_path(repo).parent.mkdir(parents=True)
        lease_path(repo).write_text(lease.to_json(), encoding="utf-8")
    return home, repo


def open_runs(home: Path, repo: Path) -> None:
    assert reserve(home, "build-a", repo=repo, requested_at=1)
    assert reserve(home, "build-b", repo=repo, requested_at=2)
    with closing(sqlite3.connect(home / ".legion/dispatch.sqlite3")) as db, db:
        db.execute("UPDATE dispatches SET state = 'done' WHERE id = 'build-b'")


@pytest.fixture
def pairing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    home, repo = make_repo(tmp_path, lease=None)
    profile = guardian_profile(home, "guardian-a")
    profile.parent.mkdir(parents=True)
    profile.write_text("# Fixture\n", encoding="utf-8")
    settings = settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
    folder = home / ".legion/channels/telegram/bot"
    folder.mkdir(parents=True)
    monkeypatch.setenv(LAUNCH_ID, LAUNCH)
    monkeypatch.setenv(PAIRING, "bot")
    monkeypatch.setenv(PAIRING_KIND, "telegram")
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(tmp_path / "other-bot"))
    # CliRunner shares the test runner process; each invocation represents a new hook process.
    monkeypatch.setattr(psutil.Process, "create_time", lambda _process: time.time())
    return home, repo, folder


def pairing_stop(home: Path, repo: Path, event: dict[str, object] | None = None) -> dict[str, str]:
    result = CliRunner().invoke(main, ["--home", str(home), "_turn-end"], input=json.dumps({"cwd": str(repo), **STOP, **(event or {})}))
    assert result.exit_code == 0, result.exception
    assert result.stderr == ""
    assert len(result.stdout.splitlines()) == 1
    return json.loads(result.stdout)


def test_telegram_turn_end_finishes_pairing_once(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42",42],"groups":{"-100":{}},"pending":{"code":{"chatId":"77"}}}', encoding="utf-8")
    token = folder / ".env"
    token.write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    calls: list[tuple[str, dict[str, str | int]]] = []

    def bot(key: str, method: str, fields: dict[str, str], files: list[tuple[str, Path]], **_options: float) -> JsonValue:
        assert key == "123:fixture"
        assert files == []
        calls.append((method, json.loads(fields["scope"])))
        if method == "getMyCommands":
            return []
        assert method == "setMyCommands"
        assert [command["command"] for command in json.loads(fields["commands"])] == ["where", "goals", "backlog", "limits", "continue"]
        return True

    monkeypatch.setattr(_telegram, "call_bot", bot)
    assert pairing_stop(home, repo) == {"systemMessage": "Telegram channel bot is paired. Close this session and relaunch with --channel bot."}
    assert json.loads(settings_path(home).read_text(encoding="utf-8"))["channels"] == [
        {"id": "bot", "kind": "telegram", "target": "42", "guardian": "guardian-a"},
    ]
    scopes = [{"type": "default"}, {"type": "chat", "chat_id": 42}]
    assert calls == [(method, scope) for scope in scopes for method in ("getMyCommands", "setMyCommands")]

    saved = settings_path(home).read_bytes()
    token.unlink()
    calls.clear()
    assert pairing_stop(home, repo) == {"systemMessage": "skip: channel bot (already done)"}
    assert settings_path(home).read_bytes() == saved
    assert calls == []


@pytest.mark.parametrize(
    ("access", "answer"),
    [
        (None, {}),
        ('{"allowFrom":[],"pending":{"code":{"chatId":"42"}}}', {}),
        (
            '{"allowFrom":["42","77"]}',
            {"systemMessage": "More than one chat is approved for Telegram channel bot. Use /telegram:access to leave only the intended chat approved. This revokes access for the other chats."},
        ),
    ],
)
def test_telegram_turn_end_requires_one_approved_chat(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, access: str | None, answer: dict[str, str]) -> None:
    home, repo, folder = pairing
    if access is not None:
        (folder / "access.json").write_text(access, encoding="utf-8")
    monkeypatch.setattr(_telegram, "call_bot", lambda *_args: pytest.fail("pairing contacted Telegram without one approved chat"))
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == answer
    assert settings_path(home).read_bytes() == saved


def test_telegram_turn_end_skips_when_guardian_already_has_a_binding(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    settings_path(home).write_text(
        '{"schemaVersion":1,"agents":[],"channels":[{"id":"other","kind":"telegram","target":"77","guardian":"guardian-a"}]}',
        encoding="utf-8",
    )
    monkeypatch.setattr(_telegram, "call_bot", lambda *_args: pytest.fail("pairing contacted Telegram after a binding existed"))
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "skip: channel other (already done)"}
    assert settings_path(home).read_bytes() == saved


def test_telegram_turn_end_can_retry_after_a_menu_failure(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")

    def offline(*_args: object, **_options: float) -> JsonValue:
        raise _telegram.TelegramError("network error")

    monkeypatch.setattr(_telegram, "call_bot", offline)
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "Could not set the menu for Telegram channel bot. Try another turn to finish pairing."}
    assert settings_path(home).read_bytes() == saved

    monkeypatch.setattr(_telegram, "call_bot", lambda _key, method, _fields, _files, **_options: [] if method == "getMyCommands" else True)
    assert "is paired" in pairing_stop(home, repo)["systemMessage"]


@pytest.mark.parametrize("updated_ids", [[], ["77"], ["42", "77"]])
def test_telegram_turn_end_checks_access_again_before_saving(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, updated_ids: list[str]) -> None:
    home, repo, folder = pairing
    access = folder / "access.json"
    access.write_text('{"allowFrom":["42"]}', encoding="utf-8")
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    scopes = []

    def bot(_token: str, method: str, fields: dict[str, str], _files: list[tuple[str, Path]], **_options: float) -> JsonValue:
        scope = json.loads(fields["scope"])
        if method == "getMyCommands":
            return []
        if scope["type"] == "default":
            access.write_text(json.dumps({"allowFrom": updated_ids}), encoding="utf-8")
        scopes.append(scope)
        return True

    monkeypatch.setattr(_telegram, "call_bot", bot)
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "Approved chats changed for Telegram channel bot. Try another turn to finish pairing."}
    assert scopes == [{"type": "default"}, {"type": "chat", "chat_id": 42}]
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize("late_success", [False, True], ids=["http-timeout", "late-success"])
def test_telegram_turn_end_retries_after_the_menu_budget_expires(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, late_success: bool) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    now = 100.0
    timeouts: list[float] = []
    menus: dict[str, JsonValue] = {}
    slow = True
    monkeypatch.setattr(time, "monotonic", lambda: now)

    def bot(request: httpx.Request) -> httpx.Response:
        nonlocal now
        fields = parse_qs(request.content.decode())
        scope = fields["scope"][0]
        method = request.url.path.rsplit("/", 1)[-1]
        timeout = request.extensions["timeout"]["read"]
        timeouts.append(timeout)
        if slow and method == "setMyCommands" and "chat_id" in scope:
            now += timeout + 0.1
            if not late_success:
                raise httpx.ReadTimeout("fixture slow request", request=request)
        else:
            now += 0.85
        if method == "getMyCommands":
            answer = menus.get(scope, [])
        else:
            menus[scope] = json.loads(fields["commands"][0])
            answer = True
        return httpx.Response(200, json={"ok": True, "result": answer})

    monkeypatch.setattr(_telegram, "https_client", lambda timeout: https_client(timeout, httpx.MockTransport(bot)))
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "Could not set the menu for Telegram channel bot. Try another turn to finish pairing."}
    assert timeouts == pytest.approx([1.0, 1.0, 1.0, 0.45], abs=0.05)
    assert '{"type": "default"}' in menus
    assert len(menus) == (2 if late_success else 1)
    assert settings_path(home).read_bytes() == saved

    slow = False
    timeouts.clear()
    assert "is paired" in pairing_stop(home, repo)["systemMessage"]
    assert len(timeouts) == (2 if late_success else 3)
    assert len(menus) == 2
    assert json.loads(settings_path(home).read_bytes())["channels"][0]["target"] == "42"


@pytest.mark.parametrize("locked_file", ["guardians", "settings"])
def test_telegram_turn_end_retries_when_binding_is_busy(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, locked_file: str) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    monkeypatch.setattr(_telegram, "call_bot", lambda _key, method, _fields, _files, **_options: [] if method == "getMyCommands" else True)
    path = guardians_lock(home) if locked_file == "guardians" else str(settings_path(home).resolve()) + ".lock"
    saved = settings_path(home).read_bytes()
    with FileLock(path, timeout=0):
        assert pairing_stop(home, repo) == {"systemMessage": "Could not save the binding for Telegram channel bot. Try another turn to finish pairing."}
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize(("tool", "event"), [("codex", STOP), ("copilot", AGENT_STOP)])
def test_telegram_turn_end_ignores_pairing_markers_for_other_tools(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, tool: str, event: dict[str, object]) -> None:
    home, repo, folder = pairing
    publish_launch(launch_path(home, LAUNCH), tool, f"{tool}-a", guardian="guardian-a", repo=repo, channel="")
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    monkeypatch.setattr(_telegram, "call_bot", lambda *_args, **_options: pytest.fail("non-Claude launch contacted Telegram"))
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo, event) == {}
    assert settings_path(home).read_bytes() == saved


def test_telegram_turn_end_only_acts_for_the_pairing_session(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42","77"]}', encoding="utf-8")
    assert pairing_stop(home, repo, {"stop_hook_active": True}) == {}
    assert pairing_stop(home, repo, {"hook_event_name": "SubagentStop"}) == {}
    assert pairing_stop(home, repo, {"cwd": str(home)}) == {}
    monkeypatch.setenv(PAIRING_KIND, "fixture-chat")
    assert pairing_stop(home, repo) == {}
    monkeypatch.setenv(PAIRING_KIND, "telegram")
    monkeypatch.delenv(PAIRING)
    assert pairing_stop(home, repo) == {}


@pytest.mark.integration
@pytest.mark.parametrize("key", COMMANDS)
def test_stop_blocks_with_every_run_that_needs_the_overseer(tmp_path: Path, key: str) -> None:
    tool, event = TOOLS[key]
    home, repo = make_repo(tmp_path, Lease(tool, f"{tool}-a", LAUNCH))
    open_runs(home, repo)
    assert decision(run_command(key, home, repo, event)) == {"decision": "block", "reason": "Wait on run build-a and collect run build-b."}


@pytest.mark.integration
@pytest.mark.parametrize("key", COMMANDS)
def test_stop_allows_when_nothing_needs_the_overseer(tmp_path: Path, key: str) -> None:
    tool, event = TOOLS[key]
    home, repo = make_repo(tmp_path, Lease(tool, f"{tool}-a", LAUNCH))
    assert decision(run_command(key, home, repo, event)) == {}


@pytest.mark.integration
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
    assert decision(run_command("command", home, repo, {"stop_hook_active": False})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "hook_event_name": "agentStop"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "agent_id": "agent-1"})) == {}


@pytest.mark.integration
def test_stop_allows_during_global_shutdown(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    raise_stop(home)
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_needs_a_launch_receipt_for_this_repository(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path, receipt_repo=tmp_path / "elsewhere")
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, STOP)) == {}
    launch_path(home, LAUNCH).unlink()
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_allows_when_startup_and_input_spent_the_budget(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, STOP, delay=3.6)) == {}


@pytest.mark.integration
def test_stop_allows_without_this_sessions_lease(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path, Lease("claude", "claude-a", "b" * 32))
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, STOP)) == {}
    assert decision(run_command("command", home, repo, STOP, {"LEGION_LAUNCH_ID": ""})) == {}
    lease_path(repo).write_text("not a lease", encoding="utf-8")
    assert decision(run_command("command", home, repo, STOP)) == {}
    lease_path(repo).unlink()
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_checks_the_codex_thread(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path, Lease("codex", "codex-a", LAUNCH, "thread-1"))
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, {**STOP, "session_id": "thread-1"}))["decision"] == "block"
    assert decision(run_command("command", home, repo, {**STOP, "session_id": "thread-2"})) == {}
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_allows_when_the_journal_cannot_be_read(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    (home / ".legion").mkdir(parents=True, exist_ok=True)
    (home / ".legion" / "dispatch.sqlite3").write_text("not a database", encoding="utf-8")
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_allows_for_input_that_is_not_json(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    env = warm_cache_environment({**os.environ, "LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH})
    result = subprocess.run([str(Path(sys.executable).parent / "legion"), "_turn-end"], input="oops", capture_output=True, text=True, cwd=repo, env=env, timeout=60, check=False)
    assert decision(result) == {}


def test_manifests_stop_a_stalled_turn_end_command() -> None:
    assert SHARED["timeout"] == COPILOT["timeoutSec"] == 5
