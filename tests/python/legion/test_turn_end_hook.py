# Runs the literal turn-end commands from the hook manifests on synthetic hook input, with a temp home, repository and journal.
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from threading import Timer

import psutil
import pytest
from click.testing import CliRunner
from dispatch_fakes import reserve
from filelock import FileLock
from launch_fakes import read_contexts, seed_guardian
from legion.cli import main
from legion.core._context import (
    context_call,
    overseer_pack,
    read_prompt,
    required_reads,
)
from legion.core._home import guardian_profile, guardians_lock, settings_path
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    launch_path,
    publish_launch,
    read_guardian_launch,
)
from legion.core._place import find_place
from legion.core._reads import Reads
from legion.core._session_store import create_session, delete_session, sessions_folder
from legion.core._stop_event import raise_stop
from legion.hook._hook import mode_text
from legion.hook._turn_end import turn_end
from legion.services.channels import _telegram
from legion.services.sessions._overseer_requests import start_open_chat
from test_hook_commands import PLUGIN, posix_shells, powershells

LAUNCH = "a" * 32
SHARED = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["Stop"][0]["hooks"][0]
COPILOT = json.loads((PLUGIN / "hooks" / "copilot-hooks.json").read_text(encoding="utf-8"))["hooks"]["agentStop"][0]
COMMANDS = {"command": SHARED["command"], "commandWindows": SHARED["commandWindows"], "bash": COPILOT["bash"], "powershell": COPILOT["powershell"]}
STOP = {"hook_event_name": "Stop", "stop_hook_active": False}
# The shape Copilot 0.45.0 sends to agentStop: camelCase session id, no event name.
AGENT_STOP = {"sessionId": "3bfd5829-9b10-466f-bc3d-70f44674f987", "timestamp": 1797150511950, "transcriptPath": "/session/events.jsonl", "stopReason": "end_turn", "stop_hook_active": False}
# Each manifest command, the tool it serves and that tool's turn-end event.
TOOLS = {"command": ("claude", STOP), "commandWindows": ("claude", STOP), "bash": ("copilot", AGENT_STOP), "powershell": ("copilot", AGENT_STOP)}


# Reuse the bytecode cache this test process already wrote.
def warm_cache_environment(env: dict[str, str]) -> dict[str, str]:
    env = {name: value for name, value in env.items() if name != "PYTHONPYCACHEPREFIX"}
    if sys.pycache_prefix:
        env["PYTHONPYCACHEPREFIX"] = sys.pycache_prefix
    return env


@pytest.fixture(scope="session")
def hook_startup(tmp_path_factory: pytest.TempPathFactory) -> Path:
    startup = tmp_path_factory.mktemp("hook-python")
    fence = Path(__file__).resolve().parents[1] / "socket_fence" / "sitecustomize.py"
    # Python loads only one sitecustomize, so use run_path to apply the socket fence first.
    (startup / "sitecustomize.py").write_text(
        f"from runpy import run_path\nrun_path({str(fence)!r}, run_name=__name__)\n"
        "from os import environ\n"
        "from legion.hook import _turn_end\n"
        "_turn_end.BUDGET_SECONDS = float(environ['LEGION_TEST_TURN_END_BUDGET'])\n",
        encoding="utf-8",
    )
    return startup


def run_command(
    hook_startup: Path, key: str, home: Path, repo: Path, event: dict[str, object], environment: dict[str, str] | None = None, *, expired: bool = False
) -> subprocess.CompletedProcess[str]:
    session_variables = {"CODEX_THREAD_ID", "CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT"}
    env = {name: value for name, value in os.environ.items() if not name.startswith("LEGION_") and name not in session_variables}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    env.update({"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH, **(environment or {})})
    env = warm_cache_environment(env)
    env["LEGION_TEST_TURN_END_BUDGET"] = "0.0" if expired else "inf"
    env["PYTHONPATH"] = str(hook_startup) + os.pathsep + env["PYTHONPATH"]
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


def make_repo(
    tmp_path: Path, identity: tuple[str, str] | None = ("claude", "claude-a"), *, receipt_repo: Path | None = None, receipt: bool = True, pairing: tuple[str, str] | None = None
) -> tuple[Path, Path]:
    home, repo = tmp_path / "home", tmp_path / "repo"
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "--quiet", str(repo)], check=True)
    if receipt:
        launch = launch_path(home, LAUNCH)
        launch.parent.mkdir(parents=True)
        tool, account = identity or ("claude", "claude-a")
        session = create_session(home, "guardian-a", tool, account, receipt_repo or repo)
        publish_launch(launch, tool, account, guardian="guardian-a", repo=receipt_repo or repo, channel="", pairing=pairing, session_id=session.id)
    return home, repo


