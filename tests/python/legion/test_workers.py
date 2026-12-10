import json
import re
import shlex
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pytest
from click.testing import CliRunner, Result
from dispatch_fakes import reserve
from filelock import FileLock, Timeout
from launcher_fakes import fake_cli, only_on_path
from settings_fakes import save_settings
from ssh_fake import SYSTEM, Workers, windows_executable

from legion.cli import main
from legion.core import _home, _settings_io
from legion.core._settings_models import Agent, PersonalisationSettings, ssh_selector
from legion.services.accounts import _accounts, _remove
from legion.services.workers import (
    Failure,
    Reply,
    WorkerError,
    _remote,
    _setup,
)
from legion.services.workers import _ssh
from legion.services.workers._ssh import Call

from legion.core._lifetime import administrator

IDENTITY = "5b1e" * 8
OTHER = "9c2d" * 8
MARKER = "synthetic-secret-value"
PROTOCOL_LINE = "exchange protocol 4 expected, worker speaks 2; update Legion on the side that is older."
ADMIN = "Legion does not run as an administrator on a worker; use a dedicated login."
CLAUDE_MISSING = Reply(2, b"the claude program is not installed on this worker", None)


def hello(identity: str | None, os: str = "linux", protocol: object = 4) -> Reply:
    return Reply(
        0, json.dumps({"protocol": protocol, "os": os, "root": "/run/remote", "identity": identity, "version": "0.39.0", "programs": {"claude": True, "codex": False, "git": True}}).encode(), None
    )


def account(state: str, tool: str | None = "claude") -> Reply:
    return Reply(0, json.dumps({"state": state, "tool": tool}).encode(), None)


class Transport:
    def __init__(self) -> None:
        self.alias = "build-box"
        self.replies: dict[str, list[Reply]] = {}
        self.calls: list[tuple[str, ...]] = []

    def run(self, worker: str, system: str, verb: str, *operands: str, stdin: bytes, timeout: float) -> Reply:
        assert worker == self.alias
        self.calls.append((verb, *operands))
        answers = self.replies[verb]
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def reply(self, **replies: Reply) -> None:
        self.replies.update({verb.replace("_", "-"): [answer] for verb, answer in replies.items()})

    def verbs(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> Transport:
    transport = Transport()
    monkeypatch.setattr(_setup, "run", transport.run)
    monkeypatch.setattr(_setup, "probe", lambda _worker: _ssh.SystemProbe("linux"))
    return transport


def stored(home: Path) -> PersonalisationSettings:
    return _settings_io.load(home)


def record(home: Path, *, account_ids: list[str] | None = None, identity: str = IDENTITY, alias: str = "build-box") -> None:
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": name, "tool": "claude", "worker": ssh_selector(alias)} for name in account_ids or []],
        "channels": [],
        "workers": [{"id": alias, "identity": identity, "os": "linux"}],
    }
    save_settings(home, PersonalisationSettings.model_validate(settings))


def test_setup_plans_without_yes_and_changes_nothing(home: Path, transport: Transport) -> None:
    transport.reply(hello=hello(None))
    result = CliRunner().invoke(main, ["--home", str(home), "remote", "setup", "build-box"])
    assert result.exit_code == 0
    assert result.output.splitlines() == ["enroll worker build-box", "record worker build-box", "Nothing changed. Run again with --yes to apply."]
    assert transport.verbs() == ["hello"]
    assert not (home / ".legion").exists()


def test_remote_remove_requires_the_alias_as_configured_in_ssh(home: Path) -> None:
    record(home)
    before = _home.settings_path(home).read_bytes()
    result = CliRunner().invoke(main, ["--home", str(home), "remote", "remove", "ssh:build-box"])
    assert result.exit_code == 1
    assert _home.settings_path(home).read_bytes() == before


