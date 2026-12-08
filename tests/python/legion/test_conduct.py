import base64
import inspect
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil
import pytest
from cli_runner import run
from filelock import FileLock
from launcher_fakes import agent
from teams_fakes import patch_probe, write_teams_binding
from test_guardian_state import receiver, registration
from test_sleep_wake import wait_for_file
from test_telegram import FakePost
from test_transfer import (
    ROW,
    assign,
    assignment,
    prepare,
    repository_templates,
)

from legion.core import (
    _home,
    _process,
    _settings_io,
    _stop_event,
)
from legion.core._lease_record import Lease, lease_path
from legion.core._plugin import PLUGIN_ROOT
from legion.core._settings_models import Provider
from legion.services.channels import _overseer, _teams, _telegram
from legion.services.guardians import _conduct

LAUNCH = "a" * 32
ACCOUNT = "claude-a"

pytestmark = pytest.mark.usefixtures(repository_templates.__name__)


@pytest.fixture
def approved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[Path, Path, dict[str, Any]]:
    home = tmp_path / "home"
    source, destination = prepare(tmp_path / "source"), prepare(tmp_path / "destination")
    for guardian in ("keeper", "recipient"):
        _home.create_guardian(home, guardian, f"# {guardian}")
    assign(source, "keeper\n")
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    selected = agent(ACCOUNT, home / "config", "claude", sys.executable).model_dump(mode="json", by_alias=True, exclude_none=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [selected], "channels": [ROW]}), encoding="utf-8")
    channel = home / ".legion/channels/telegram/chat"
    channel.mkdir(parents=True)
    (channel / ".env").write_text("TELEGRAM_BOT_TOKEN=12345:fixture\n", encoding="utf-8")
    registration(home, os.getpid(), LAUNCH, repo=source).write_text(f"{os.getpid()}\nclaude\n{ACCOUNT}\n{LAUNCH}\nkeeper\n{source}", encoding="utf-8")
    lease_path(source).parent.mkdir(parents=True, exist_ok=True)
    lease_path(source).write_text(Lease("claude", ACCOUNT, LAUNCH).to_json(), encoding="utf-8")
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    brief = home / ".legion/temp/transfers/fixture/brief.md"
    brief.parent.mkdir(parents=True)
    data = {
        "operation": "move",
        "guardian": "keeper",
        "from": str(source),
        "to": str(destination),
        "initiator": {"guardian": "keeper", "launch_id": LAUNCH, "repo": str(source), "account": ACCOUNT},
        "channels": [{"id": "chat", "kind": "telegram", "target": "1", "farewell": "Moving"}],
        "wake": {"account": ACCOUNT},
        "restore": {"account": ACCOUNT},
    }
    capsys.readouterr()
    return home, brief, data


def write_brief(path: Path, data: dict[str, Any]) -> None:
    path.write_text(f"# Approved handover\n\n```json\n{json.dumps(data)}\n```\n", encoding="utf-8")


def conduct(approved: tuple[Path, Path, dict[str, Any]], *options: str) -> int:
    home, brief, data = approved
    write_brief(brief, data)
    subject = [data["guardian"]] if data["operation"] == "move" else ["--channel", data["channel"]]
    return run(["--home", str(home), "guardian", "conduct", str(brief), "--account", ACCOUNT, *subject, "--from", data["from"], "--to", data["to"], *options])


@pytest.mark.parametrize("route", ["wake", "restore"])
def test_preflight_refuses_unknown_route_repository(approved: tuple[Path, Path, dict[str, Any]], route: str, capsys: pytest.CaptureFixture[str]) -> None:
    _, brief, data = approved
    data[route]["repo"] = data["to" if route == "wake" else "from"]
    assert conduct(approved, "--check") == 1
    assert capsys.readouterr().err == "the transfer brief contains an unknown field\n"
    assert list(brief.parent.iterdir()) == [brief]


@pytest.mark.parametrize("route", ["from", "to"])
def test_conduct_refuses_obsolete_project_settings_before_claiming_the_task(approved: tuple[Path, Path, dict[str, Any]], route: str, capsys: pytest.CaptureFixture[str]) -> None:
    _, brief, data = approved
    project = Path(data[route]) / ".legion/configuration/project.json"
    settings = json.loads(project.read_text(encoding="utf-8"))
    settings["securityLevel"] = "contained"
    project.write_text(json.dumps(settings), encoding="utf-8")
    for flags in (("--check",), ()):
        assert conduct(approved, *flags) == 1
        assert "Remove securityLevel from project.json. Choose where a member runs with its account's worker." in capsys.readouterr().err
        assert list(brief.parent.iterdir()) == [brief]