def test_main_turn_updates_the_session_file(tmp_path: Path) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    (repo / ".legion/state").mkdir(parents=True)
    session = create_session(home, "guardian-a", "claude", "claude-a", repo)
    publish_launch(launch_path(home, LAUNCH), session.tool, session.account, guardian=session.guardian, repo=repo, channel="", session_id=session.id)
    record = sessions_folder(home) / session.id / "session.json"
    old = time.time() - 600
    os.utime(record, (old, old))
    before = record.read_bytes()
    turn_end(json.dumps(STOP | {"cwd": str(repo)}), home, {LAUNCH_ID: LAUNCH})
    assert record.stat().st_mtime > old
    assert record.read_bytes() == before


def read_current(home: Path) -> None:
    read_contexts(home, LAUNCH)


def read_state_file(home: Path) -> Path:
    launch = read_guardian_launch(home, LAUNCH)
    assert launch is not None
    return Reads(home, launch).path


def initial_prompt(repo: Path) -> str:
    return read_prompt([context_call(), context_call(repo)])


def open_runs(home: Path, repo: Path) -> None:
    assert reserve(home, "build-a", repo=repo, requested_at=1)
    assert reserve(home, "build-b", repo=repo, requested_at=2)
    with closing(sqlite3.connect(home / ".legion/dispatch.sqlite3")) as db, db:
        db.execute("UPDATE dispatches SET state = 'done' WHERE id = 'build-b'")


@pytest.fixture
def pairing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    home, repo = make_repo(tmp_path, identity=None, pairing=("telegram", "bot"))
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
    monkeypatch.setattr(_telegram, "call_bot", lambda *_args: pytest.fail("the turn-end hook contacted Telegram"))
    return home, repo, folder


def pairing_stop(home: Path, repo: Path, event: dict[str, object] | None = None) -> dict[str, str]:
    result = CliRunner().invoke(main, ["--home", str(home), "_turn-end"], input=json.dumps({"cwd": str(repo), **STOP, **(event or {})}))
    assert result.exit_code == 0, result.exception
    assert result.stderr == ""
    assert len(result.stdout.splitlines()) == 1
    return json.loads(result.stdout)


def test_telegram_turn_end_saves_the_binding_without_the_bot_token(pairing: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42",42],"groups":{"-100":{}},"pending":{"code":{"chatId":"77"}}}', encoding="utf-8")
    assert pairing_stop(home, repo) == {"systemMessage": "Telegram channel bot is paired. Close this session and relaunch with --channel bot."}
    assert json.loads(settings_path(home).read_text(encoding="utf-8"))["channels"] == [
        {"id": "bot", "kind": "telegram", "target": "42", "guardian": "guardian-a"},
    ]

    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "skip: channel bot (already done)"}
    assert settings_path(home).read_bytes() == saved