@pytest.mark.parametrize("occupied", [account("ok", "codex"), account("absent", "codex"), CLAUDE_MISSING])
def test_add_previews_first_enrollment_and_skips_remote_id_collision(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, occupied: Reply) -> None:
    only_on_path(monkeypatch, home / "bin")
    transport.reply(hello=hello(None))
    transport.replies["account"] = [occupied, account("absent", None)]
    result = CliRunner().invoke(main, ["--home", str(home), "account", "add", "codex", "--remote", "build-box"])
    assert result.exit_code == 0, result.output
    assert "Add Codex account codex2 on SSH worker build-box." in result.output
    assert "Enrol" in result.output
    assert "Apply? [y/N]" in result.output
    assert not (home / ".legion").exists()
    assert transport.verbs() == ["hello", "account", "account"]


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        pytest.param(Reply(255, b"", "cannot connect"), "cannot connect over ssh", id="transport"),
        pytest.param(Reply(2, b"worker identity does not match", None), "now reaches a different machine or login", id="identity"),
    ],
)
def test_add_stops_automatic_naming_when_the_candidate_check_fails(home: Path, transport: Transport, failure: Reply, message: str) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY))
    transport.replies["account"] = [failure, account("absent", None)]

    result = CliRunner().invoke(main, ["--home", str(home), "account", "add", "codex", "--remote", "build-box"])

    assert result.exit_code == 1
    assert message in result.output
    assert transport.verbs() == ["hello", "account"]


def test_setup_enrolls_records_and_a_repeat_skips(home: Path, transport: Transport) -> None:
    transport.reply(hello=Reply(0, b"shell banner\n{}\n" + hello(None).out + b"\n", None), enroll=Reply(0, IDENTITY.encode(), None))
    assert _setup.setup(home, "build-box", True) == ["enrolled: worker build-box", "wrote: worker build-box in the settings"]
    assert [(entry.id, entry.identity) for entry in stored(home).workers or []] == [("build-box", IDENTITY)]
    assert [entry.os for entry in stored(home).workers or []] == ["linux"]
    transport.reply(hello=hello(IDENTITY))
    assert _setup.setup(home, "build-box", True) == ["skip: worker build-box (already done)"]
    assert transport.verbs() == ["hello", "enroll", "hello"]


@pytest.mark.parametrize(
    ("posix", "windows", "system", "git"),
    [
        (b"banner\nlegion-os Linux\ngit version 2.43.0\n", b"", "linux", "2.43.0"),
        (b"legion-os Darwin\n", b"", "macos", None),
        (b"not legion-os Linux\n", b"banner\r\nMicrosoft Windows [Version 10.0.22631.1234]\r\n", "windows", None),
        (b"legion-os FreeBSD\n", b"extra Microsoft Windows [Version 10.0.22631]\n", None, None),
    ],
)
def test_probe_uses_full_lines_and_fixed_commands(monkeypatch: pytest.MonkeyPatch, posix: bytes, windows: bytes, system: str | None, git: str | None) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        words = command[command.index("--") + 2 :]
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        calls.append(words)
        return subprocess.CompletedProcess(command, 127 if len(calls) == 1 else 0, posix if len(calls) == 1 else windows, b"")

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    if system is None:
        with pytest.raises(WorkerError, match="this one answered as neither"):
            _ssh.probe("build-box")
    else:
        probe = _ssh.probe("build-box")
        assert probe.system == system
        assert probe.git_version == git
    assert calls[0] == [r"""printf 'legion-os %s\n' "$(uname -s)"; git --version"""]
    assert calls[1:] == ([["cmd", "/c", "ver"]] if system in (None, "windows") else [])


def test_probe_stops_on_ssh_failure_even_with_a_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        calls.append(command)
        return subprocess.CompletedProcess(command, 255, b"legion-os Linux\n", b"Host key verification failed.")

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    with pytest.raises(WorkerError, match="host key is not trusted"):
        _ssh.probe("build-box")
    assert len(calls) == 1


def test_setup_refuses_a_worker_that_is_now_another_machine(home: Path, transport: Transport) -> None:
    record(home)
    transport.reply(hello=hello(OTHER))
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == "worker build-box now reaches a different machine or login; settle its runs, then legion remote remove build-box and set it up again."
    transport.reply(hello=hello(None))
    with pytest.raises(WorkerError, match="different machine or login"):
        _setup.setup(home, "build-box", True)
    assert transport.verbs() == ["hello", "hello"]


