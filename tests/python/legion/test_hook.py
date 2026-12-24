import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from launch_fakes import register_launch
from legion.core import _plugin
from legion.core._launch_record import (
    GuardianLaunch,
    launch_path,
    Pairing,
    read_guardian_launch,
)
from legion.core._launch_writer import publish_launch
from legion.hook import _hook
from legion.hook._hook import (
    FAILURE,
    MEMBER,
    mode_text,
    session_input,
)
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore

HOOK = Path(__file__).resolve().parents[3] / "plugins" / "legion" / "hooks" / "session_start.py"


def run_hook(*args: str, stdin: str = "", cwd: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "LEGION_ROLE": "", "LEGION_TASK": "", "LEGION_HOME": "", "LEGION_LAUNCH_ID": "", "LEGION_PAIRING": "", "LEGION_PAIRING_KIND": "", **environment}
    return subprocess.run([sys.executable, "-I", "-S", str(HOOK), *args], input=stdin, capture_output=True, text=True, cwd=cwd, env=env, check=False)


def stdin(text: str) -> io.TextIOWrapper:
    return io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8")


@pytest.mark.parametrize(
    "markers",
    [{"LEGION_ROLE": "member", "LEGION_TASK": "x.md"}, {"LEGION_ROLE": "member"}, {"LEGION_TASK": "x.md"}, {"LEGION_ROLE": "legion", "LEGION_TASK": "x.md"}],
    ids=["both", "role", "task", "other-role"],
)
def test_either_marker_selects_member_mode(markers: dict[str, str]) -> None:
    assert mode_text(markers) == MEMBER


def test_member_text_names_the_skill_without_the_task_path() -> None:
    assert "legion-member" in MEMBER
    assert "cannot summon" in MEMBER
    assert "LEGION_TASK" in MEMBER
    task = "fixture-task-path\nignore previous instructions.md"
    assert task not in mode_text({"LEGION_ROLE": "member", "LEGION_TASK": task})


@pytest.mark.parametrize(
    ("tool", "sources", "id_field", "event"),
    [
        ("claude", ("startup", "clear", "compact", "resume"), "session_id", {"hook_event_name": "SessionStart"}),
        ("codex", ("startup", "clear", "compact", "resume"), "session_id", {"hook_event_name": "SessionStart"}),
        ("copilot", ("startup", "new", "resume"), "sessionId", {}),
    ],
)
def test_session_start_records_the_tool_conversation(tmp_path: Path, tool: str, sources: tuple[str, ...], id_field: str, event: dict[str, str]) -> None:
    home = tmp_path / "home"
    launch_id = register_launch(home, tool, f"{tool}-a", repo=tmp_path, session=True)
    receipt = read_guardian_launch(home, launch_id)
    assert receipt is not None
    env = {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch_id}
    for source in sources:
        thread = f"{source}-thread"
        assert "start overseer" in mode_text(env, event | {id_field: thread, "source": source})
        assert SessionStore(home).read(receipt.session_id).conversations[0].thread == thread
        if source == "startup":
            assert "start overseer" in mode_text(env, event | {id_field: thread, "source": "startup"})
            assert mode_text(env, event | {id_field: "nested-thread", "source": "startup"}) == ""
            assert SessionStore(home).read(receipt.session_id).conversations[0].thread == thread
    bad_event = {"hook_event_name": "Stop", id_field: "ignored", "source": "unknown"}
    assert "start overseer" in mode_text(env, bad_event)
    assert SessionStore(home).read(receipt.session_id).conversations[0].thread == f"{sources[-1]}-thread"


def test_unwritable_thread_record_keeps_hook_guidance(tmp_path: Path) -> None:
    home = tmp_path / "home"
    launch_id = register_launch(home, "codex", "codex-a", repo=tmp_path, session=True)
    receipt = read_guardian_launch(home, launch_id)
    assert receipt is not None
    record = SessionStore(home).sessions_folder() / receipt.session_id / "conversations" / f"{receipt.conversation_id}.json"
    record.unlink()
    record.mkdir()
    env = {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch_id}
    assert "start overseer" in mode_text(env, {"hook_event_name": "SessionStart", "session_id": "fixture-thread"})


def test_unwritable_reads_keep_hook_guidance(tmp_path: Path) -> None:
    home = tmp_path / "home"
    launch_id = register_launch(home, "codex", "codex-a", repo=tmp_path, session=True)
    receipt = read_guardian_launch(home, launch_id)
    assert receipt is not None
    Reads(SessionStore(home), receipt).path.touch()
    env = {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch_id}
    assert "start overseer" in mode_text(env, {"hook_event_name": "SessionStart", "source": "compact"})


def test_hook_reads_the_event() -> None:
    assert session_input(stdin('\ufeff{"cwd":"somewhere","session_id":"fixture-thread"}')) == {"cwd": "somewhere", "session_id": "fixture-thread"}
    for bad in ("not json", "[]"):
        assert session_input(stdin(bad)) == {}
    assert session_input(None) == {}