def test_telegram_pairing_comes_before_attention(pairing: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"],"pending":{"code":{"chatId":"42"}}}', encoding="utf-8")
    open_runs(home, repo)
    assert pairing_stop(home, repo) == {"systemMessage": "Telegram channel bot is paired. Close this session and relaunch with --channel bot."}


@pytest.mark.parametrize(
    ("access", "answer"),
    [
        (None, {}),
        ("{", "unreadable"),
        ('{"allowFrom":[],"pending":{"code":{"chatId":"42"}}}', {}),
        (
            '{"allowFrom":["42","77"]}',
            {"systemMessage": "More than one chat is approved for Telegram channel bot. Use /telegram:access to leave only the intended chat approved. This revokes access for the other chats."},
        ),
    ],
)
def test_telegram_turn_end_requires_one_approved_chat(pairing: tuple[Path, Path, Path], access: str | None, answer: dict[str, str] | str) -> None:
    home, repo, folder = pairing
    if access is not None:
        (folder / "access.json").write_text(access, encoding="utf-8")
    saved = settings_path(home).read_bytes()
    if answer == "unreadable":
        answer = {"systemMessage": f"cannot read allowed chat IDs from {folder / 'access.json'}"}
    assert pairing_stop(home, repo) == answer
    assert settings_path(home).read_bytes() == saved


def test_telegram_turn_end_skips_when_guardian_already_has_a_binding(pairing: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    settings_path(home).write_text(
        '{"schemaVersion":1,"agents":[],"channels":[{"id":"other","kind":"telegram","target":"77","guardian":"guardian-a"}]}',
        encoding="utf-8",
    )
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "skip: channel other (already done)"}
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize("updated_ids", [[], ["77"], ["42", "77"]])
def test_telegram_turn_end_checks_access_again_before_saving(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, updated_ids: list[str]) -> None:
    home, repo, folder = pairing
    access = folder / "access.json"
    access.write_text('{"allowFrom":["42"]}', encoding="utf-8")
    sync_file = os.fsync

    def change_access(file_descriptor: int) -> None:
        sync_file(file_descriptor)
        access.write_text(json.dumps({"allowFrom": updated_ids}), encoding="utf-8")

    # Simulate the plugin changing access after the new settings file is staged.
    monkeypatch.setattr(os, "fsync", change_access)
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "Approved chats changed for Telegram channel bot. Try another turn to finish pairing."}
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize("locked_file", ["guardians", "settings"])
def test_telegram_turn_end_retries_when_binding_is_busy(pairing: tuple[Path, Path, Path], locked_file: str) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    path = guardians_lock(home) if locked_file == "guardians" else str(settings_path(home).resolve()) + ".lock"
    saved = settings_path(home).read_bytes()
    with FileLock(path, timeout=0):
        assert pairing_stop(home, repo) == {"systemMessage": "Could not save the binding for Telegram channel bot. Try another turn to finish pairing."}
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize(("tool", "event"), [("codex", STOP), ("copilot", AGENT_STOP)])
def test_telegram_turn_end_ignores_pairing_markers_for_other_tools(pairing: tuple[Path, Path, Path], tool: str, event: dict[str, object]) -> None:
    home, repo, folder = pairing
    publish_launch(launch_path(home, LAUNCH), tool, f"{tool}-a", guardian="guardian-a", repo=repo, channel="", pairing=("telegram", "bot"))
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo, event) == {}
    assert settings_path(home).read_bytes() == saved