def test_conduct_refuses_a_container_account_for_the_initiator(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    home, brief, _ = approved
    path = _home.settings_path(home)
    settings = json.loads(path.read_text(encoding="utf-8"))
    agent = settings["agents"][0]
    del agent["command"]
    agent["worker"] = "container"
    path.write_text(json.dumps(settings), encoding="utf-8")
    assert conduct(approved, "--check") == 1
    assert f"account {ACCOUNT} runs in a local container" in capsys.readouterr().err
    assert list(brief.parent.iterdir()) == [brief]


def test_preflight_accepts_only_the_initiator_awake(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    home, brief, data = approved
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE) as child:
        try:
            path = receiver(home, "bot.pid", child.pid)
            assert conduct(approved, "--check") == 0
            assert capsys.readouterr().out.startswith("ready: keeper")
            os.utime(path, (1, 1))
            assert conduct(approved, "--check") == 1
            assert f"{path} names live process {child.pid}" in capsys.readouterr().err
            assert run(["--home", str(home), "guardian", "transfer", "keeper", "--from", data["from"], "--to", data["to"], "--check"]) == 1
            assert "keeper is awake" in capsys.readouterr().err
            assert list(brief.parent.iterdir()) == [brief]
        finally:
            child.communicate(b"x", timeout=10)


def test_preflight_accepts_a_receiver_written_within_clock_tolerance_of_its_start(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    home, _, _ = approved
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE) as child:
        try:
            path = receiver(home, "bot.pid", child.pid)
            started = _process.process_started_at(child.pid)
            assert started is not None
            os.utime(path, (started.timestamp() - 0.005, started.timestamp() - 0.005))
            assert conduct(approved, "--check") == 0
            assert capsys.readouterr().out.startswith("ready: keeper")
            os.utime(path, (started.timestamp() - 5, started.timestamp() - 5))
            assert conduct(approved, "--check") == 1
            assert f"{path} names live process {child.pid}" in capsys.readouterr().err
        finally:
            child.communicate(b"x", timeout=10)


def test_preflight_refuses_a_guardian_with_no_reachable_channel(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, _, data = approved
    change_rows(home, ROW | {"guardian": "recipient"})
    data["channels"] = []
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda program: None if program == "wt" else which(program))
    assert conduct(approved, "--check") == 1
    assert "keeper has no connected channel; run legion in " in capsys.readouterr().err


def test_preflight_refuses_caller_that_is_not_the_initiator_lease_holder(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    _, brief, data = approved
    lease_path(Path(data["from"])).unlink()
    assert conduct(approved, "--check") == 1
    assert "lease" in capsys.readouterr().err
    assert list(brief.parent.iterdir()) == [brief]


def test_preflight_skips_completed_operation(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    _, brief, data = approved
    assignment(Path(data["from"])).unlink()
    assign(Path(data["to"]), "keeper\n")
    assert conduct(approved) == 0
    assert capsys.readouterr().out.startswith("skip: move keeper")
    assert list(brief.parent.iterdir()) == [brief]


def test_preflight_refuses_unrelated_and_other_launch_receivers(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    home, _, _ = approved
    # A separate launcher owns this receiver. In both cases the PID file is identical.
    script = (
        "import subprocess,sys\n"
        "with subprocess.Popen([sys.executable,'-c','import sys; sys.stdin.read(1)'], stdin=subprocess.PIPE) as receiver:\n"
        " print(receiver.pid, flush=True); sys.stdin.read(1); receiver.communicate(b'x')\n"
    )
    blocker = [sys.executable, "-c", "import sys; sys.stdin.read(1)"]
    with (
        subprocess.Popen(blocker, stdin=subprocess.PIPE) as allowed,
        subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as launcher,
    ):
        assert launcher.stdout
        try:
            pid = int(launcher.stdout.readline())
            path = receiver(home, "bridge.pid", pid)
            expected = f"{path} names live process {pid}. Close that receiver, or delete the file if none runs.\n"
            # A nested launch owns its receiver even inside the initiator's process tree.
            registration(home, launcher.pid, "b" * 32, "other")
            assert conduct(approved, "--check") == 1
            assert capsys.readouterr().err == expected
            (_home.run_folder(home) / f"{launcher.pid}.pid").unlink()
            (_home.run_folder(home) / f"{os.getpid()}.pid").unlink()
            source = approved[2]["from"]
            registration(home, allowed.pid, LAUNCH, repo=Path(source)).write_text(f"{allowed.pid}\nclaude\n{ACCOUNT}\n{LAUNCH}\nkeeper\n{source}", encoding="utf-8")
            assert conduct(approved, "--check") == 1
            assert capsys.readouterr().err == expected
        finally:
            launcher.communicate(b"x", timeout=10)
            allowed.communicate(b"x", timeout=10)


@pytest.mark.parametrize("changed", ["target", "launch", "account", "assignment", "operand", "second"])
def test_preflight_refuses_changed_target_launch_account_or_assignment(
    approved: tuple[Path, Path, dict[str, Any]], changed: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home, brief, data = approved
    post = FakePost()
    monkeypatch.setattr(_telegram, "call_bot", post)
    if changed == "target":
        data["channels"][0]["target"] = "2"
    elif changed == "launch":
        registration(home, os.getpid(), "b" * 32, repo=Path(data["from"]))
    elif changed == "account":
        data["wake"]["account"] = "missing"
    elif changed == "assignment":
        assign(Path(data["to"]), "recipient\n")
    elif changed == "operand":
        write_brief(brief, data)
        assert run(["--home", str(home), "guardian", "conduct", str(brief), "--account", ACCOUNT, "keeper", "--from", data["to"], "--to", data["from"]]) == 1
    else:
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE) as launcher:
            try:
                registration(home, launcher.pid, "b" * 32, "recipient", Path(data["to"]))
                assert conduct(approved, "--check") == 1
            finally:
                launcher.communicate(b"x", timeout=10)
    if changed not in ("operand", "second"):
        assert conduct(approved) == 1
    errors = {
        "target": "binding changed",
        "launch": "initiating launch has changed",
        "account": "missing",
        "assignment": "belongs to recipient",
        "operand": "does not match",
        "second": "recipient is awake",
    }
    captured = capsys.readouterr()
    assert not captured.out
    assert errors[changed] in captured.err
    assert len(captured.err.splitlines()) == 1
    assert list(brief.parent.iterdir()) == [brief]
    assert not post.calls


def change_rows(home: Path, *rows: dict[str, Any]) -> None:
    path = _home.settings_path(home)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["channels"] = rows
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("initiator", ["keeper", "recipient"])
def test_preflight_ready_for_give_from_either_party(approved: tuple[Path, Path, dict[str, Any]], initiator: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, _, data = approved
    repo = Path(data["from"])
    assign(repo, f"{initiator}\n")
    registration(home, os.getpid(), LAUNCH, guardian=initiator, repo=repo).write_text(f"{os.getpid()}\nclaude\n{ACCOUNT}\n{LAUNCH}\n{initiator}\n{repo}", encoding="utf-8")
    terminal_available(monkeypatch)
    data.pop("guardian")
    data.update(operation="give", channel="chat", **{"from": "keeper", "to": "recipient"})
    data["initiator"]["guardian"] = initiator
    assert conduct(approved, "--check") == 0
    assert capsys.readouterr().out == "ready: channel chat from keeper to recipient\n"


def terminal_available(monkeypatch: pytest.MonkeyPatch) -> None:
    which = shutil.which
    monkeypatch.setattr(_overseer, "WINDOWS", True)
    monkeypatch.setattr(shutil, "which", lambda program: "fixture-terminal" if program == "wt" else which(program))


@pytest.mark.parametrize("code", [_teams.CheckCode.READY, _teams.CheckCode.UNAVAILABLE_VAULT])
def test_conduct_checks_teams_wake_and_restore_outside_guardian_lock(
    approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, code: _teams.CheckCode
) -> None:
    home, brief, data = approved
    change_rows(home, ROW | {"kind": "teams", "target": "fixture-key"})
    settings = _settings_io.load(home)
    settings.agents.append(agent("codex-a", home / "codex", "codex", sys.executable))
    with _settings_io.writer(home):
        _settings_io.save_locked(home, settings)
    write_teams_binding(home, settings.channels[0])
    data["channels"][0].update(kind="teams", target="fixture-key")
    data["wake"]["account"] = data["restore"]["account"] = "codex-a"
    probes = []

    def probe(command: list[str], **options: Any) -> subprocess.CompletedProcess:
        with FileLock(_home.guardians_lock(home), timeout=0):
            probes.append(command[-1])
        assert options["timeout"] == _teams.VAULT_CHECK_TIMEOUT
        return subprocess.CompletedProcess(command, code)

    patch_probe(monkeypatch, probe)
    assert conduct(approved, "--check") == (0 if code == _teams.CheckCode.READY else 1)
    assert probes == ["chat"]
    output = capsys.readouterr()
    if code == _teams.CheckCode.READY:
        assert output.out.startswith("ready:")
    else:
        assert "unlock or restore access to the OS vault" in output.err
        [log] = (home / ".legion/temp/wake").glob("*.log")
        assert log.read_text() == output.err
    assert not brief.with_name("task.md").exists()


@pytest.mark.parametrize("signal", ["worker", "global"])
def test_transfer_entries_refuse_during_update(approved: tuple[Path, Path, dict[str, Any]], signal: str, capsys: pytest.CaptureFixture[str]) -> None:
    home, brief, data = approved
    commands = [
        ["sleep", "keeper", "--launch-id", LAUNCH],
        ["transfer", "keeper", "--from", data["from"], "--to", data["to"], "--check"],
        ["wake", "keeper", data["to"]],
        ["notify", str(brief), "farewell"],
    ]
    if signal == "global":
        _stop_event.raise_stop(home)
    lock = _home.run_folder(home) / ("self-update.lock" if signal == "worker" else "unrelated.lock")
    with FileLock(lock):
        for verb in commands:
            assert run(["--home", str(home), "guardian", *verb]) == 1
            assert capsys.readouterr().err == "an update is running; try again after it\n"
        assert conduct(approved, "--check") == 1
        assert capsys.readouterr().err == "an update is running; try again after it\n"
    assert list(brief.parent.iterdir()) == [brief]


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot", "fixture"])
def test_conductor_argv_per_tool(approved: tuple[Path, Path, dict[str, Any]], tool: str) -> None:
    home, path, data = approved
    write_brief(path, data)
    brief = _conduct.read_brief(home, path)
    task = brief.folder / "task.md"
    command, environment = _conduct.conductor_command(home, agent("conductor", home / "config", tool), brief, task)
    assert command[:9] == [sys.executable, "-m", "legion.cli", "--home", str(home), "run", "--account", "conductor", "--"]
    args = command[9:]
    prompt = "Read task.md in the working directory and follow the approved Guardian transfer instructions."
    if tool == "claude":
        assert args[:12] == [
            "-p",
            prompt,
            "--restricted",
            "--safe-mode",
            "--strict-mcp-config",
            "--tools",
            "Bash,Read,Write",
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--allowedTools",
        ]
        assert args[-2:] == ["Read(./**)", "Write(./report.md)"]
        allowed = [shlex.split(rule.removeprefix("Bash(").removesuffix(")")) for rule in args[12:-2]]
        forward = ["legion", "guardian", "transfer", "keeper", "--from", data["from"], "--to", data["to"]]
        reverse = ["legion", "guardian", "transfer", "keeper", "--from", data["to"], "--to", data["from"]]
        expected = [
            ["legion", "guardian", "notify", str(path), "farewell"],
            ["legion", "guardian", "sleep", "keeper", "--launch-id", LAUNCH],
            forward,
            ["legion", "guardian", "wake", "keeper", data["to"], "--account", ACCOUNT, "--report", str(brief.report)],
            ["legion", "status"],
            [*forward, "--check"],
            [*reverse, "--check"],
            reverse,
            ["legion", "guardian", "wake", "keeper", data["from"], "--account", ACCOUNT, "--report", str(brief.report)],
            ["legion", "guardian", "notify", str(path), "report"],
        ]
        assert allowed == expected
    elif tool == "codex":
        assert args == ["exec", "--dangerously-bypass-approvals-and-sandbox", "--ignore-user-config", "--cd", str(brief.folder), "--skip-git-repo-check", prompt]
        foundry = Provider.model_validate({"kind": "foundry", "endpoint": "https://example.invalid", "default": "route", "deployments": [{"name": "route"}]})
        account = agent("conductor", home / "config", tool).model_copy(update={"provider": foundry})
        routed, _ = _conduct.conductor_command(home, account, brief, task)
        assert routed[9:] == [argument for argument in args if argument != "--ignore-user-config"]
    elif tool == "copilot":
        assert args[:7] == ["-C", str(brief.folder), "-p", prompt, "-s", "--disable-builtin-mcps", "--no-custom-instructions"]
        assert args[7::2] == ["--allow-tool"] * 11
        assert args[8] == f"shell({shlex.join(['legion', 'guardian', 'notify', str(path), 'farewell'])})"
        assert args[-1] == f"write({brief.report.as_posix()})"
    else:
        assert args == [prompt]
    assert environment["LEGION_ROLE"] == "member"
    assert environment["LEGION_TASK"] == str(task)
    assert "LEGION_LAUNCH_ID" not in environment
    assert "model" not in inspect.signature(_conduct.conductor_command).parameters


@pytest.mark.parametrize("character", [";", "&&", '"', "\n", "\0", "*"])
def test_brief_operands_with_shell_metacharacters(approved: tuple[Path, Path, dict[str, Any]], character: str, capsys: pytest.CaptureFixture[str]) -> None:
    _, brief, data = approved
    data["to"] += character
    assert conduct(approved, "--check") == 1
    assert "transfer operands contain unsupported characters" in capsys.readouterr().err
    assert list(brief.parent.iterdir()) == [brief]


def test_brief_refuses_an_ambiguous_approval(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    home, brief, data = approved
    write_brief(brief, data)
    text = brief.read_text(encoding="utf-8")
    brief.write_text(text + text, encoding="utf-8")
    assert run(["--home", str(home), "guardian", "notify", str(brief), "farewell"]) == 1
    assert capsys.readouterr().err == "the transfer brief cannot be read or is invalid\n"
    assert list(brief.parent.iterdir()) == [brief]


def notify(approved: tuple[Path, Path, dict[str, Any]], what: str) -> int:
    home, brief, data = approved
    write_brief(brief, data)
    return run(["--home", str(home), "guardian", "notify", str(brief), what])


def test_notify_farewell_sends_brief_text_once_per_channel(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _, path, data = approved
    text = "Moved; \"this\" && 'that'\nNext line"
    data["channels"][0]["farewell"] = text
    post = FakePost()
    monkeypatch.setattr(_telegram, "call_bot", post)
    assert notify(approved, "farewell") == 0
    assert capsys.readouterr().out == "sent: farewell on channel chat (message 101)\n"
    assert post.calls[0][1:] == ("sendMessage", {"chat_id": "1", "text": text}, [])
    assert (path.parent / "farewell-chat.attempt").read_text(encoding="utf-8") == "101\n"
    assert notify(approved, "farewell") == 1
    assert "was already attempted; check the chat and the report" in capsys.readouterr().err
    assert len(post.calls) == 1


def test_notify_refuses_changed_binding(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, path, _ = approved
    assert conduct(approved, "--check") == 0
    capsys.readouterr()
    change_rows(home, ROW | {"target": "2"})
    post = FakePost()
    monkeypatch.setattr(_telegram, "call_bot", post)
    assert notify(approved, "farewell") == 1
    assert capsys.readouterr().err == "channel chat binding changed; check the approval\n"
    assert not post.calls
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("timed_out", [False, True])
def test_notify_teams_farewell_sends_stdin_and_records_the_attempt(
    approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, timed_out: bool
) -> None:
    home, path, data = approved
    change_rows(home, ROW | {"kind": "teams", "target": "fixture-key"})
    message = "Moving — please follow.\nNext line."
    data["channels"][0].update(kind="teams", target="fixture-key", farewell=message)
    calls = []

    def send(command: list[str], **options: Any) -> subprocess.CompletedProcess:
        assert command == [sys.executable, "-m", "legion.cli", "--home", str(home), "teams", "send", "--channel", "chat", "--target", "fixture-key", "--guardian", "keeper"]
        assert options["input"] == message.encode("utf-8")
        assert "stdin" not in options
        assert options["timeout"] == _conduct.TEAMS_SEND_TIMEOUT
        assert not (path.parent / "farewell-chat.attempt").exists()
        assert (path.parent / "farewell-chat.pending").is_file()
        calls.append(command)
        if timed_out:
            raise subprocess.TimeoutExpired(command, options["timeout"], output="fixture secret")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", send)
    assert notify(approved, "farewell") == int(timed_out)
    output = capsys.readouterr()
    if timed_out:
        assert output.err == "failed: farewell on channel chat: Teams delivery timed out\n"
    else:
        assert output.out == "sent: farewell on channel chat (message confirmed)\n"
    assert (path.parent / "farewell-chat.attempt").read_bytes() == (b"" if timed_out else b"confirmed\n")
    assert not (path.parent / "farewell-chat.pending").exists()
    assert notify(approved, "farewell") == 1
    assert len(calls) == 1


@pytest.mark.parametrize("sender_status", ["missing", "usage-error", "unconfirmed"])
def test_notify_teams_farewell_can_retry_when_the_sender_never_attempted_delivery(
    approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, sender_status: str
) -> None:
    home, path, data = approved
    change_rows(home, ROW | {"kind": "teams", "target": "fixture-key"})
    data["channels"][0].update(kind="teams", target="fixture-key")
    calls = []

    def send(command: list[str], **_options: Any) -> subprocess.CompletedProcess:
        assert not (path.parent / "farewell-chat.attempt").exists()
        calls.append(command)
        if len(calls) == 1:
            if sender_status == "missing":
                raise FileNotFoundError()
            return subprocess.CompletedProcess(command, 2 if sender_status == "usage-error" else 1)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", send)
    assert notify(approved, "farewell") == 1
    output = capsys.readouterr()
    attempt = path.parent / "farewell-chat.attempt"
    assert not (path.parent / "farewell-chat.pending").exists()
    if sender_status == "unconfirmed":
        assert "Teams delivery was not confirmed" in output.err
        assert attempt.read_bytes() == b""
        assert notify(approved, "farewell") == 1
        assert len(calls) == 1
    else:
        assert "Teams delivery was not attempted" in output.err
        assert not attempt.exists()
        assert notify(approved, "farewell") == 0
        assert len(calls) == 2


def test_notify_teams_farewell_refuses_a_pending_send_after_interruption(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, path, data = approved
    change_rows(home, ROW | {"kind": "teams", "target": "fixture-key"})
    data["channels"][0].update(kind="teams", target="fixture-key")
    (path.parent / "farewell-chat.pending").touch()

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("a previous sender may have delivered the farewell")

    monkeypatch.setattr(subprocess, "run", forbidden)
    assert notify(approved, "farewell") == 1
    assert "was already attempted; check the chat and the report" in capsys.readouterr().err


def test_notify_report_sends_result_section_to_still_matching_channels(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, path, data = approved
    change_rows(home, ROW | {"guardian": "recipient"})
    data["channels"].append({"id": "spare", "kind": "telegram", "target": "2", "farewell": "Leaving"})
    (path.parent / "report.md").write_text("# Handover\n\n## Result\nMoved.\n" + "x" * 3500 + "\n## Notes\nPrivate\n", encoding="utf-8")
    post = FakePost()
    monkeypatch.setattr(_telegram, "call_bot", post)
    assert notify(approved, "report") == 0
    assert capsys.readouterr().out == "sent: report on channel chat (message 101)\nskipped: channel spare (binding changed)\n"
    assert post.calls[0][2] == {"chat_id": "1", "text": "Moved."}


@pytest.mark.parametrize("change", ["ownership", "target", "none"])
def test_notify_teams_report_requires_the_approved_recipient_and_binding(
    approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    home, path, data = approved
    data.pop("guardian")
    data.update(operation="give", channel="chat", **{"from": "keeper", "to": "recipient"})
    data["channels"][0].update(kind="teams", target="fixture-key")
    change_rows(
        home,
        ROW | {"kind": "teams", "target": "new-key" if change == "target" else "fixture-key", "guardian": "keeper" if change == "ownership" else "recipient"},
        {"id": "spare", "kind": "teams", "target": "different-key", "guardian": "recipient" if change == "ownership" else "keeper"},
    )
    report = path.parent / "report.md"
    report.write_text("## Result\nMoved.\n", encoding="utf-8")
    calls = []

    def send(command: list[str], **options: Any) -> subprocess.CompletedProcess:
        assert command[-6:] == ["--channel", "chat", "--target", "fixture-key", "--guardian", "recipient"]
        assert options["input"] == b"Moved."
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", send)
    assert notify(approved, "report") == 0
    output = capsys.readouterr().out
    assert len(calls) == int(change == "none")
    assert ("sent: report on channel chat" in output) is (change == "none")
    assert report.read_text(encoding="utf-8") == "## Result\nMoved.\n"


@pytest.fixture
def fake_conductor(approved: tuple[Path, Path, dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    home, brief, _ = approved
    folder = brief.parent
    code = folder / "fake-tool.py"
    code.write_text(
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "names = ('LEGION_ROLE', 'LEGION_TASK', 'LEGION_LAUNCH_ID', 'TELEGRAM_BOT_TOKEN', 'TELEGRAM_STATE_DIR', 'CLAUDE_CONFIG_DIR')\n"
        "payload = dict(pid=os.getpid(), argv=sys.argv[1:], environment={key: os.environ.get(key) for key in names})\n"
        "Path('started.tmp').write_text(json.dumps(payload), encoding='utf-8')\n"
        "Path('started.tmp').rename('started.json')\n"
        "deadline = time.monotonic() + 40\n"
        "while not Path('finish').exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.02)\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        program = folder / "fake-tool.cmd"
        program.write_text(f'@echo off\n"{sys.executable}" "{code}" %*\n', encoding="utf-8")
    else:
        program = folder / "fake-tool"
        program.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(code))} "$@"\n', encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
    settings_path = _home.settings_path(home)
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    settings["agents"][0]["command"] = str(program)
    settings_path.write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fixture")
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(home / "foreign-state"))
    try:
        yield folder
    finally:
        (folder / "finish").touch()
        deadline = time.monotonic() + 8
        while _stop_event.running_members(home) and time.monotonic() < deadline:
            time.sleep(0.05)


def conductor_payload(folder: Path) -> dict[str, Any]:
    path = folder / "started.json"
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, PermissionError):
            # Windows can briefly deny access as the fake publishes the file by rename.
            time.sleep(0.02)
    pytest.fail("the fake conductor did not publish its startup record")


@pytest.mark.integration
def test_dispatch_returns_on_ready_registration_and_sanitizes_environment(approved: tuple[Path, Path, dict[str, Any]], fake_conductor: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, _, _ = approved
    assert conduct(approved) == 0
    assert capsys.readouterr().out == f"conducting: move (report {fake_conductor / 'report.md'})\n"
    payload = conductor_payload(fake_conductor)
    assert _stop_event.running_members(home) == {("claude", ACCOUNT): 1}
    assert (fake_conductor / "task.md").read_text(encoding="utf-8") == rendered_task(approved)
    assert payload["environment"] == {
        "LEGION_ROLE": "member",
        "LEGION_TASK": str(fake_conductor / "task.md"),
        "LEGION_LAUNCH_ID": None,
        "TELEGRAM_BOT_TOKEN": None,
        "TELEGRAM_STATE_DIR": str(home / ".legion/channels/telegram/.none"),
        "CLAUDE_CONFIG_DIR": str(home / "config"),
    }
    assert "--strict-mcp-config" in payload["argv"]
    assert "--mcp-config" not in payload["argv"]
    assert not list((home / ".legion/channels/telegram").glob("*/*.pid"))
    assert not list((home / ".legion/channels/telegram/.none").iterdir())


@pytest.mark.integration
def test_dispatch_without_ready_ends_the_child_and_changes_nothing(approved: tuple[Path, Path, dict[str, Any]], fake_conductor: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, _, data = approved
    # The fake launcher runs the real CLI and fails before it can register if account setup fails.
    state = home / ".legion/channels/telegram/.none"
    state.mkdir()
    (state / "unexpected").touch()
    assert conduct(approved) == 1
    assert "the conductor did not start; nothing changed" in capsys.readouterr().err
    assert not (fake_conductor / "task.md").exists()
    assert not (fake_conductor / "started.json").exists()
    assert assignment(Path(data["from"])).read_text(encoding="utf-8") == "keeper\n"
    assert not _stop_event.running_members(home)


@pytest.mark.integration
def test_ready_conductor_survives_dispatcher_exit_and_initiator_sleep(approved: tuple[Path, Path, dict[str, Any]], fake_conductor: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, brief, data = approved
    (_home.run_folder(home) / f"{os.getpid()}.pid").unlink()
    write_brief(brief, data)
    args = ["--home", str(home), "guardian", "conduct", str(brief), "--account", ACCOUNT, "keeper", "--from", data["from"], "--to", data["to"]]
    script = (
        "import subprocess, sys, time, threading\nfrom pathlib import Path\n"
        "from legion.core._stop_event import registered\n"
        "stop = threading.Event()\n"
        f"with registered(Path({str(home)!r}), stop.set, account=('claude', {ACCOUNT!r}), launch_id={LAUNCH!r}, guardian='keeper', repo={data['from']!r}):\n"
        f" result = subprocess.run([sys.executable, '-m', 'legion.cli', *{args!r}], capture_output=True)\n"
        f" Path({str(fake_conductor / 'dispatcher-result')!r}).write_text(str(result.returncode) + ' ' + result.stdout.decode() + result.stderr.decode(), encoding='utf-8')\n"
        " stop.wait(35)\n"
    )
    with subprocess.Popen([sys.executable, "-c", script]) as initiator:
        try:
            assert wait_for_file(fake_conductor / "dispatcher-result").startswith("0 conducting: move")
            payload = conductor_payload(fake_conductor)
            conductor = psutil.Process(payload["pid"])
            assert run(["--home", str(home), "guardian", "sleep", "keeper", "--launch-id", LAUNCH]) == 0
            assert capsys.readouterr().out.startswith("asleep: keeper")
            initiator.wait(timeout=10)
            assert _stop_event.still_running(conductor)
        finally:
            if initiator.poll() is None:
                _process.end_tree(psutil.Process(initiator.pid))


@pytest.mark.integration
def test_dispatch_timeout_ends_the_unregistered_process(approved: tuple[Path, Path, dict[str, Any]], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home, brief, _ = approved
    children: list[subprocess.Popen[Any]] = []
    original = subprocess.Popen

    def launcher(args: list[str], *rest: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        if args[:3] != [sys.executable, "-m", "legion.cli"] or "run" not in args:
            return original(args, *rest, **kwargs)
        process = original([sys.executable, "-c", "import time; time.sleep(60)"], *rest, **kwargs)
        children.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", launcher)
    monkeypatch.setattr(_stop_event, "WAIT_SECONDS", 0.25)
    try:
        assert conduct(approved) == 1
        assert capsys.readouterr().err == "the conductor did not start; nothing changed\n"
        (child,) = children
        assert child.poll() is not None
        assert not _stop_event.running_members(home)
        assert {path.name for path in brief.parent.iterdir()} == {"brief.md", "conductor.log"}
    finally:
        for child in children:
            if child.poll() is None:
                _process.end_tree(psutil.Process(child.pid))


@pytest.mark.integration
def test_ordinary_member_contract_unchanged(approved: tuple[Path, Path, dict[str, Any]], fake_conductor: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _, _ = approved
    monkeypatch.chdir(fake_conductor)
    monkeypatch.setenv("LEGION_ROLE", "member")
    monkeypatch.setenv("LEGION_TASK", str(fake_conductor / "ordinary.md"))
    (fake_conductor / "finish").touch()
    assert run(["--home", str(home), "run", "--account", ACCOUNT, "--", "-p", "ordinary work"]) == 0
    payload = conductor_payload(fake_conductor)
    assert payload["argv"] == ["-p", "ordinary work"]
    assert payload["environment"]["LEGION_TASK"] == str(fake_conductor / "ordinary.md")
    assert payload["environment"]["LEGION_LAUNCH_ID"] is None


TASK_OPENING = "This is a conductor task. It replaces the routine member flow: write no code, tests or commits, read only this folder, and write only report.md."


def task_commands(task: str) -> list[list[str]]:
    return [shlex.split(line) for code in task.split("\x60\x60\x60sh\n")[1:] for line in code.split("\x60\x60\x60", 1)[0].splitlines()]


def rendered_task(approved: tuple[Path, Path, dict[str, Any]]) -> str:
    home, brief, data = approved
    write_brief(brief, data)
    return _conduct.render_task(_conduct.read_brief(home, brief))


def test_task_text_orders_farewell_sleep_transfer_result_wake(approved: tuple[Path, Path, dict[str, Any]]) -> None:
    # Contract text evidence for report publication and the ordered cutover.
    task = rendered_task(approved)
    guide = (PLUGIN_ROOT / "skills/legion-overseer/references/conductor.md").read_text(encoding="utf-8")
    # Compare the prose outside the fenced command blocks.
    assert task.split("```")[::2] == guide.split("```")[::2]
    assert [command[2] for command in task_commands(task)[:4]] == ["notify", "sleep", "transfer", "wake"]
    assert task.index("Publish the transfer result") < task.index("legion guardian wake") < task.index("Append the wake outcome")
    assert "3500 characters" in task


@pytest.mark.parametrize("operation", ["move", "give"])
def test_task_text_recovery_rules_and_exact_recovery_commands_for_move_and_give(approved: tuple[Path, Path, dict[str, Any]], operation: str) -> None:
    # Contract text evidence for exact recovery operands and the stop rules.
    _, brief, data = approved
    if operation == "give":
        make_give(approved)
    task = rendered_task(approved)
    commands = task_commands(task)
    subject = [data["guardian"]] if operation == "move" else ["--channel", data["channel"]]
    forward = ["legion", "guardian", "transfer", *subject, "--from", data["from"], "--to", data["to"]]
    reverse = ["legion", "guardian", "transfer", *subject, "--from", data["to"], "--to", data["from"]]
    wake_repo = data["to"] if operation == "move" else data["initiator"]["repo"]
    restore_repo = data["from"] if operation == "move" else data["initiator"]["repo"]
    report = ["--report", str(brief.with_name("report.md"))]
    wakes = [command for command in commands if command[:3] == ["legion", "guardian", "wake"]]
    assert wakes == [
        ["legion", "guardian", "wake", "keeper", wake_repo, "--account", data["wake"]["account"], *report],
        ["legion", "guardian", "wake", "keeper", restore_repo, "--account", data["restore"]["account"], *report],
    ]
    for command in (
        ["legion", "status"],
        [*forward, "--check"],
        [*reverse, "--check"],
        reverse,
        ["legion", "guardian", "notify", str(brief), "report"],
    ):
        assert command in commands
    for rule in ("retry once", "changed nothing", "confirmed mutation", "bindings still match", "Never stop an unexpected launch", "Leave any need for a new dispatch to the overseer"):
        assert rule in task


def test_task_text_takes_precedence_over_member_flow(approved: tuple[Path, Path, dict[str, Any]]) -> None:
    # Contract text evidence that a conductor skips the ordinary member workflow.
    assert rendered_task(approved).splitlines()[0] == TASK_OPENING


def make_give(approved: tuple[Path, Path, dict[str, Any]]) -> None:
    home, _, data = approved
    data.pop("guardian")
    data.update(operation="give", channel="chat")
    data["wake"]["account"] = "claude-b"
    account_path = _home.settings_path(home)
    settings = json.loads(account_path.read_text(encoding="utf-8"))
    settings["agents"].append(agent("claude-b", home / "config-b", "claude", sys.executable).model_dump(mode="json", by_alias=True, exclude_none=True))
    account_path.write_text(json.dumps(settings), encoding="utf-8")
    # The recipient initiates from its own repository and gains the channel on wake.
    data.update({"from": "recipient", "to": "keeper"})
    change_rows(home, ROW | {"guardian": "recipient"})


@contextmanager
def give_dispatch(approved: tuple[Path, Path, dict[str, Any]], monkeypatch: pytest.MonkeyPatch, *, give: bool) -> Iterator[None]:
    if not give:
        yield
        return
    make_give(approved)
    with monkeypatch.context() as patch:
        terminal_available(patch)
        yield


@dataclass
class Rehearsal:
    # A fake conductor plays scripted decisions using only commands from task.md.

    home: Path
    folder: Path
    source: Path
    destination: Path
    capture: pytest.CaptureFixture[str]
    post: FakePost
    commands: list[list[str]]

    @property
    def report(self) -> Path:
        return self.folder / "report.md"

    def execute(self, verb: str, *, check: bool = False, reverse: bool = False) -> tuple[int, str]:
        if verb == "status":
            (command,) = [words for words in self.commands if words[1:] == ["status"]]
        elif verb in ("farewell", "report"):
            (command,) = [words for words in self.commands if words[1:3] == ["guardian", "notify"] and words[-1] == verb]
        else:
            matches = [words for words in self.commands if words[1:3] == ["guardian", verb] and ("--check" in words) == check]
            command = matches[int(reverse)]
        code = run(command[1:])
        output = self.capture.readouterr()
        return code, (output.out + output.err).strip()

    def require(self, verb: str, prefix: str, **options: bool) -> str:
        code, result = self.execute(verb, **options)
        assert code == 0, result
        assert result.startswith(prefix), result
        return result

    def record(self, result: str, *details: str) -> None:
        self.report.write_text("\n".join((result.splitlines()[0], "", "## Result", result, "## Details", *details)) + "\n", encoding="utf-8")


@pytest.fixture
def rehearsal(
    approved: tuple[Path, Path, dict[str, Any]], fake_conductor: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[Rehearsal]:
    home, _, data = approved
    source, destination = Path(data["from"]), Path(data["to"])
    (_home.run_folder(home) / f"{os.getpid()}.pid").unlink()
    post = FakePost()
    monkeypatch.setattr(_telegram, "call_bot", post)
    # Use the account launcher to dispatch the fake conductor, then play its decisions
    # in-process so the real CLI uses the fixture's external IO boundaries.
    script = (
        "import threading\nfrom pathlib import Path\nfrom legion.core._stop_event import registered\n"
        "stop = threading.Event()\n"
        f"with registered(Path({str(home)!r}), stop.set, account=('claude', {ACCOUNT!r}), launch_id={LAUNCH!r}, guardian='keeper', repo={str(source)!r}):\n"
        f" Path({str(fake_conductor / 'initiator-ready')!r}).write_text('ready')\n"
        " stop.wait(40)\n"
    )
    with subprocess.Popen([sys.executable, "-c", script]) as initiator:
        try:
            wait_for_file(fake_conductor / "initiator-ready")
            with give_dispatch(approved, monkeypatch, give=getattr(request, "param", "move") == "give"):
                assert conduct(approved, "--check") == 0
                assert capsys.readouterr().out.startswith("ready:")
                code = conduct(approved)
                output = capsys.readouterr()
                assert code == 0, output.err
                assert output.out.startswith("conducting:")
                payload = conductor_payload(fake_conductor)
                assert payload["environment"]["LEGION_TASK"] == str(fake_conductor / "task.md")
                assert conduct(approved) == 0
                assert capsys.readouterr().out == "skip: conductor dispatch (already done)\n"
            monkeypatch.chdir(fake_conductor)
            monkeypatch.setenv("LEGION_HOME", str(home))
            monkeypatch.setenv("LEGION_ROLE", "member")
            monkeypatch.setenv("LEGION_TASK", payload["environment"]["LEGION_TASK"])
            monkeypatch.delenv("LEGION_LAUNCH_ID")
            task = Path(payload["environment"]["LEGION_TASK"]).read_text(encoding="utf-8")
            yield Rehearsal(home, fake_conductor, source, destination, capsys, post, task_commands(task))
        finally:
            if initiator.poll() is None:
                initiator.terminate()
            initiator.wait(timeout=10)


@pytest.fixture
def fake_wake(rehearsal: Rehearsal, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[Path, str]]]:
    # Replace the detached process boundary. The fake Guardian receives the real
    # launch payload, observes the report at startup and publishes its lease.
    calls: list[tuple[Path, str]] = []
    children: list[subprocess.Popen[Any]] = []
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda program: None if program == "wt" else which(program))

    class WakeProcess(subprocess.Popen[bytes]):
        def __init__(self, command: list[str], **options: Any) -> None:
            if "legion.services.channels._overseer" not in command:
                super().__init__(command, **options)
                return
            payload = json.loads(base64.urlsafe_b64decode(command[-1]))
            repo = Path(command[-2])
            report = rehearsal.report.read_text(encoding="utf-8")
            assert str(rehearsal.report) in payload["arguments"][-1]
            assert payload["arguments"][-1].startswith(f"Transfer result: {report.splitlines()[0][:300]} Continue as the overseer.")
            calls.append((repo, report))
            children.append(self)
            if (repo / "fail-wake").exists():
                super().__init__([sys.executable, "-c", "raise SystemExit(7)"])
                return
            super().__init__([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE)
            path = lease_path(repo)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(Lease(payload["tool"], payload["account"], payload["launch_id"]).to_json(), encoding="utf-8")
            registration(rehearsal.home, self.pid, payload["launch_id"], guardian=payload["guardian"], repo=repo)

    monkeypatch.setattr(subprocess, "Popen", WakeProcess)
    try:
        yield calls
    finally:
        for child in children:
            child.communicate(b"x" if child.stdin else None, timeout=10)


@pytest.mark.integration
def test_rehearsal_move_success_report_published_before_wake(rehearsal: Rehearsal, fake_wake: list[tuple[Path, str]]) -> None:
    rehearsal.require("farewell", "sent:")
    rehearsal.require("sleep", "asleep:")
    moved = rehearsal.require("transfer", "moved:")
    rehearsal.record(moved)
    woke = rehearsal.require("wake", "woke:")
    assert fake_wake == [(rehearsal.destination, f"{moved}\n\n## Result\n{moved}\n## Details\n")]
    rehearsal.record(f"{moved}\n{woke}")
    rehearsal.require("report", "sent:")
    assert rehearsal.post.calls[-1][2]["text"] == f"{moved}\n{woke}"
    assert not assignment(rehearsal.source).exists()
    assert assignment(rehearsal.destination).read_text(encoding="utf-8") == "keeper\n"


@pytest.mark.integration
def test_rehearsal_failed_farewell_stops_before_sleep(rehearsal: Rehearsal) -> None:
    rehearsal.post.error = _telegram.TelegramError("fixture: delivery unconfirmed")
    code, message = rehearsal.execute("farewell")
    assert code == 1
    assert message.startswith("failed: farewell")
    rehearsal.record("Transfer stopped before sleep.", message)
    assert rehearsal.execute("farewell")[0] == 1
    assert len(rehearsal.post.calls) == 1
    assert [row[0] for row in _stop_event.awake_launches(rehearsal.home)] == ["keeper"]
    assert assignment(rehearsal.source).exists()
    assert not assignment(rehearsal.destination).exists()


@pytest.mark.integration
def test_rehearsal_sleep_refusal_can_retry_after_competing_launch_exits(rehearsal: Rehearsal) -> None:
    rehearsal.require("farewell", "sent:")
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE) as competing:
        try:
            registration(rehearsal.home, competing.pid, "b" * 32, "keeper", rehearsal.destination)
            code, refusal = rehearsal.execute("sleep")
            assert code == 1
            assert "two live launches" in refusal
            rehearsal.require("status", "accounts\n")
            assert {row[2] for row in _stop_event.awake_launches(rehearsal.home)} == {LAUNCH, "b" * 32}
            assert assignment(rehearsal.source).exists()
            assert not assignment(rehearsal.destination).exists()
        finally:
            competing.communicate(b"x", timeout=10)
    rehearsal.require("status", "accounts\n")
    rehearsal.require("sleep", "asleep:")
    rehearsal.require("transfer", "moved:")


@pytest.mark.integration
def test_rehearsal_other_participant_wakes_after_preflight_transfer_refuses(rehearsal: Rehearsal) -> None:
    rehearsal.require("farewell", "sent:")
    rehearsal.require("sleep", "asleep:")
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE) as late:
        try:
            registration(rehearsal.home, late.pid, "b" * 32, "recipient", rehearsal.destination)
            code, refusal = rehearsal.execute("transfer")
            assert code == 1
            assert "recipient is awake" in refusal
            status = rehearsal.require("status", "accounts\n")
            assert "recipient" in status
            assert str(rehearsal.destination) in status
            assert not (rehearsal.home / ".legion/version").exists()
            assert rehearsal.execute("transfer", check=True)[0] == 1
            assert rehearsal.execute("transfer", check=True, reverse=True)[0] == 1
            assert late.poll() is None
            assert assignment(rehearsal.source).exists()
            assert not assignment(rehearsal.destination).exists()
        finally:
            late.communicate(b"x", timeout=10)


@pytest.mark.integration
def test_rehearsal_interrupted_move_then_finish(rehearsal: Rehearsal, monkeypatch: pytest.MonkeyPatch) -> None:
    rehearsal.require("farewell", "sent:")
    rehearsal.require("sleep", "asleep:")
    unlink = Path.unlink

    def interrupt(path: Path, missing_ok: bool = False) -> None:
        if path == assignment(rehearsal.source):
            raise PermissionError("fixture interrupted source removal")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", interrupt)
        assert rehearsal.execute("transfer") == (1, "fixture interrupted source removal")
    assert assignment(rehearsal.source).exists()
    assert assignment(rehearsal.destination).exists()
    rehearsal.require("status", "accounts\n")
    rehearsal.require("transfer", "ready:", check=True)
    rehearsal.require("transfer", "ready:", check=True, reverse=True)
    rehearsal.require("transfer", "moved:")
    assert not assignment(rehearsal.source).exists()
    assert assignment(rehearsal.destination).exists()


@pytest.mark.integration
def test_rehearsal_refused_reversal_reports_state_and_command(rehearsal: Rehearsal) -> None:
    rehearsal.require("farewell", "sent:")
    rehearsal.require("sleep", "asleep:")
    rehearsal.require("transfer", "moved:")
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"], stdin=subprocess.PIPE) as unexpected:
        try:
            registration(rehearsal.home, unexpected.pid, "b" * 32, "keeper", rehearsal.destination)
            code, refusal = rehearsal.execute("transfer", check=True, reverse=True)
            assert code == 1
            assert "keeper is awake" in refusal
            status = rehearsal.require("status", "accounts\n")
            recovery = shlex.join([words for words in rehearsal.commands if words[1:3] == ["guardian", "transfer"] and "--check" not in words][1])
            rehearsal.record("Move complete. Reversal blocked by an unexpected launch.", refusal, status, recovery)
            rehearsal.require("report", "sent:")
            assert str(rehearsal.destination) in status
            assert recovery in rehearsal.report.read_text(encoding="utf-8")
            assert unexpected.poll() is None
            assert not assignment(rehearsal.source).exists()
            assert assignment(rehearsal.destination).exists()
        finally:
            unexpected.communicate(b"x", timeout=10)


@pytest.mark.integration
def test_rehearsal_failed_wake_restores_initiator(rehearsal: Rehearsal, fake_wake: list[tuple[Path, str]]) -> None:
    rehearsal.require("farewell", "sent:")
    rehearsal.require("sleep", "asleep:")
    moved = rehearsal.require("transfer", "moved:")
    rehearsal.record(moved)
    (rehearsal.destination / "fail-wake").touch()
    code, refusal = rehearsal.execute("wake")
    assert code == 1
    assert "exited with code 7" in refusal
    rehearsal.require("status", "accounts\n")
    rehearsal.require("transfer", "skip:", check=True)
    rehearsal.require("transfer", "ready:", check=True, reverse=True)
    assert _settings_io.load(rehearsal.home).channels[0].target == "1"
    reversed_move = rehearsal.require("transfer", "moved:", reverse=True)
    rehearsal.record("Restored the original assignment.", refusal, reversed_move)
    rehearsal.require("wake", "woke:", reverse=True)
    assert [repo for repo, _ in fake_wake] == [rehearsal.destination, rehearsal.source]
    assert "Restored the original assignment." in fake_wake[-1][1]
    assert assignment(rehearsal.source).exists()
    assert not assignment(rehearsal.destination).exists()


@pytest.mark.integration
@pytest.mark.usefixtures("fake_wake")
def test_rehearsal_failed_report_delivery_still_writes_report(rehearsal: Rehearsal) -> None:
    rehearsal.require("farewell", "sent:")
    rehearsal.require("sleep", "asleep:")
    moved = rehearsal.require("transfer", "moved:")
    rehearsal.record(moved)
    woke = rehearsal.require("wake", "woke:")
    rehearsal.record(f"{moved}\n{woke}")
    rehearsal.post.error = _telegram.TelegramError("fixture: delivery unconfirmed")
    code, failure = rehearsal.execute("report")
    assert code == 1
    assert failure.startswith("failed: report")
    rehearsal.record(f"{moved}\n{woke}", failure)
    assert rehearsal.report.read_text(encoding="utf-8").splitlines() == [moved, "", "## Result", moved, woke, "## Details", failure]


@pytest.mark.integration
@pytest.mark.parametrize("rehearsal", ["give"], indirect=True)
def test_other_guardian_stays_asleep(rehearsal: Rehearsal, fake_wake: list[tuple[Path, str]]) -> None:
    rehearsal.require("farewell", "sent:")
    rehearsal.require("sleep", "asleep:")
    rehearsal.record(rehearsal.require("transfer", "gave:"))
    rehearsal.require("wake", "woke:")
    assert [row[0] for row in _stop_event.awake_launches(rehearsal.home)] == ["keeper"]
    assert [repo for repo, _ in fake_wake] == [rehearsal.source]
    assert _settings_io.load(rehearsal.home).channels[0].guardian == "keeper"