def test_setup_refuses_an_identity_that_the_worker_made_invalid(home: Path, transport: Transport) -> None:
    transport.reply(hello=hello(None), enroll=Reply(0, b"not-an-identity", None))
    with pytest.raises(WorkerError, match="does not understand"):
        _setup.setup(home, "build-box", True)
    assert not (home / ".legion").exists()


@pytest.mark.parametrize("protocol", [None, True, 4.0, "4", 2])
@pytest.mark.parametrize(("recorded", "yes"), [(False, False), (False, True), (True, True)])
def test_setup_refuses_bad_hello_protocol(home: Path, transport: Transport, protocol: object, recorded: bool, yes: bool) -> None:
    if recorded:
        record(home)
    transport.reply(hello=hello(IDENTITY, protocol=protocol))
    line = PROTOCOL_LINE if type(protocol) is int and protocol == 2 else "does not understand"
    with pytest.raises(WorkerError, match=re.escape(line)):
        _setup.setup(home, "build-box", yes)
    assert transport.verbs() == ["hello"]


@pytest.mark.parametrize(
    ("failure", "line"),
    [
        ("host key not trusted", "worker build-box: the host key is not trusted; check it yourself with ssh build-box, then run this again."),
        ("cannot connect", "worker build-box: cannot connect over ssh; check Host build-box in your SSH config."),
        ("legion not found", "worker build-box: Legion was not found at its worker path; run legion remote deploy build-box."),
    ],
)
def test_setup_names_each_transport_failure_without_raw_text(home: Path, transport: Transport, failure: Failure, line: str) -> None:
    transport.reply(hello=Reply(255, MARKER.encode(), failure))
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == line


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (ADMIN, f"worker build-box: {ADMIN}"),
        (PROTOCOL_LINE, f"worker build-box: {PROTOCOL_LINE}"),
        ("this worker operating system is not supported", "worker build-box: Legion workers on this operating system are not supported yet."),
        (f"unrecognised {MARKER}", "worker build-box: the worker refused the request."),
    ],
)
def test_setup_shows_only_the_workers_known_refusals(home: Path, transport: Transport, text: str, line: str) -> None:
    transport.reply(hello=Reply(2, text.encode(), None))
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == line


def test_setup_refuses_a_system_outside_windows_linux_and_macos(home: Path, transport: Transport) -> None:
    transport.reply(hello=hello(None, os="freebsd"))
    with pytest.raises(WorkerError, match="Legion workers on this operating system are not supported yet"):
        _setup.setup(home, "build-box", True)


def test_setup_refuses_an_answer_it_cannot_read(home: Path, transport: Transport) -> None:
    transport.reply(hello=Reply(0, b"[1, 2]", None))
    with pytest.raises(WorkerError, match="does not understand"):
        _setup.setup(home, "build-box", True)
    transport.reply(hello=Reply(0, b"plain words", None))
    with pytest.raises(WorkerError, match="does not understand"):
        _setup.setup(home, "build-box", True)


def test_remove_changes_the_record_only_and_repeats_as_a_skip(home: Path, transport: Transport) -> None:
    assert _setup.remove(home, "build-box") == ["skip: worker build-box (already done)"]
    record(home)
    assert _setup.remove(home, "build-box") == ["removed: worker build-box (nothing was changed on the worker)"]
    assert stored(home).workers is None
    assert _setup.remove(home, "build-box") == ["skip: worker build-box (already done)"]
    assert transport.calls == []


def test_remove_is_refused_while_accounts_are_placed_there(home: Path) -> None:
    record(home, account_ids=["claude-remote", "claude-other"])
    with pytest.raises(WorkerError) as refusal:
        _setup.remove(home, "build-box")
    assert str(refusal.value) == "worker build-box still has accounts: claude-remote, claude-other; remove them first."
    assert [entry.id for entry in stored(home).workers or []] == ["build-box"]


def ssh_add(home: Path, name: str = "claude-remote", *flags: str, tool: str = "claude", worker: str = "build-box") -> Result:
    return CliRunner().invoke(main, ["--home", str(home), "account", "add", tool, name, "--remote", worker, *flags])