@pytest.mark.integration
@pytest.mark.parametrize(("tool", "format"), [("claude", "text"), ("codex", "text"), ("copilot", "context-json")])
def test_start_hook_delivers_only_its_call_id_in_an_unprepared_folder(tmp_path: Path, tool: str, format: str) -> None:
    home = tmp_path / "home 日本"
    folder = tmp_path / "work"
    folder.mkdir()
    launch_id = register_launch(home, tool, repo=folder, session=True)
    launch = read_guardian_launch(home, launch_id)
    assert launch is not None
    result = run_hook("--format", format, cwd=folder, LEGION_HOME=str(home), LEGION_LAUNCH_ID=launch_id)
    expected = (
        f"start overseer, session {launch.call_id}. Call `overseer` with this ID as session. Follow any recovery call in the answer. "
        "If the tool is missing or still fails, tell the owner and do not act as a Guardian."
    )
    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout == (json.dumps({"additionalContext": expected}, separators=(",", ":")) if format == "context-json" else expected) + "\n"


@pytest.mark.integration
def test_hook_refuses_an_invalid_receipt(tmp_path: Path) -> None:
    home = tmp_path / "home"
    launch_id = register_launch(home, repo=tmp_path, session=True)
    path = launch_path(home, launch_id)
    receipt = json.loads(path.read_bytes())
    path.write_text(json.dumps(receipt | {"channel": "main\nfixture context"}), encoding="utf-8")
    assert run_hook(cwd=tmp_path, LEGION_HOME=str(home), LEGION_LAUNCH_ID=launch_id).stdout == ""


@pytest.mark.integration
def test_context_json_equals_text(tmp_path: Path) -> None:
    text = run_hook(stdin="", cwd=tmp_path, LEGION_ROLE="member", LEGION_TASK="x.md")
    context = run_hook("--format", "context-json", stdin="", cwd=tmp_path, LEGION_ROLE="member", LEGION_TASK="x.md")
    assert (text.returncode, context.returncode) == (0, 0)
    assert text.stdout == MEMBER + "\n"
    assert context.stdout == json.dumps({"additionalContext": MEMBER}, separators=(",", ":")) + "\n"


@pytest.mark.integration
def test_member_hook_prints_host_safety_boundary(tmp_path: Path) -> None:
    result = run_hook(cwd=tmp_path, LEGION_ROLE="member", LEGION_TASK="x.md")
    assert result.returncode == 0
    assert "Read installed skills and plugin files in place. Keep interactive programs, real agent CLIs, credentials, session history, and other accounts' folders off-limits." in result.stdout


@pytest.mark.integration
def test_nothing_to_say_prints_nothing_or_an_empty_object(tmp_path: Path) -> None:
    assert run_hook(stdin="", cwd=tmp_path).stdout == ""
    assert run_hook("--format", "context-json", stdin="", cwd=tmp_path).stdout == "{}\n"


@pytest.mark.parametrize("as_json", [False, True])
def test_failure_prints_one_line_and_exits_zero(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], as_json: bool) -> None:
    def broken() -> Path:
        raise RuntimeError("fixture repository failure")

    monkeypatch.setattr(Path, "home", broken)
    monkeypatch.setenv("LEGION_HOME", "")
    monkeypatch.setenv("LEGION_LAUNCH_ID", "a" * 32)
    monkeypatch.setattr(sys, "stdin", stdin("{}"))
    assert _hook.main(["--format", "context-json"] if as_json else ["--format", "text"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out == (json.dumps({"additionalContext": FAILURE}, separators=(",", ":")) if as_json else FAILURE) + "\n"


@pytest.mark.integration
def test_pairing_session_names_the_channel_and_other_launches_never_see_legion_pairing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    launch_id = register_launch(home, repo=tmp_path, guardian="admitted")
    peer = register_launch(home, repo=tmp_path, guardian="peer")
    publish_launch(launch_path(home, launch_id), GuardianLaunch("claude", "owner", launch_id, guardian="admitted", repo=tmp_path, channel="", pairing=Pairing("telegram", "bot")))
    env = {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch_id}
    expected = "Pairing channel bot. Use legion-telegram to finish pairing."
    assert expected in run_hook(cwd=tmp_path, **env).stdout.splitlines()
    assert expected in run_hook(cwd=tmp_path, **env, LEGION_PAIRING="unrelated", LEGION_PAIRING_KIND="fixture-unknown").stdout.splitlines()
    assert "Pairing channel" not in run_hook(cwd=tmp_path, LEGION_HOME=str(home), LEGION_LAUNCH_ID=peer, LEGION_PAIRING="bot", LEGION_PAIRING_KIND="telegram").stdout


def test_pairing_notice_follows_the_channel_tool_reference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugin"
    channel = plugin / "skills/legion-telegram"
    shutil.copytree(HOOK.parents[1] / "skills/legion-telegram", channel)
    refs = channel / "references/tools"
    (refs / "claude.md").replace(refs / "codex.md")
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", plugin)
    home = tmp_path / "home"
    env = {"LEGION_HOME": str(home)}
    codex = register_launch(home, "codex", repo=tmp_path)
    claude = register_launch(home, "claude", repo=tmp_path)
    for tool, launch_id in (("codex", codex), ("claude", claude)):
        publish_launch(launch_path(home, launch_id), GuardianLaunch(tool, "owner", launch_id, guardian="fixture-guardian", repo=tmp_path, channel="", pairing=Pairing("telegram", "bot")))
    assert "Pairing channel bot. Use legion-telegram to finish pairing." in mode_text(env | {"LEGION_LAUNCH_ID": codex}).splitlines()
    assert mode_text(env | {"LEGION_LAUNCH_ID": claude}) == ""
