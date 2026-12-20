import io
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from ssh_fake import PUBLIC_KEY, Workers

from legion.cli import main
from legion.services.workers._connect import setup

ALIAS = "build-box"
ADDRESS = "192.0.2.10"
ENTRY = f"Host {ALIAS}\n    HostName {ADDRESS}\n    User legion\n    IdentityFile ~/.ssh/id_ed25519\n    IdentitiesOnly yes\n"
ANSWERS = f"y\nlinux\n\n\n{ADDRESS}\ny\n"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def workers(tmp_path: Path) -> Workers:
    fake = Workers(tmp_path)
    fake.setup_host()
    return fake


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: Workers) -> Path:
    home = tmp_path / "host"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    workers.on_path(monkeypatch)
    return home


def run_setup(monkeypatch: pytest.MonkeyPatch, answers: str = ANSWERS) -> int:
    monkeypatch.setattr(sys, "stdin", Terminal(answers))
    return setup(ALIAS)


def test_fresh_setup_and_rerun(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_setup(monkeypatch) == 0
    config = host / ".ssh/config"
    assert config.read_text() == ENTRY
    assert not (host / ".ssh/known_hosts").exists()
    output = capsys.readouterr().out
    assert f"--install --user legion --key '{PUBLIC_KEY}'" in output
    assert "fixture key comment" not in output
    assert "fixture private key" not in output
    assert "SSH to build-box works (linux, user legion)." in output
    assert "Next: legion account add <tool> --remote build-box" in output
    assert run_setup(monkeypatch, "") == 0
    assert config.read_text() == ENTRY
    output = capsys.readouterr().out
    assert output.count("skip:") == 5
    assert "Apply?" not in output
    assert PUBLIC_KEY not in output


def test_passphrase_key_uses_separate_pair(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    key = host / ".ssh/id_ed25519"
    key.parent.mkdir()
    key.write_text("fixture encrypted private key")
    assert run_setup(monkeypatch) == 0
    assert key.read_text() == "fixture encrypted private key"
    assert key.with_name("legion_ed25519").is_file()
    assert "IdentityFile ~/.ssh/legion_ed25519" in (host / ".ssh/config").read_text()
    assert "fixture private key" not in capsys.readouterr().out


def test_existing_default_key_is_reused(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    key = host / ".ssh/id_ed25519"
    key.parent.mkdir()
    key.write_text("fixture private key")
    key.with_suffix(".pub").write_text(PUBLIC_KEY + "\n")
    assert run_setup(monkeypatch, ANSWERS.removeprefix("y\n")) == 0
    assert (host / ".ssh/config").read_text() == ENTRY
    assert "skip: SSH key ~/.ssh/id_ed25519 (already done)" in capsys.readouterr().out


def test_existing_entry_wins_if_added_during_setup(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    different = ENTRY.replace(ADDRESS, "192.0.2.20")

    class EditingTerminal(Terminal):
        def readline(self, size: int = -1) -> str:
            answer = super().readline(size)
            if answer.strip() == ADDRESS:
                (host / ".ssh/config").write_text(different)
            return answer

    monkeypatch.setattr(sys, "stdin", EditingTerminal(ANSWERS))
    assert setup(ALIAS) == 1
    assert (host / ".ssh/config").read_text() == different
    assert "uses another address" in capsys.readouterr().out


def test_earlier_host_default_wins(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    config = host / ".ssh/config"
    config.parent.mkdir()
    prior = b"Host *\r\n    User another"
    config.write_bytes(prior)
    assert run_setup(monkeypatch) == 1
    assert config.read_bytes().startswith(prior)
    assert "sets User for build-box first" in capsys.readouterr().out


def test_alias_configured_in_another_file(host: Path, workers: Workers, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    config = host / ".ssh/config"
    config.parent.mkdir()
    prior = b"Include config.d/*\n"
    config.write_bytes(prior)
    workers.configure(ALIAS, f"hostname {ADDRESS}")
    assert run_setup(monkeypatch) == 1
    assert capsys.readouterr().out.splitlines() == [
        "Host build-box is set in another SSH config file; use it or choose another alias.",
        "Nothing changed.",
    ]
    assert config.read_bytes() == prior
    assert list(config.parent.iterdir()) == [config]
    assert not workers.remote_calls()


def test_first_contact_leaves_stderr_attached(host: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    (host / "outcome").write_text("declined")
    assert run_setup(monkeypatch) == 1
    captured = capfd.readouterr()
    assert "Are you sure you want to continue connecting" in captured.err
    assert "The host key was not accepted." in captured.out


@pytest.mark.usefixtures("host")
def test_first_contact_has_no_subprocess_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    with patch.object(subprocess, "run", wraps=subprocess.run) as run:
        assert run_setup(monkeypatch) == 0
    (contact,) = [call for call in run.call_args_list if "StrictHostKeyChecking=ask" in call.args[0]]
    assert contact.kwargs.get("timeout") is None


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        ("timeout", f"REMOTE did not answer at {ADDRESS}."),
        ("rejected", "REMOTE rejected the key."),
        ("declined", "The host key was not accepted."),
        ("changed", "REMOTE's host key differs"),
        ("macos", "build-box answers as macos, not linux."),
    ],
)
def test_connection_failures(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], outcome: str, message: str) -> None:
    (host / "outcome").write_text(outcome)
    assert run_setup(monkeypatch) == 1
    output = capsys.readouterr().out
    assert message in output
    assert output.count(PUBLIC_KEY) == (2 if outcome == "rejected" else 1)
    assert "fixture private key" not in output


@pytest.mark.parametrize("closed", [False, True])
def test_closed_input_changes_nothing(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], closed: bool) -> None:
    stream = io.StringIO()
    if closed:
        stream.close()
    monkeypatch.setattr(sys, "stdin", stream)
    assert setup(ALIAS) == 1
    assert not (host / ".ssh").exists()
    assert "Run legion remote setup build-box in your own terminal" in capsys.readouterr().out


def test_rejected_existing_alias_reprints_windows_command(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    ssh = host / ".ssh"
    ssh.mkdir()
    config = ssh / "config"
    config.write_text(ENTRY)
    (ssh / "id_ed25519.pub").write_text(PUBLIC_KEY + "\n")
    known = ssh / "known_hosts"
    contents = f"old-box {PUBLIC_KEY}\n".encode()
    known.write_bytes(contents)
    (host / "outcome").write_text("rejected")
    assert run_setup(monkeypatch, "windows\n") == 1
    assert config.read_text() == ENTRY
    assert known.read_bytes() == contents
    assert not (ssh / "id_ed25519").exists()
    output = capsys.readouterr().out
    assert "main/remote.ps1))) -Install -UserName legion -PublicKey" in output
    assert f"'{PUBLIC_KEY}'" in output
    assert "Apply?" not in output
    assert "Nothing changed." not in output


def test_failed_contact_with_existing_alias_reports_no_changes(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    config = host / ".ssh/config"
    config.parent.mkdir()
    config.write_text(ENTRY)
    (host / "outcome").write_text("failed")
    assert run_setup(monkeypatch, "") == 1
    output = capsys.readouterr().out
    assert "SSH to build-box failed." in output
    assert "Nothing changed." in output


def test_missing_openssh_client(host: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(host))
    hint = {
        "win32": "Open Optional Features and add OpenSSH Client.",
        "darwin": "Restore the OpenSSH client supplied with macOS.",
    }.get(sys.platform, "Use your package manager to add the OpenSSH client package.")
    assert run_setup(monkeypatch, "") == 1
    assert capsys.readouterr().out.splitlines() == [
        f"Add the OpenSSH client on this machine, then run setup again. {hint}",
        "Nothing changed.",
    ]
    assert not (host / ".ssh").exists()


def test_setup_cli_requires_a_terminal(host: Path) -> None:
    result = CliRunner().invoke(main, ["remote", "setup", ALIAS])
    assert result.exit_code == 1
    assert "Run legion remote setup build-box in your own terminal" in result.output
    assert not (host / ".ssh").exists()


@pytest.mark.parametrize("operation", ["add", "deploy"])
@pytest.mark.parametrize("has_alias", [False, True])
def test_enrollment_points_to_setup_for_missing_alias(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str, has_alias: bool) -> None:
    home = tmp_path / "host"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    workers = Workers(tmp_path)
    workers.on_path(monkeypatch)
    workers.mark(f"down-{ALIAS}")
    if has_alias:
        config = home / ".ssh/config"
        config.parent.mkdir()
        config.write_text(ENTRY)
    command = ["account", "add", "codex", "--remote", ALIAS] if operation == "add" else ["remote", "deploy", ALIAS]
    result = CliRunner().invoke(main, ["--home", str(home), *command])
    assert result.exit_code == 1
    assert "cannot connect over ssh" in result.output
    assert ("Run legion remote setup build-box to connect this machine to the worker." in result.output) is not has_alias