def test_add_remote_plans_adopts_and_repeats(home: Path, transport: Transport) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account=account("ok"))
    preview = ssh_add(home)
    assert preview.exit_code == 0, preview.output
    assert "Use the existing Claude account claude-remote on build-box." in preview.output
    assert "Nothing changed." in preview.output
    assert stored(home).agents == []

    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1].endswith("account signin claude-remote")
    [agent] = stored(home).agents
    assert agent.id == "claude-remote"
    assert agent.worker == "build-box"
    assert agent.config_dir is None
    repeated = ssh_add(home, "claude-remote", "--yes")
    assert "skip: account claude-remote (already done)" in repeated.output
    assert "account-add" not in transport.verbs()


def test_add_remote_requires_the_named_accounts_stock_program(home: Path, transport: Transport) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account=CLAUDE_MISSING)

    result = ssh_add(home, "claude-remote", "--yes")

    assert result.exit_code == 1
    assert "the claude program is not installed there; install it for this login first." in result.output
    assert stored(home).agents == []


@pytest.mark.parametrize("recorded", [False, True])
def test_add_remote_adds_on_the_worker_only_with_yes(home: Path, transport: Transport, recorded: bool) -> None:
    record(home, account_ids=["claude-remote"] if recorded else None)
    transport.reply(hello=hello(IDENTITY), account=account("absent", None), account_add=Reply(0, b"added", None))
    preview = ssh_add(home)
    assert preview.exit_code == 0, preview.output
    assert "Create and verify claude-remote on build-box." in preview.output
    assert transport.verbs() == ["hello", "account"]

    transport.replies["account"] = [account("absent", None), account("absent", None), account("ok")]
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 0, result.output
    assert ("account-add", "4", IDENTITY, "claude-remote", "claude") in transport.calls
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    assert [worker.os for worker in stored(home).workers or []] == ["linux"]