def test_telegram_turn_end_only_acts_for_the_pairing_session(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42","77"]}', encoding="utf-8")
    assert pairing_stop(home, repo, {"stop_hook_active": True}) == {}
    assert pairing_stop(home, repo, {"hook_event_name": "SubagentStop"}) == {}
    assert pairing_stop(home, repo, {"cwd": str(home)}) == {}
    read_current(home)
    monkeypatch.setenv(PAIRING_KIND, "fixture-chat")
    assert pairing_stop(home, repo) == {}
    monkeypatch.setenv(PAIRING_KIND, "telegram")
    monkeypatch.delenv(PAIRING)
    assert pairing_stop(home, repo) == {}


@pytest.mark.integration
@pytest.mark.parametrize("key", COMMANDS)
def test_stop_blocks_with_every_run_that_needs_the_overseer(tmp_path: Path, key: str, hook_startup: Path) -> None:
    tool, event = TOOLS[key]
    home, repo = make_repo(tmp_path, (tool, f"{tool}-a"))
    read_current(home)
    open_runs(home, repo)
    assert decision(run_command(hook_startup, key, home, repo, event)) == {"decision": "block", "reason": "Wait on run build-a and collect run build-b."}


@pytest.mark.integration
@pytest.mark.parametrize("key", COMMANDS)
def test_stop_allows_when_nothing_needs_the_overseer(tmp_path: Path, key: str, hook_startup: Path) -> None:
    tool, event = TOOLS[key]
    home, repo = make_repo(tmp_path, (tool, f"{tool}-a"))
    read_current(home)
    assert decision(run_command(hook_startup, key, home, repo, event)) == {}


@pytest.mark.integration
def test_stop_allows_for_members_a_second_stop_and_other_events(tmp_path: Path, hook_startup: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    blocked = {"decision": "block", "reason": f"Wait on run build-a and collect run build-b.\n{initial_prompt(repo)}"}
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == blocked
    assert decision(run_command(hook_startup, "command", home, repo, STOP, {"LEGION_ROLE": "member"})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, STOP, {"LEGION_TASK": "task.md"})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, {**STOP, "stop_hook_active": True})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, {"hook_event_name": "Stop"})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, {**STOP, "stop_hook_active": "false"})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, {**STOP, "hook_event_name": "SubagentStop"})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, {"stop_hook_active": False})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, {**STOP, "hook_event_name": "agentStop"})) == {}
    assert decision(run_command(hook_startup, "command", home, repo, {**STOP, "agent_id": "agent-1"})) == {}