@pytest.mark.parametrize("failure", ["settings", "folder"])
def test_add_remote_retries_the_same_id_after_a_worker_write_failure(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    worker_home = tmp_path / "worker"
    worker_home.mkdir()
    bin_dir = tmp_path / "bin"
    fake_cli(bin_dir, "claude", "CLAUDE_CONFIG_DIR")
    only_on_path(monkeypatch, bin_dir)
    monkeypatch.setattr(_remote._lifetime, "administrator", lambda: False)

    def run(worker: str, system: str, verb: str, *operands: str, stdin: bytes, timeout: float) -> Reply:
        assert (worker, system) == ("build-box", SYSTEM)
        assert stdin == b""
        assert timeout == _setup.STEP_SECONDS
        output = StringIO()
        with redirect_stdout(output):
            code = _remote.main([verb, *operands], home=worker_home)
        return Reply(code, output.getvalue().encode(), None)

    monkeypatch.setattr(_setup, "run", run)
    monkeypatch.setattr(_setup, "probe", lambda _worker: _ssh.SystemProbe(SYSTEM))
    assert _setup.setup(home, "build-box", True)[0] == "enrolled: worker build-box"
    profile = worker_home / ".legion/agents/claude-remote"
    save_locked = _settings_io.save_locked
    mkdir = Path.mkdir
    fail_once = True

    def save(target: Path, settings: PersonalisationSettings) -> None:
        nonlocal fail_once
        if target == worker_home and fail_once:
            fail_once = False
            raise _settings_io.SettingsError("fixture write failure")
        save_locked(target, settings)

    def create_folder(path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        nonlocal fail_once
        if path == profile and fail_once:
            fail_once = False
            raise OSError("fixture folder failure")
        mkdir(path, mode=mode, parents=parents, exist_ok=exist_ok)

    if failure == "settings":
        monkeypatch.setattr(_settings_io, "save_locked", save)
    else:
        monkeypatch.setattr(Path, "mkdir", create_folder)
    failed = ssh_add(home, "claude-remote", "--yes")
    assert failed.exit_code == 1
    assert failed.output.splitlines()[-1].endswith("account add claude claude-remote --remote build-box")
    assert stored(home).agents == []
    assert not profile.exists()
    worker_ids = [agent.id for agent in _settings_io.load_or_empty(worker_home).agents]
    assert worker_ids == (["claude-remote"] if failure == "folder" else [])

    preview = ssh_add(home)
    assert preview.exit_code == 0, preview.output
    assert "Nothing changed." in preview.output
    assert not profile.exists()
    assert stored(home).agents == []

    retried = ssh_add(home, "claude-remote", "--yes")
    assert retried.exit_code == 0, retried.output
    assert profile.is_dir()
    [agent] = stored(home).agents
    assert agent.id == "claude-remote"
    assert agent.worker == "build-box"


@pytest.mark.parametrize("recorded", [False, True])
@pytest.mark.parametrize("answer", [account("ok", "codex"), account("absent", "codex"), account("mismatch", "claude"), account("mismatch", None)])
def test_add_remote_refuses_an_account_that_is_not_a_stock_account_of_the_tool(home: Path, transport: Transport, answer: Reply, recorded: bool) -> None:
    record(home, account_ids=["claude-remote"] if recorded else None)
    transport.reply(hello=hello(IDENTITY), account=answer)
    refusal = ssh_add(home, "claude-remote", "--yes")
    assert refusal.exit_code == 1
    assert "account claude-remote on build-box is not a stock claude account in its own folder; choose another id." in refusal.output
    assert "claude-remote --remote build-box" in refusal.output
    assert [agent.id for agent in stored(home).agents] == (["claude-remote"] if recorded else [])
    assert "account-add" not in transport.verbs()


def test_add_remote_refuses_a_worker_replaced_during_verification(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home)

    def run(worker: str, system: str, verb: str, *operands: str, stdin: bytes, timeout: float) -> Reply:
        assert system == "linux"
        if verb == "hello":
            return hello(IDENTITY)
        assert (worker, verb, operands) == ("build-box", "account", ("4", IDENTITY, "claude-remote"))
        assert stdin == b""
        assert timeout == _setup.STEP_SECONDS
        record(home, identity=OTHER)
        return account("ok")

    monkeypatch.setattr(_setup, "run", run)
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 1
    assert "worker build-box changed" in result.output
    assert stored(home).agents == []


def test_add_remote_refusals_call_nothing(home: Path, transport: Transport) -> None:
    record(home)
    save_settings(home, stored(home).model_copy(update={"agents": [Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(home / "a")})]}))
    unsupported = ssh_add(home, "copilot-remote", "--yes", tool="copilot")
    assert unsupported.exit_code == 1
    assert "Copilot runs on this machine only for now." in unsupported.output
    conflict = ssh_add(home, "claude-a", "--yes")
    assert conflict.exit_code == 1
    assert "account 'claude-a' already exists" in conflict.output
    assert transport.calls == []


def test_add_remote_reports_a_worker_that_cannot_be_reached(home: Path, transport: Transport) -> None:
    transport.reply(hello=Reply(255, b"", "cannot connect"))
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 1
    assert "cannot connect over ssh" in result.output
    assert not _home.settings_path(home).exists()


@pytest.mark.parametrize("verification", [account("mismatch"), Reply(2, b"worker identity does not match", None)])
def test_add_remote_does_not_save_an_unverified_account(home: Path, transport: Transport, verification: Reply) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account_add=Reply(0, b"added", None))
    transport.replies["account"] = [account("absent", None), account("absent", None), verification]
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 1
    assert "Retry:" in result.output
    assert stored(home).agents == []


@pytest.mark.parametrize(("alias", "selector"), [("build-box", "build-box"), ("local", "ssh:local"), ("container", "ssh:container")])
def test_add_explicit_remote_alias_uses_the_alias_for_transport(home: Path, transport: Transport, alias: str, selector: str) -> None:
    transport.alias = alias
    record(home, alias=alias)
    transport.reply(hello=hello(IDENTITY), account=account("ok"))
    result = ssh_add(home, "claude-remote", "--yes", worker=alias)
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1].endswith("account signin claude-remote")
    assert stored(home).agents[0].worker == selector
    before = _home.settings_path(home).read_bytes()
    repeat = ssh_add(home, "claude-remote", "--yes", worker=alias)
    assert repeat.exit_code == 0, repeat.output
    assert "skip: account claude-remote (already done)" in repeat.output
    assert _home.settings_path(home).read_bytes() == before