@pytest.mark.integration
def test_stop_allows_during_global_shutdown(tmp_path: Path, hook_startup: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    raise_stop(home)
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_in_another_repository_checks_context_without_dispatch_reminders(tmp_path: Path, hook_startup: Path) -> None:
    _, peer = make_repo(tmp_path / "second", receipt=False)
    home, repo = make_repo(tmp_path / "first", receipt_repo=peer)
    open_runs(home, repo)
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == {"decision": "block", "reason": initial_prompt(peer)}
    read_current(home)
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == {}
    notes = settings_path(home).with_name("notes.md")
    notes.parent.mkdir(parents=True, exist_ok=True)
    notes.write_text("Changed owner notes.\n", encoding="utf-8")
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == {"decision": "block", "reason": read_prompt([context_call()])}
    launch_path(home, LAUNCH).unlink()
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_reminds_a_session_started_in_a_plain_folder_about_runs_in_a_place_it_read(tmp_path: Path, hook_startup: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    plain = tmp_path / "plain"
    plain.mkdir()
    home, repo = make_repo(tmp_path, receipt_repo=plain)
    open_runs(home, repo)
    read_current(home)
    launch = read_guardian_launch(home, LAUNCH)
    assert launch is not None
    place = find_place(repo, home)
    reads = Reads(home, launch)
    reads.record(place.key, overseer_pack(home, launch, place).read_tag, reads.generation)

    assert decision(run_command(hook_startup, "command", home, plain, STOP)) == {
        "decision": "block",
        "reason": "Wait on run build-a and collect run build-b.",
    }


@pytest.mark.integration
def test_stop_allows_with_a_zero_budget(tmp_path: Path, hook_startup: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    assert decision(run_command(hook_startup, "command", home, repo, STOP, expired=True)) == {}


@pytest.mark.integration
def test_stop_waits_in_an_open_chat_with_a_bound_conversation(tmp_path: Path, hook_startup: Path) -> None:
    home, repo = make_repo(tmp_path, receipt=False)
    seed_guardian(home, "river", "# River")
    chat = start_open_chat(home, repo, "claude", guardian="river", thread="fixture-thread")
    open_runs(home, repo)
    event = {**STOP, "session_id": "fixture-thread"}
    environment = {LAUNCH_ID: ""}
    response = decision(run_command(hook_startup, "command", home, repo, event, environment))
    assert response["decision"] == "block"
    assert "Wait on run build-a and collect run build-b." in response["reason"]
    assert chat.call_id not in response["reason"]
    assert decision(run_command(hook_startup, "command", home, repo, {**event, "session_id": "unknown-thread"}, environment)) == {}


@pytest.mark.integration
def test_stop_needs_no_thread_or_holder(tmp_path: Path, hook_startup: Path) -> None:
    home, repo = make_repo(tmp_path, ("codex", "codex-a"))
    open_runs(home, repo)
    waits = "Wait on run build-a and collect run build-b."
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == {"decision": "block", "reason": f"{waits}\n{initial_prompt(repo)}"}
    read_current(home)
    assert decision(run_command(hook_startup, "command", home, repo, {**STOP, "session_id": "thread-1"})) == {"decision": "block", "reason": waits}
    assert decision(run_command(hook_startup, "command", home, repo, {**STOP, "session_id": "thread-2"})) == {"decision": "block", "reason": waits}
    assert decision(run_command(hook_startup, "command", home, repo, STOP, {"LEGION_LAUNCH_ID": ""})) == {}


@pytest.mark.integration
def test_stop_allows_when_the_journal_cannot_be_read(tmp_path: Path, hook_startup: Path) -> None:
    home, repo = make_repo(tmp_path)
    (home / ".legion").mkdir(parents=True, exist_ok=True)
    (home / ".legion" / "dispatch.sqlite3").write_text("not a database", encoding="utf-8")
    assert decision(run_command(hook_startup, "command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_allows_for_input_that_is_not_json(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    env = warm_cache_environment({**os.environ, "LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH})
    result = subprocess.run([str(Path(sys.executable).parent / "legion"), "_turn-end"], input="oops", capture_output=True, text=True, cwd=repo, env=env, timeout=60, check=False)
    assert decision(result) == {}


def test_manifests_stop_a_stalled_turn_end_command() -> None:
    assert SHARED["timeout"] == COPILOT["timeoutSec"] == 5


@pytest.mark.integration
@pytest.mark.parametrize("with_runs", [False, True])
def test_copilot_agent_stop_needs_the_end_turn_reason(tmp_path: Path, with_runs: bool, hook_startup: Path) -> None:
    home, repo = make_repo(tmp_path, ("copilot", "copilot-a"))
    reason = initial_prompt(repo)
    if with_runs:
        open_runs(home, repo)
        reason = f"Wait on run build-a and collect run build-b.\n{reason}"
    assert decision(run_command(hook_startup, "bash", home, repo, AGENT_STOP)) == {"decision": "block", "reason": reason}
    assert decision(run_command(hook_startup, "bash", home, repo, {**AGENT_STOP, "stopReason": "tool_use"})) == {}


@pytest.fixture
def reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home, repo = make_repo(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(psutil.Process, "create_time", lambda _self: time.time())
    monkeypatch.setenv(LAUNCH_ID, LAUNCH)
    monkeypatch.setenv("LEGION_HOME", str(home))
    notes = settings_path(home).with_name("notes.md")
    notes.parent.mkdir(parents=True)
    notes.write_text("Owner notes.\n" * 220, encoding="utf-8")
    return home, repo


def stop(home: Path, repo: Path, launch: str = LAUNCH) -> dict[str, str]:
    return json.loads(turn_end(json.dumps({"cwd": str(repo), **STOP}), home, {LAUNCH_ID: launch}))


def test_deleted_session_can_end_its_turn_without_rereading_context(reader: tuple[Path, Path]) -> None:
    home, repo = reader
    launch = read_guardian_launch(home, LAUNCH)
    assert launch is not None
    assert stop(home, repo)["decision"] == "block"
    delete_session(home, launch.session_id)
    assert stop(home, repo) == {}
    assert stop(home, repo) == {}


def test_turn_end_uses_the_reads_of_its_own_window(reader: tuple[Path, Path]) -> None:
    home, repo = reader
    first = read_guardian_launch(home, LAUNCH)
    assert first is not None
    second = "b" * 32
    publish_launch(launch_path(home, second), first.tool, first.account, guardian=first.guardian, repo=repo, channel="", session_id=first.session_id)
    read_current(home)
    assert stop(home, repo) == {}
    assert stop(home, repo, second) == {"decision": "block", "reason": initial_prompt(repo)}
    read_contexts(home, second)
    mode_text({"LEGION_HOME": str(home), LAUNCH_ID: second}, {"source": "compact"})
    assert stop(home, repo, second) == {"decision": "block", "reason": initial_prompt(repo)}
    assert stop(home, repo) == {}


def test_turn_end_names_due_base_alongside_unreadable_place(reader: tuple[Path, Path]) -> None:
    home, repo = reader
    workflow = repo / ".legion/configuration/workflow.md"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("- Rules file: `AGENTS.md`\n", encoding="utf-8")
    rules = repo / "AGENTS.md"
    rules.write_bytes(b"\xff")

    answer = stop(home, repo)
    assert answer["decision"] == "block"
    assert read_prompt([context_call()]) in answer["reason"]
    assert f"`{rules}` is not UTF-8. Save it as UTF-8." in answer["reason"]


@pytest.mark.parametrize("operation", ["read", "note", "start", "stop"])
def test_busy_reads_lock_has_a_short_wait(reader: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, operation: str) -> None:
    home, repo = reader
    read_current(home)
    open_runs(home, repo)
    lock = read_state_file(home).with_suffix(".reads-lock")
    # Exercise a stop with part of its budget already spent on startup.
    if operation == "stop":
        monkeypatch.setattr(psutil.Process, "create_time", lambda _self: time.time() - 1.5)
    with FileLock(lock, thread_local=False) as held:
        release = Timer(5, held.release, kwargs={"force": True})  # wait-ok: cap the test even if locking regresses to a blocking call
        release.start()
        started = time.monotonic()
        try:
            if operation == "read":
                result = bridge()
            elif operation == "note":
                result = bridge("context_write", "-p", "action", "add", "-p", "scope", "global", "-p", "text", "Keep this preference")
            elif operation == "start":
                result = {"notice": mode_text({"LEGION_HOME": str(home), LAUNCH_ID: LAUNCH}, {"source": "compact"})}
            else:
                result = stop(home, repo)
        finally:
            release.cancel()
            release.join()

    assert 1.9 <= time.monotonic() - started < 5
    if operation in ("read", "note"):
        assert not result["ok"]
        error = result["error"]
        assert isinstance(error, dict)
        assert "The session context is busy. Try again shortly." in error["message"]
    elif operation == "start":
        assert "start overseer" in result["notice"]
    else:
        assert result["decision"] == "block"
        assert "build-a" in result["reason"]
        assert "build-b" in result["reason"]


@pytest.mark.parametrize(
    ("tool", "source"),
    [("claude", "compact"), ("codex", "clear"), ("copilot", "new"), ("codex", "startup")],
)
def test_start_event_clears_this_launchs_reads(tmp_path: Path, tool: str, source: str) -> None:
    home, repo = make_repo(tmp_path, (tool, f"{tool}-a"))
    launch = read_guardian_launch(home, LAUNCH)
    assert launch is not None
    _, peer = make_repo(tmp_path / "second", receipt=False)
    places = [find_place(repo, home), find_place(peer, home)]
    read_current(home)
    reads = Reads(home, launch)
    reads.record(places[1].key, overseer_pack(home, launch, places[1]).read_tag, reads.generation)
    assert required_reads(home, launch, places) == []

    event = {"source": source, "hook_event_name": "SessionStart", "session_id": "thread-a", "sessionId": "thread-a"}
    env = {"LEGION_HOME": str(home), LAUNCH_ID: LAUNCH}
    notice = mode_text(env, event)

    assert required_reads(home, launch, places) == [context_call(), context_call(repo), context_call(peer)]
    assert "start overseer" in notice
    assert "If the tool is missing or still fails, tell the owner and do not act as a Guardian." in notice


@pytest.mark.parametrize(("version", "warn"), [("0.1.0", True), ("999.0.0", False), ("invalid", False), ("", False), (None, False)])
def test_reread_warns_only_for_a_known_older_plugin(reader: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, version: str | None, warn: bool) -> None:
    home, repo = reader
    environment = {LAUNCH_ID: LAUNCH}
    if version is not None:
        plugin = home / "session-plugin"
        plugin.mkdir()
        (plugin / "plugin.json").write_text(json.dumps({"name": "legion", "version": version}), encoding="utf-8")
        environment["CLAUDE_PLUGIN_ROOT"] = str(plugin)
    answer = json.loads(turn_end(json.dumps({"cwd": str(repo), **STOP}), home, environment))
    assert answer["decision"] == "block"
    if warn:
        assert answer["reason"].startswith(f"{initial_prompt(repo)}\nThis session loaded Legion skills {version}; ")
        assert answer["reason"].endswith("is installed. Ask the owner to restart the session.")
        monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", environment["CLAUDE_PLUGIN_ROOT"])
        assert "This session loaded Legion skills" not in bridge()["data"]
    else:
        assert answer["reason"] == initial_prompt(repo)


def bridge(tool: str = "context", *args: str) -> dict:
    result = CliRunner().invoke(main, ["mcp", tool, *args])
    return json.loads(result.stdout)


def continue_read(page: dict, number: int = 2) -> dict:
    return bridge("context", "-p", "page", str(number), "-p", "tag", page["tag"], "-p", "max_tokens", "1000")


def test_only_final_context_page_acknowledges_this_launch(reader: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = reader
    peer = "b" * 32
    other_session = create_session(home, "guardian-a", "claude", "claude-a", repo)
    publish_launch(launch_path(home, peer), "claude", "claude-a", guardian="guardian-a", repo=repo, channel="", session_id=other_session.id)
    assert bridge("context", "-p", "path", str(repo))["ok"]
    state = read_state_file(home)
    assert stop(home, repo) == {"decision": "block", "reason": read_prompt([context_call()])}
    first = bridge("context", "-p", "max_tokens", "1000")["data"]
    assert first["pages"] > 1
    assert "" not in json.loads(state.read_bytes())["texts"]
    assert not continue_read({**first, "tag": "0" * 64})["ok"]
    assert not continue_read(first, first["pages"])["ok"]
    [snapshot] = (home / ".legion/temp/pages").iterdir()
    os.utime(snapshot, (1, 1))
    assert not continue_read(first)["ok"]

    with monkeypatch.context() as other:
        other.setenv(LAUNCH_ID, peer)
        assert not continue_read(first)["ok"]
        assert isinstance(bridge()["data"], str)
        assert stop(home, repo, peer)["reason"] == read_prompt([context_call(repo)])
    assert not bridge("context_write", "-p", "action", "add", "-p", "scope", "global", "-p", "text", "Keep this preference")["ok"]
    assert "" not in json.loads(state.read_bytes())["texts"]
    assert stop(home, repo)["decision"] == "block"
    first = bridge("context", "-p", "max_tokens", "1000")["data"]
    for number in range(2, first["pages"]):
        assert continue_read(first, number)["ok"]
        assert "" not in json.loads(state.read_bytes())["texts"]
    assert continue_read(first, first["pages"])["ok"]
    assert state.is_file()
    assert stop(home, repo) == {}
    assert stop(home, repo, peer)["decision"] == "block"


def test_one_owner_edit_one_complete_read_clears_stop(reader: tuple[Path, Path]) -> None:
    home, repo = reader
    assert bridge()["ok"]
    assert bridge("context", "-p", "path", str(repo))["ok"]
    state = read_state_file(home)
    read_state = state.read_bytes()
    assert stop(home, repo) == {}
    settings_path(home).with_name("notes.md").write_text("Changed owner notes.\n", encoding="utf-8")
    assert not bridge("context_write", "-p", "action", "add", "-p", "scope", "global", "-p", "text", "Keep the new choice")["ok"]
    assert state.read_bytes() == read_state
    reason = read_prompt([context_call()])
    assert stop(home, repo) == {"decision": "block", "reason": reason}
    assert stop(home, repo) == {"decision": "block", "reason": reason}
    assert "Changed owner notes." in bridge()["data"]
    assert stop(home, repo) == {}


def test_only_this_guardians_duty_changes_require_a_reread(reader: tuple[Path, Path]) -> None:
    home, repo = reader
    own = seed_guardian(home, "guardian-a", "# Own profile\n").with_name("guardian.json")
    peer = seed_guardian(home, "guardian-b", "# Peer profile\n").with_name("guardian.json")
    read_current(home)
    peer.write_text('{"name":"Peer","duties":["peer duty"]}', encoding="utf-8")
    assert stop(home, repo) == {}
    assert "Peer (guardian-b) — peer duty" in bridge()["data"]
    own.write_text('{"name":"Own","duties":["own duty"]}', encoding="utf-8")
    assert stop(home, repo)["reason"] == read_prompt([context_call()])


def test_edit_during_paging_leaves_new_context_due(reader: tuple[Path, Path]) -> None:
    home, repo = reader
    first = bridge("context", "-p", "max_tokens", "1000")["data"]
    assert bridge("context", "-p", "path", str(repo))["ok"]
    settings_path(home).with_name("notes.md").write_text("A new preference.\n", encoding="utf-8")
    refused = continue_read(first)
    assert not refused["ok"]
    assert "read again from page 1" in refused["error"]["message"]
    assert stop(home, repo)["decision"] == "block"
    assert "A new preference." in bridge()["data"]
    assert stop(home, repo) == {}


@pytest.mark.parametrize("broken", [{"tag": "invalid"}, {"at": 1e20}, {"owner": {}}])
def test_invalid_read_record_requires_a_complete_read(reader: tuple[Path, Path], broken: dict) -> None:
    home, repo = reader
    assert bridge()["ok"]
    assert bridge("context", "-p", "path", str(repo))["ok"]
    state = read_state_file(home)
    data = json.loads(state.read_bytes())
    data["texts"][""] = broken
    state.write_text(json.dumps(data), encoding="utf-8")
    assert stop(home, repo) == {"decision": "block", "reason": read_prompt([context_call()])}
    assert stop(home, repo)["decision"] == "block"
    assert bridge()["ok"]
    assert stop(home, repo) == {}


@pytest.mark.parametrize("hours", [0, 2])
def test_zero_interval_still_notices_changed_text(reader: tuple[Path, Path], hours: int) -> None:
    home, repo = reader
    assert bridge()["ok"]
    assert bridge("context", "-p", "path", str(repo))["ok"]
    state = read_state_file(home)
    data = json.loads(state.read_bytes())
    data["texts"][""]["at"] = 1
    state.write_text(json.dumps(data), encoding="utf-8")
    settings_path(home).write_text(json.dumps({"schemaVersion": 1, "agents": [], "channels": [], "reread_hours": hours}), encoding="utf-8")
    timer = {"decision": "block", "reason": read_prompt([context_call()])}
    assert stop(home, repo) == (timer if hours else {})
    settings_path(home).with_name("notes.md").write_text("An edit.\n", encoding="utf-8")
    answer = stop(home, repo)
    assert answer["decision"] == "block"
    assert answer["reason"] == read_prompt([context_call()])


@pytest.mark.integration
def test_stop_blocks_until_bridge_finishes_context(reader: tuple[Path, Path], hook_startup: Path) -> None:
    home, repo = reader
    key = "commandWindows" if sys.platform == "win32" else "command"

    def child_read(*args: str) -> dict:
        command = [sys.executable, "-I", "-m", "legion.cli", "--home", str(home), "mcp", "context", "-p", "max_tokens", "1000", *args]
        result = subprocess.run(command, cwd=repo, capture_output=True, timeout=30, check=True)
        return json.loads(result.stdout)["data"]

    child_read("-p", "path", str(repo))
    blocked = {"decision": "block", "reason": read_prompt([context_call()])}
    assert decision(run_command(hook_startup, key, home, repo, STOP)) == blocked
    first = child_read()
    assert first["pages"] > 1
    assert decision(run_command(hook_startup, key, home, repo, STOP)) == blocked
    for number in range(2, first["pages"] + 1):
        child_read("-p", "page", str(number), "-p", "tag", first["tag"])
    assert decision(run_command(hook_startup, key, home, repo, STOP)) == {}