def test_signin_refuses_a_changed_identity_before_the_program_opens(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account=Reply(2, b"worker identity does not match", None))
    with pytest.raises(WorkerError, match="now reaches a different machine or login"):
        _setup.signin(home, "claude-remote")
    assert transport.verbs() == ["account"]


def test_signin_retry_keeps_the_selected_home(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    selected_home = home / "another home"
    record(selected_home, account_ids=["claude-remote"])
    transport.reply(account=account("ok"))
    monkeypatch.setattr(_setup, "connect", lambda *_args, **_kwargs: Call(["fixture-ssh"], {}))
    monkeypatch.setattr(subprocess, "run", lambda command, **_kwargs: subprocess.CompletedProcess(command, 7))

    assert _setup.signin(selected_home, "claude-remote") == 7
    assert capsys.readouterr().out.strip() == f"Retry: legion --home '{selected_home}' account signin claude-remote"


@pytest.mark.parametrize("answer", [account("absent", None), account("ok", "codex"), account("mismatch", "claude")])
def test_signin_refuses_accounts_that_are_not_remote_or_not_ready(home: Path, transport: Transport, answer: Reply) -> None:
    record(home, account_ids=["claude-remote"])
    save_settings(home, stored(home).model_copy(update={"agents": [*stored(home).agents, Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(home / "a")})]}))
    with pytest.raises(WorkerError, match=re.escape("account claude-a runs on this machine; sign in with the tool's own login.")):
        _setup.signin(home, "claude-a")
    with pytest.raises(WorkerError, match="unknown account 'nobody'"):
        _setup.signin(home, "nobody")
    transport.reply(account=answer)
    with pytest.raises(WorkerError, match=re.escape("account claude-remote on build-box is not ready; run legion account add claude claude-remote --remote build-box.")):
        _setup.signin(home, "claude-remote")
    assert transport.verbs() == ["account"]


def test_removing_a_container_account_keeps_its_folder_without_ssh(home: Path, transport: Transport) -> None:
    folder = home / ".legion/agents/claude-box"
    folder.mkdir(parents=True)
    (folder / ".credentials.json").touch()
    box = Agent.model_validate({"id": "claude-box", "tool": "claude", "configDir": str(folder), "worker": "container"})
    save_settings(home, PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [box.model_dump(by_alias=True, exclude_none=True)], "channels": []}))
    assert _remove.remove(home, box.id) == [f"Config folder kept at {folder}."]
    assert stored(home).agents == []
    assert (folder / ".credentials.json").is_file()
    assert transport.verbs() == []


def test_removing_enrollment_distinguishes_container_from_qualified_ssh_alias(home: Path, transport: Transport) -> None:
    transport.alias = "container"
    record(home, alias="container", account_ids=["claude-remote"])
    box = Agent.model_validate({"id": "claude-box", "tool": "claude", "configDir": str(home / "box"), "worker": "container"})
    settings = stored(home)
    settings.agents.append(box)
    save_settings(home, settings)
    with pytest.raises(WorkerError, match=r"still has accounts: claude-remote;"):
        _setup.remove(home, "container")
    transport.reply(account_remove=Reply(0, b"removed", None))
    assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker container."]
    assert _setup.remove(home, "container") == ["removed: worker container (nothing was changed on the worker)"]
    assert stored(home).agents == [box]
    assert transport.verbs() == ["account-remove"]


def test_removing_a_remote_account_asks_the_worker_then_forgets_it(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=Reply(0, b"removed", None))
    assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker build-box."]
    assert stored(home).agents == []
    assert transport.verbs() == ["account-remove"]
    assert _remove.remove(home, "claude-remote") == ["skip: account remove claude-remote (already done)"]
    assert transport.verbs() == ["account-remove"]


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (Reply(2, b"worker identity does not match", None), "now reaches a different machine or login"),
        (Reply(2, b"account is not a stock worker account in its own folder", None), "the account is not a stock worker account"),
        (Reply(127, b"", "legion not found"), "run legion remote deploy build-box"),
    ],
)
def test_remove_keeps_the_local_record_when_the_worker_refuses(home: Path, transport: Transport, reply: Reply, message: str) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=reply)
    with pytest.raises(_accounts.AccountError, match=message):
        _remove.remove(home, "claude-remote")
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    assert [worker.os for worker in stored(home).workers or []] == ["linux"]


def test_remove_holds_the_writer_lock_during_the_bounded_call(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home, account_ids=["claude-remote"])
    lock = FileLock(str(_home.settings_path(home).resolve()) + ".lock", timeout=0)

    def run(worker: str, system: str, verb: str, *operands: str, stdin: bytes, timeout: float) -> Reply:
        assert system == "linux"
        assert (worker, verb, operands) == ("build-box", "account-remove", ("4", IDENTITY, "claude-remote"))
        assert stdin == b""
        assert timeout == _setup.STEP_SECONDS
        with pytest.raises(Timeout), lock:
            pytest.fail("the settings writer lock was available during removal")
        return Reply(0, b"removed", None)

    monkeypatch.setattr(_setup, "run", run)
    assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker build-box."]
    assert stored(home).agents == []


@pytest.mark.parametrize("failure", ["cannot connect", "host key not trusted", "ssh failed"])
def test_removing_a_remote_account_on_an_unreachable_worker_keeps_the_worker_side(home: Path, transport: Transport, failure: Failure) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=Reply(255, b"", failure))
    assert _remove.remove(home, "claude-remote") == ["account claude-remote is still set up on build-box; remove it there yourself if you no longer need it."]
    assert stored(home).agents == []


def test_removing_a_remote_account_is_refused_while_runs_are_unsettled(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    assert reserve(home, "first", account="claude-remote", launch={"worker": "build-box", "remote": "pending"})
    assert reserve(home, "second", account="claude-remote", launch={"worker": "build-box", "remote": "cleanup"})
    with pytest.raises(_accounts.AccountError) as refusal:
        _remove.remove(home, "claude-remote")
    assert str(refusal.value) == "account claude-remote has runs to settle on build-box: first, second."
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    assert [worker.os for worker in stored(home).workers or []] == ["linux"]
    assert transport.calls == []


def test_a_remote_account_cannot_be_renamed_or_taken_over_by_a_local_add(home: Path) -> None:
    record(home, account_ids=["claude-remote"])
    with pytest.raises(_accounts.AccountError, match=re.escape("remote accounts cannot be renamed yet; remove and add it again.")):
        _accounts.rename(home, "claude-remote", "claude-renamed")
    with pytest.raises(_accounts.AccountError, match="account 'claude-remote' already exists"):
        _accounts.add_subscription(home, "claude-remote", "claude")
    assert [(agent.id, agent.worker) for agent in stored(home).agents] == [("claude-remote", "build-box")]


@pytest.mark.integration
def test_worker_cli_refuses_config_and_untrusted_host_then_sets_up_account(home: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    if administrator():
        pytest.skip("worker success requires an unelevated login")
    workers = Workers(tmp_path_factory.mktemp("w"))
    folder = workers.add("build-box", legion="import sys\nsys.path.pop(0)\nfrom legion.cli import main\nmain()\n")
    binary = folder.parent / "bin"
    script = folder.parent / "signin.py"
    script.write_text("import os\nfrom pathlib import Path\nPath(os.environ['CODEX_HOME'], 'signed-in').touch()\n", encoding="utf-8")
    if sys.platform == "win32":
        windows_executable(binary / "codex.exe", [sys.executable, str(script)])
    else:
        executable = binary / "codex"
        executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(script)])} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
    workers.on_path(monkeypatch)

    def cli(*words: str) -> Result:
        return CliRunner().invoke(main, ["--home", str(home), *words])

    add = ("account", "add", "codex", "codex-remote", "--remote", "build-box")
    workers.configure("build-box", "sendenv SYNTHETIC")
    refused = cli(*add, "--yes")
    assert refused.exit_code == 1
    assert "SSH config sets SendEnv" in refused.stderr
    assert not workers.remote_calls()

    workers.configure("build-box")
    workers.mark("untrusted-build-box")
    untrusted = cli(*add, "--yes")
    assert untrusted.exit_code == 1
    assert "host key is not trusted" in untrusted.stderr
    assert not _home.settings_path(home).exists()
    (workers.state / "untrusted-build-box").unlink()

    account = folder / ".legion/agents/codex-remote"
    identity = folder / ".legion/run/remote/identity"
    preview = cli(*add)
    assert preview.exit_code == 0, preview.output
    assert "Enroll build-box using its verified SSH connection." in preview.stdout
    assert "Nothing changed" in preview.stdout
    assert not _home.settings_path(home).exists()
    assert not identity.exists()
    assert not account.exists()
    added = cli(*add, "--yes")
    assert added.exit_code == 0, added.output
    assert "enrolled: worker build-box" in added.stdout
    assert identity.is_file()
    assert [entry.os for entry in stored(home).workers or []] == [SYSTEM]
    assert added.stdout.splitlines()[-1].endswith("account signin codex-remote")
    signed_in = cli("account", "signin", "codex-remote")
    assert signed_in.exit_code == 0, signed_in.output
    assert (account / "signed-in").is_file()
    assert workers.remote_calls()[-1][0] == "-t"

    held = cli("remote", "remove", "build-box")
    assert held.exit_code == 1
    assert "still has accounts" in held.stderr
    assert cli("account", "remove", "codex-remote").exit_code == 0
    assert cli("remote", "remove", "build-box").exit_code == 0
    assert account.is_dir()


@pytest.mark.integration
def test_setup_add_signin_and_remove_through_the_real_worker_entry(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workers = Workers(tmp_path)
    folder = workers.add(
        "build-box",
        legion=("import sys\nsys.path.pop(0)\nfrom legion.cli import main\nfrom legion.core import _lifetime\n_lifetime.administrator = lambda: False\nmain()\n"),
    )
    fake = folder.parent / "stock.py"
    fake.write_text("import os, sys\nprint('stock', os.environ['CODEX_HOME'], sys.stdin.read())\n", encoding="utf-8")
    if sys.platform == "win32":
        windows_executable(folder.parent / "bin" / "codex.exe", [sys.executable, str(fake)])
    else:
        executable = folder.parent / "bin" / "codex"
        executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(fake)])} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
    workers.on_path(monkeypatch)
    assert _setup.setup(home, "build-box", False)[-1] == "Nothing changed. Run again with --yes to apply."
    assert _setup.setup(home, "build-box", True)[0] == "enrolled: worker build-box"
    assert _setup.setup(home, "build-box", True) == ["skip: worker build-box (already done)"]
    profile = folder / ".legion/agents/codex-remote"
    preview = ssh_add(home, "codex-remote", tool="codex")
    assert preview.exit_code == 0
    assert "Nothing changed." in preview.output
    assert not profile.exists()
    added = ssh_add(home, "codex-remote", "--yes", tool="codex")
    assert added.exit_code == 0, added.output
    assert profile.is_dir()
    repeated = ssh_add(home, "codex-remote", "--yes", tool="codex")
    assert "skip: account codex-remote (already done)" in repeated.output
    conflict = ssh_add(home, "codex-remote", "--yes")
    assert conflict.exit_code == 1
    assert "account 'codex-remote' already exists" in conflict.output
    signin = subprocess.run(
        [sys.executable, "-m", "legion.cli", "--home", str(home), "account", "signin", "codex-remote"],
        input="fixture login\n",
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert signin.returncode == 0, signin.stderr
    assert signin.stdout.strip() == f"stock {profile} fixture login"
    interactive = workers.remote_calls()[-1]
    assert interactive[0] == "-t"
    assert "RequestTTY=force" in interactive
    with pytest.raises(WorkerError, match="still has accounts: codex-remote"):
        _setup.remove(home, "build-box")
    assert _remove.remove(home, "codex-remote") == ["Config folder kept on worker build-box."]
    assert (folder / ".legion/agents/codex-remote").is_dir()
    assert _setup.remove(home, "build-box") == ["removed: worker build-box (nothing was changed on the worker)"]
    # The worker is enrolled again with the same identity once it is set up again.
    assert _setup.setup(home, "build-box", True)[0] == "enrolled: worker build-box"
